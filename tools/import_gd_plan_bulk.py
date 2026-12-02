"""Archive and normalize publicly served Guangdong undergraduate planning data.

Use the source data for analysis with secondary-source provenance. The filing
reference is only a coverage check, and never replaces a major-level quota.
"""

import argparse
import csv
import json
import re
import threading
import time
import unicodedata
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import requests

PROVINCE = "广东"
SUBJECTS = ("物理类", "历史类")
YEARS = range(2023, 2027)
SCOPE = "广东普通本科批（物理类、历史类）"
REGULAR_BATCHES = {"本科", "本科批", "本科普通批", "普通本科批"}
BAIDU_URL = "https://gaokao.baidu.com/gk/gkschool/getrecruitingscheme"
FILINGS_2023 = "2023广东本科正式投档情况-校验参考.pdf"
FILINGS_2023_URL = (
    "https://zhaosheng.szpu.edu.cn/__local/C/68/48/"
    "E4C7D8A1169233D9064D51CDDE1_DD20B26D_1106F9.pdf"
)
COMPASS_ROOT = (
    "https://huggingface.co/datasets/choucsan/Gaokao-Compass-11M/resolve/"
    "545f9f672181895ba570441ff48d31a16cc8520f/data"
)
PROVIDER_ALIASES = {
    "华北电力大学": ("华北电力大学(北京)", "https://goto.ncepu.edu.cn/zszc/9658099994d04cb692cfaa4804f31f81.htm"),
    "山东大学威海分校": ("山东大学(威海)", "https://www.view.sdu.edu.cn/info/1003/2839.htm"),
    "复旦大学医学院": ("复旦大学上海医学院", "https://basicmed.fudan.edu.cn/ac/a7/c28509a306343/page.htm"),
    "第四军医大学": ("中国人民解放军空军军医大学", "https://www.fmmu.edu.cn/xxgk/xxjj.htm"),
    "国防科技大学": ("中国人民解放军国防科技大学", "https://www.nudt.edu.cn/bkzs/tzgg/950a127da5834af38c6b2a96b12ed4b2.htm"),
}
CAMPUS = re.compile(
    r"(?:办学地点|就读地点|培养地点|学习地点)[：:]\s*"
    r"([^；;，,）)]+)(?:[；;，,]\s*(北校园|南校园|东校园|西校园))?"
)
CAMPUS_SUFFIX = re.compile(r"(校区(?:[东西南北中]校园)?|校园|校本部)$")
SESSION = threading.local()


def document(path):
    return json.loads(path.read_text(encoding="utf-8"))


def key(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value or "")).casefold()


def read_reference(repo, archive=None):
    directory = document(repo / "dataset/school_directory.json")["schools"]
    mapped = {key(name): name for name in directory}
    aliases = defaultdict(set)
    for name, details in directory.items():
        for alias in details.get("aliases", []):
            aliases[key(alias)].add(name)

    def canonical(name):
        normalized = key(name)
        exact = mapped.get(normalized)
        owners = aliases.get(normalized, set())
        if normalized == key("华北电力大学(北京)"):
            return "华北电力大学"
        return exact or (next(iter(owners)) if len(owners) == 1 else name)

    main_schools = [
        canonical(row["name"]) for row in document(repo / "dataset/index.json")
    ]
    articles = document(repo / "dataset/guangdong_admissions.json")["schools"]
    archived_filings = archive / FILINGS_2023 if archive else None
    if archived_filings and archived_filings.exists():
        historical = read_historical_filings(archived_filings)
        for name, earlier in historical.items():
            if name in articles:
                articles[name]["records"].extend(earlier["records"])
            else:
                articles[name] = earlier
    references = defaultdict(dict)
    search_names = defaultdict(set)
    for name, school in articles.items():
        owner = canonical(name)
        search_names[owner].add(name)
        for row in school["records"]:
            code = (row["school_code"], row["subject"], row["group"])
            references[owner, row["year"]][code] = row["plan"]
    for name, school in directory.items():
        search_names[name].update(school.get("aliases", []))
    for dataset in ("campus_profiles", "enrollment_profiles"):
        main_schools.extend(
            canonical(name) for name in document(repo / f"dataset/{dataset}.json")["schools"]
        )
    for name, (alias, _) in PROVIDER_ALIASES.items():
        search_names[name].add(alias)
    return list(dict.fromkeys(main_schools)), references, search_names, canonical


def read_historical_filings(path):
    import pymupdf

    from import_gd_admissions import Table, group_schools, parse_page

    rows = []
    with pymupdf.open(path) as pdf:
        for subject, first, last, expected in (("物理", 1, 58, 198537), ("历史", 59, 91, 74488)):
            table = Table(2023, subject, "", "", FILINGS_2023_URL, first, last, expected)
            title = f"广东省2023年本科普通类({subject})投档情况"
            if title not in unicodedata.normalize("NFKC", pdf[first - 1].get_text()):
                raise ValueError(f"Unexpected filing reference page {first}")
            current = [row for page in pdf[first - 1:last] for row in parse_page(page, table)]
            if sum(row["placed"] for row in current) != expected:
                raise ValueError(f"2023 official {subject} placed-count check failed")
            rows.extend(current)
    return group_schools(rows)


class Pace:
    def __init__(self, interval):
        self.interval = interval
        self.lock = threading.Lock()
        self.next_time = 0.0

    def wait(self):
        with self.lock:
            now = time.monotonic()
            scheduled = max(now, self.next_time)
            self.next_time = scheduled + self.interval
        time.sleep(max(0.0, scheduled - now))


def get_baidu(task, pace):
    name, year, subject = task
    if not hasattr(SESSION, "value"):
        SESSION.value = requests.Session()
        SESSION.value.trust_env = False
        SESSION.value.headers["User-Agent"] = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "Chrome/134.0.0.0 Safari/537.36"
        )

    result = {"school": name, "year": year, "subject": subject, "pages": []}
    collected = 0
    expected = None
    while expected is None or collected < expected:
        try:
            pace.wait()
            response = SESSION.value.get(
                BAIDU_URL,
                params={
                    "query": name, "province": PROVINCE, "year": year,
                    "curriculum": subject, "pn": collected, "rn": 200,
                },
                timeout=(5, 14),
            )
            response.raise_for_status()
            payload = response.json()
            if payload.get("errno") not in (0, "0"):
                raise ValueError(f"provider error {payload.get('errno')}")
            data = payload["data"]
            page_rows = data["list"]
            end = int(data.get("disp_num") or 0)
            if expected is None:
                expected = end
            if end != expected or int(data["pn"]) != collected:
                raise ValueError("inconsistent pagination")
            result["pages"].append({"request_url": response.url, "data": data})
            if not page_rows and collected < expected:
                raise ValueError("empty page before advertised end")
            collected += len(page_rows)
            if collected > expected:
                raise ValueError("provider response exceeds advertised total")
        except (requests.RequestException, ValueError, KeyError) as exc:
            result["error"] = str(exc)
            break
    return result


def read_journal(path):
    if path.exists():
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                yield json.loads(line)


def collect(path, tasks, pace):
    finished = {
        (record["school"], record["year"], record["subject"])
        for record in read_journal(path) if not record.get("error")
    }
    remaining = [task for task in dict.fromkeys(tasks) if task not in finished]
    print(f"{len(remaining)} pagesets to retrieve", flush=True)
    with ThreadPoolExecutor(max_workers=12) as executor, path.open("a", encoding="utf-8") as stream:
        futures = [executor.submit(get_baidu, task, pace) for task in remaining]
        for index, job in enumerate(as_completed(futures), 1):
            row = job.result()
            stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
            stream.flush()
            if index % 25 == 0 or index == len(futures):
                print(f"{index}/{len(futures)} query results archived", flush=True)


def format_row(raw, batch, subject):
    return {"major": raw["major_name"].strip(), "count": int(raw["plan_count"]),
            "subject": subject, "batch": batch, "school_code": raw["university_code"],
            "group": raw["major_group"], "major_code": raw["major_code"],
            "subject_requirements": raw["subject_req"], "major_note": raw["major_note"]}


def compare_plan(group_totals, reference):
    if not reference:
        return False
    return bool(group_totals) and dict(group_totals) == reference


def compass_stage(archive, references, canonical):
    result = {}
    excluded = {}
    for year in (2023, 2024, 2025):
        file = archive / f"Gaokao-Compass-广东-{year}-enrollment-plan.csv"
        if not file.exists():
            continue
        link = f"{COMPASS_ROOT}/{year}/guangdong/enrollment-plan.csv"
        hits = defaultdict(list)
        invalid = 0
        seen = set()
        with file.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                if row["batch"] not in REGULAR_BATCHES:
                    continue
                if row["province"] != PROVINCE or int(row["year"]) != year:
                    raise ValueError(f"Wrong year/province in {file.name}")
                if not row["major_name"] or not row["plan_count"].isdigit() or not int(row["plan_count"]):
                    invalid += 1
                    continue
                subject = "物理类" if "物理" in row["category"] else "历史类"
                name = canonical(row["university_name"])
                item = format_row(row, "本科批", subject)
                signature = (
                    item["school_code"], item["subject"], item["group"], item["major_code"]
                )
                if signature in seen:
                    raise ValueError(f"Duplicate plan record {year} {signature}")
                seen.add(signature)
                hits[name].append(item)
        if invalid:
            excluded[year] = {"invalid_rows": invalid, "source": link}
        for name, items in sorted(hits.items()):
            group_totals = Counter()
            for row in items:
                group_totals[(row["school_code"], row["subject"], row["group"])] += row["count"]
            ref = references.get((name, year))
            complete = compare_plan(group_totals, ref) and not invalid
            result.setdefault(name, {"years": {}})["years"][str(year)] = {
                "source": [link],
                "rows": items,
                "scope": SCOPE,
                "source_basis": "Gaokao-Compass-11M 二次汇编",
                "complete": complete,
                "coverage_validation": "official_group_plan_match" if complete else "source_only_or_difference",
                "source_kind": "secondary_archive",
                "local_source": file.name,
            }
    return {"schools": result, "excluded": excluded}


def baidu_stage(path, references, aliases, canonical):
    result = {}
    known_gaps = Counter()
    selected = {}
    for response in read_journal(path):
        task = (response["school"], response["year"], response["subject"])
        if not response.get("error") or task not in selected:
            selected[task] = response
    collected = defaultdict(dict)
    for (name, year, subject), answer in selected.items():
        canonical_name = canonical(name)
        accepted_names = {key(value) for value in (name, *aliases.get(canonical_name, ()))}
        rows = []
        sources = []
        if answer.get("error"):
            known_gaps["request_error"] += 1
            continue
        for response in answer["pages"]:
            source_data = response["data"]
            params = parse_qs(urlsplit(source_data.get("url", "")).query)
            resolved = params.get("word", [""])[0]
            if key(resolved) not in accepted_names:
                if source_data["list"]:
                    known_gaps["unconfirmed_school_name"] += 1
                continue
            source = source_data["url"]
            sources.append(source)
            for record in source_data["list"]:
                if record["batch_name"] not in REGULAR_BATCHES:
                    continue
                amount = record.get("enroll_num", "")
                if (record.get("curriculum") != subject or record.get("province") != PROVINCE
                    or record.get("year") != str(year) or not record.get("major_name")
                    or not amount.isdecimal() or int(amount) <= 0):
                    known_gaps["invalid_row"] += 1
                    continue
                row = {
                    "major": record["major_name"].strip(),
                    "count": int(amount),
                    "subject": subject,
                    "batch": "本科批",
                    "major_note": record.get("major_notes", ""),
                    "subject_requirements": record.get("selectSubjects", ""),
                }
                campus = CAMPUS.search(row["major_note"])
                if (campus and len(CAMPUS.findall(row["major_note"])) == 1
                    and not any(word in campus[1] for word in ("或", "和", "、", "年级"))
                    and CAMPUS_SUFFIX.search(campus[1].strip())):
                    row["campus"] = (campus[1].strip() + (campus[2] or "")).strip()
                    row["placement_source"] = source
                row["source_row"] = f"{subject}/{len(rows) + 1:03d}"
                rows.append(row)
        previous = collected[canonical_name, year].get(subject, ([], []))
        if len(rows) >= len(previous[0]):
            collected[canonical_name, year][subject] = (rows, sources)
    for (name, year), subjects in sorted(collected.items()):
        rows = [row for values in subjects.values() for row in values[0]]
        if not rows:
            continue
        sources = list(dict.fromkeys(
            v for values in subjects.values() for v in values[1]
        ))
        official_by_subject = Counter()
        for (_, subject, _), count in references.get((name, year), {}).items():
            official_by_subject[subject] += count
        actual_by_subject = Counter()
        for row in rows:
            actual_by_subject[row["subject"]] += row["count"]
        checked = bool(official_by_subject) and official_by_subject == actual_by_subject
        result.setdefault(name, {"years": {}})["years"][str(year)] = {
            "source": sources,
            "rows": rows,
            "scope": SCOPE,
            "source_basis": "百度高考二次汇编",
            "complete": checked,
            "coverage_validation": "official_subject_plan_match" if checked else "source_only_or_difference",
            "source_kind": "secondary_archive",
            "local_source": path.name,
        }
    return {"schools": result, "request_warnings": dict(known_gaps)}


def merge_secondary(compass, baidu):
    """Choose one college-year inventory and attach exact campus cross-matches."""
    output = {}
    others = baidu["schools"]
    counters = Counter()
    for name in sorted(compass["schools"].keys() | others.keys()):
        compass_years = compass["schools"].get(name, {}).get("years", {})
        other_years = others.get(name, {}).get("years", {})
        school_years = {}
        for year in sorted(compass_years.keys() | other_years.keys()):
            inventory = compass_years.get(year)
            supplement = other_years.get(year)
            if not inventory:
                school_years[year] = supplement
                continue
            if not supplement:
                school_years[year] = inventory
                continue
            available = defaultdict(list)
            signature = lambda row: (key(row["major"]), row["subject"], row["count"])
            for row in supplement["rows"]:
                available[signature(row)].append(row)
            inventory_counts = Counter(signature(row) for row in inventory["rows"])
            rows = []
            for row in inventory["rows"]:
                match = signature(row)
                candidates = available.get(match, ())
                campuses = {item.get("campus", "") for item in candidates}
                if (
                    candidates and len(candidates) == inventory_counts[match] and
                    len(campuses) == 1 and "" not in campuses
                ):
                    row = {
                        **row, "campus": candidates[0]["campus"],
                        "placement_source": candidates[0]["placement_source"],
                        "placement_scope": "第二来源办学地点（科类、专业及计划数一致）",
                    }
                    counters[year] += 1
                rows.append(row)
            school_years[year] = {**inventory, "rows": rows}
        output[name] = {"years": school_years}
    return {
        "schools": output,
        "campus_cross_match_rows": dict(counters),
        "request_warnings": baidu["request_warnings"],
        "excluded_compass_files": compass["excluded"],
        "provider_alias_sources": {
            name: {"provider_name": alias, "source": source}
            for name, (alias, source) in PROVIDER_ALIASES.items()
        },
    }


def write_json(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    temporary.replace(path)
    years = Counter(
        year for school in value["schools"].values() for year in school["years"]
    )
    rows = sum(
        len(year["rows"]) for school in value["schools"].values()
        for year in school["years"].values()
    )
    print(path, len(value["schools"]), dict(sorted(years.items())), rows, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--fetch", choices=("map", "all"))
    parser.add_argument("--requests-per-second", type=float, default=8.0)
    args = parser.parse_args()
    args.archive.mkdir(exist_ok=True, parents=True)
    journal = args.archive / "Baidu-广东-分专业招生计划-原始.jsonl"
    main_schools, references, aliases, canonical = read_reference(args.repo, args.archive)
    if args.fetch:
        tasks = [
            (name, year, subject)
            for name in main_schools for year in YEARS for subject in SUBJECTS
        ]
        if args.fetch == "all":
            for (name, year), groups in sorted(references.items()):
                if year not in (2024, 2026):
                    continue
                tasks.extend(
                    (name, year, subject)
                    for subject in sorted({group[1] for group in groups})
                )
        collect(journal, tasks, Pace(1.0 / args.requests_per_second))
    compass = compass_stage(args.archive, references, canonical)
    baidu = baidu_stage(journal, references, aliases, canonical)
    write_json(args.archive / "Gaokao-Compass-普通本科-格式化.json", compass)
    write_json(args.archive / "Baidu-普通本科-格式化.json", baidu)
    write_json(args.archive / "广东普通本科-二次来源合并.json", merge_secondary(compass, baidu))


if __name__ == "__main__":
    main()
