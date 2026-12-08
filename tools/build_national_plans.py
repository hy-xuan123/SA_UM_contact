"""Build province- and campus-level undergraduate plan views and a local audit database."""

import argparse
import csv
import json
import re
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

from archive_national_plan_queries import PROVIDER_NAMES
from archive_national_plans import PROVINCES
from build_college_campus import YEARS, key, load, load_directory, sources, valid_source


REGIONS = tuple(PROVINCES.values())
UNSPLIT = "全国未分省"
REFERENCE_SCOPE = "二次公开汇编中可识别的本科计划（各地区公布的批次范围可能不同）"
OFFICIAL_LABEL = "校方原表"
REFERENCE_LABEL = "二次汇编"
MIRROR_LABEL = "校方原表转载"
PROVINCE_LABEL = "考试院原表"
SEPARATE_ADMISSION = {
    "北京师范大学": ("北京师范大学(珠海校区)",),
    "北京邮电大学": ("北京邮电大学(宏福校区)",),
    "电子科技大学": ("电子科技大学(沙河校区)",),
    "哈尔滨工业大学": ("哈尔滨工业大学(威海)", "哈尔滨工业大学(深圳)"),
    "山东大学": ("山东大学(威海)",),
    "上海交通大学": ("上海交通大学医学院",),
    "厦门大学": ("厦门大学(马来西亚分校)",),
    "中国人民大学": ("中国人民大学(苏州校区)",),
}
ADMISSION_ALIASES = {"山东大学(威海)": ("山东大学威海分校", "山东大学(威海校区)")}
SPECIAL_BATCH = re.compile(r"专项|公费师范|免费师范|优师|国家急需|对口援疆|民族预科|预科班|定向")
NOT_BACHELOR = re.compile(r"专科|高职|专升本|三校生|中职|五年制高职|高本贯通|高起本")
ACADEMIC_STAGE = re.compile(r"报到|住宿|入住|迁往|第一至|前[一二三四两12]年|后[一二三四两12]年|"
                            r"学位证|颁发.{0,12}校区|跨校区|分流至|转至.{0,12}校区")
SPECIAL_LOCATION = re.compile(r"异地培养|校外培养|联合培养|合作办学|交流学习")


def normalize(value):
    return unicodedata.normalize("NFKC", str(value or "")).strip()


def seats(value):
    label = normalize(value)
    return int(label.partition(".")[0]) if re.fullmatch(r"\d+(?:\.0+)?", label) else None


def is_undergraduate(batch, duration):
    batch = re.sub(r"高职\s*\(?本科\)?", "本科", normalize(batch))
    if NOT_BACHELOR.search(batch):
        return False
    if "本科" in batch or re.search(r"本[一二][批段]", batch) or SPECIAL_BATCH.search(batch):
        return True
    return bool(re.fullmatch(r"[45678](?:\.0)?年?|[四五六七八]年", normalize(duration)))


def read_jsonl(path):
    with path.open(encoding="utf-8-sig") as file:
        for line in file:
            if line.endswith("\n"):
                yield json.loads(line)


def school_names(dataset, targets):
    records = load(dataset / "school_directory.json")["schools"]
    aliases = defaultdict(set)
    exact = {key(name): name for name in targets}
    for name in targets:
        for alias in [PROVIDER_NAMES.get(name), *records.get(name, {}).get("aliases", []), *ADMISSION_ALIASES.get(name, ())]:
            if alias:
                aliases[key(alias)].add(name)
    for name, record in records.items():
        if key(name) not in exact:
            for alias in record.get("aliases", []):
                if old := exact.get(key(alias)):
                    aliases[key(name)].add(old)
    # Only an unambiguous directory alias is eligible. Parentheses often identify separate admissions codes.
    return exact | {alias: next(iter(values)) for alias, values in aliases.items()
                    if len(values) == 1 and alias not in exact}


def row_from_secondary(raw, kind):
    if kind == "platform":
        major, count, batch = raw.get("major_name"), seats(raw.get("enroll_num")), raw.get("batch_name", "")
        subject, duration = raw.get("curriculum", ""), raw.get("lengthOfSchooling", "")
        note, group = raw.get("major_notes", ""), ""
    else:
        major, count, batch = raw.get("major_name"), seats(raw.get("plan_count")), raw.get("batch", "")
        subject, duration = raw.get("category", ""), raw.get("duration", "")
        note, group = raw.get("major_note", ""), raw.get("major_group", "")
    if not major or count is None or not is_undergraduate(batch, duration):
        return None
    return dict(major=normalize(major), count=count, batch=normalize(batch), subject=normalize(subject),
                group=normalize(group), major_code=normalize(raw.get("major_code")),
                school_code=normalize(raw.get("university_code")), major_note=normalize(note))


def source_fields(header, row):
    output = {}
    for field, value in zip(header, row):
        if value and output.get(field) and value != output[field]:
            output[field] += "；" + value
        elif value or field not in output:
            output[field] = value
    return output


def historical_plans(root, names):
    for entry in load(root / "manifest.json"):
        if "rows" not in entry:
            continue
        records = defaultdict(list)
        with (root / entry["path"]).open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream)
            header = next(reader)
            school_col = header.index("university_name")
            for raw in reader:
                if len(raw) != len(header):
                    continue
                name = re.sub(r"\[(?:公办|民办)\]$", "", key(raw[school_col]))
                school = names.get(name)
                if school is None:
                    continue
                row = row_from_secondary(source_fields(header, raw), "historical")
                if row:
                    records[school].append(row)
        for school, rows in records.items():
            yield (school, entry["year"], entry["province"]), dict(
                source=[entry["source"]], scope=REFERENCE_SCOPE, complete=False, rows=rows)


def platform_plans(paths, names):
    for path in paths:
        for record in read_jsonl(path):
            school = names.get(key(record.get("school")))
            if (not school or record.get("error") or record.get("empty") or not record.get("rows")
                    or names.get(key(record.get("resolved"))) != school or not valid_source(record.get("source"))):
                continue
            year, region = record["year"], record["province"]
            if len(record["rows"]) != record.get("expected") or any(
                    str(row.get("year")) != str(year) or row.get("province") != region for row in record["rows"]):
                continue
            rows = [row for raw in record["rows"] if (row := row_from_secondary(raw, "platform"))]
            if rows:
                yield (school, year, region), dict(source=[record["source"]], scope=REFERENCE_SCOPE,
                                                    complete=False, rows=rows)


def confirmed_plans(paths, regional_paths):
    result = {}
    for path in paths:
        for school, record in load(path)["schools"].items():
            for year, yearly in record["years"].items():
                for province, plan in yearly["provinces"].items():
                    location = school, int(year), province
                    if location in result:
                        raise ValueError(f"duplicate primary plan for {location}")
                    result[location] = plan
    for path in regional_paths:
        for school, record in load(path)["schools"].items():
            for year, plan in record["years"].items():
                result.setdefault((school, int(year), "广东"), plan)
    return result


def fill_provincial_plans(official, paths, names):
    for path in paths:
        for printed_name, record in load(path)["schools"].items():
            school = names.get(key(printed_name))
            if not school:
                continue
            for year, yearly in record["years"].items():
                for province, plan in yearly["provinces"].items():
                    official.setdefault((school, int(year), province), dict(plan, source_kind="province_authority"))


def single_campus_evidence(paths):
    declarations = defaultdict(set)
    for path in paths:
        for school, record in load(path)["schools"].items():
            for entry in record.get("undergraduate_campuses", []):
                if valid_source(entry.get("source")) and entry.get("name"):
                    for year in entry.get("years", []):
                        exclude = tuple(key(major) for major in entry.get("exclude_majors", []))
                        declarations[school, int(year)].add((entry["name"], entry["source"], exclude))
    result = {}
    for location, entries in declarations.items():
        if len({campus for campus, _, _ in entries}) == 1:
            name, source, _ = min(entries)
            result[location] = (name, source, {major for _, _, names in entries for major in names})
    return result


def location_names(school):
    return [(alias, campus) for alias, campus in school.campus_aliases.items()
            if campus and len(alias) >= 3 and alias.endswith(("校区", "校园"))
            and alias not in {"主校区", "省内校区", "本校区"}]


def hinted_campus(row, known):
    note = key(row.get("major_note"))
    if not note or ACADEMIC_STAGE.search(note):
        return None
    matched = [(alias, campus) for alias, campus in known if alias in note]
    if len({campus for _, campus in matched}) != 1:
        return None
    for alias, campus in matched:
        explicit = rf"(?:办学地点|就读地点|培养地点|学习地点|办学地址|就读校区)[:：]{re.escape(alias)}(?=[,;)。]|$)"
        there = rf"在{re.escape(alias)}(?:办学|就读|学习|培养|授课)(?=[,;)。]|$)"
        if re.search(explicit, note) or re.search(there, note) or f"({alias})" in note:
            return campus
    return None


def add_location(row, year, official, known, single, url, directory):
    route = row.get("campus_path") or []
    basis = row.get("placement_scope", "")
    if (official and not row.get("campus") and year == YEARS[-1] and isinstance(route, list)
            and len(route) > 1 and row.get("placement_source")):
        first = route[0].get("campus") if isinstance(route[0], dict) else route[0]
        if isinstance(first, str) and first and re.search(
                rf"(?:前[一二三四1234]年|第[一1](?:学)?年)在?{re.escape(key(first))}", key(basis)):
            return dict(row, campus=first, placement_scope=f"{year}级第一学年 · {basis}")
    if row.get("campus") or row.get("placement_source"):
        return row
    candidate = None if official else hinted_campus(row, known)
    name = key(row["major"])
    qualifier = re.match(r"\([^()]{1,60}\)", key(row.get("major_note")))
    if candidate:
        labels = (name, name + qualifier[0]) if qualifier else (name,)
        if any(rule["block_secondary_campus"] for label in labels for rule in directory.major_rules.get((year, label), [])):
            return row
        return dict(row, campus=candidate, placement_source=url, placement_scope="分省招生计划备注所列办学地点（二次汇编）")
    context = " ".join(normalize(row.get(field)) for field in ("major", "major_note", "batch"))
    if single and not (ACADEMIC_STAGE.search(context) or SPECIAL_LOCATION.search(context)):
        if name not in single[2] and (not qualifier or name + qualifier[0] not in single[2]):
            return dict(row, campus=single[0], placement_source=single[1], placement_scope="当届招生资料所列统一本科教学地点")
    return row


SCHEMA = """
CREATE TABLE province_plan (
  id INTEGER PRIMARY KEY, school TEXT, year INTEGER, province TEXT, kind TEXT, scope TEXT,
  sources TEXT, total INTEGER, assigned INTEGER, campus_only INTEGER, pending INTEGER,
  published_detail_complete INTEGER, UNIQUE(school, year, province)
);
CREATE TABLE plan_detail (
  plan_id INTEGER, major TEXT, subject TEXT, batch TEXT, major_code TEXT, group_code TEXT,
  seats INTEGER, college TEXT, campus TEXT, raw_campus TEXT, status TEXT,
  college_sources TEXT, campus_sources TEXT, campus_basis TEXT, raw_record TEXT,
  FOREIGN KEY(plan_id) REFERENCES province_plan(id)
);
"""


def audit_plan(db, school, year, province, plan, official, directory, known, single):
    refs = sources(plan.get("source"))
    if not refs:
        raise ValueError(f"Missing plan source for {school}, {year}, {province}")
    rows = [add_location(row, year, official, known, single, refs[0], directory) for row in plan["rows"]]
    records = list(directory.use_plan(year, dict(plan, rows=rows), official, province))
    summary = directory.annual[year]
    pending = summary["not_allocated"] - summary["campus_only"]
    origin = {"school_archive_mirror": MIRROR_LABEL, "province_authority": PROVINCE_LABEL}.get(plan.get("source_kind"), OFFICIAL_LABEL)
    cursor = db.execute("INSERT INTO province_plan VALUES (NULL,?,?,?,?,?,?,?,?,?,?,?)", (
        school, year, province, origin if official else REFERENCE_LABEL, summary["scope"],
        json.dumps(refs, ensure_ascii=False), summary["total"], summary["allocated"], summary["campus_only"],
        pending, int(summary["row_detail_complete"])))
    db.executemany("INSERT INTO plan_detail VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
        (cursor.lastrowid, record["major"], record.get("subject"), record.get("batch"), record.get("major_code"),
         record.get("group"), record["count"], record.get("college"), record.get("campus"), record.get("raw_campus"),
         record["status"], record.get("college_sources"), record.get("campus_sources"), record.get("placement_scope"),
         json.dumps(rows[index], ensure_ascii=False, separators=(",", ":")) if index < len(rows) else None)
        for index, record in enumerate(records)))


def build_database(args, path):
    official = confirmed_plans(args.official, args.guangdong)
    extras = {school for school, _, _ in official}
    if args.include_directory:
        records = load(args.dataset / "school_directory.json")["schools"]
        registered = {key(name) for name in records}
        legacy = {key(row["name"]) for row in load(args.dataset / "index.json")} - registered
        extras.update(name for name, record in records.items()
                      if not any(key(alias) in legacy for alias in record.get("aliases", [])))
    directory, targets, map_names = load_directory(args.dataset, args.mappings, args.rosters, extras)
    names = school_names(args.dataset, targets)
    fill_provincial_plans(official, args.province_official, names)
    unsplit = {(school, year) for school, year, region in official if region == UNSPLIT}
    if any(region != UNSPLIT and (school, year) in unsplit for school, year, region in official):
        raise ValueError("Unsplit nationwide plans would overlap primary province records")
    platform = {location: plan for location, plan in platform_plans(args.platform, names)
                if location not in official and location[:2] not in unsplit}
    single = single_campus_evidence(args.mappings)
    campus_names = {school: location_names(directory[school]) for school in targets}
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(SCHEMA)
        def add(location, plan, verified):
            school, year, region = location
            if year in YEARS and (region in REGIONS or region == UNSPLIT):
                audit_plan(db, school, year, region, plan, verified, directory[school],
                           campus_names[school], single.get((school, year)))

        for location, plan in historical_plans(args.historical, names):
            if location not in official and location[:2] not in unsplit:
                add(location, plan, False)
                platform.pop(location, None)
        for location, plan in sorted(platform.items()):
            add(location, plan, False)
        for location, plan in sorted(official.items()):
            add(location, plan, True)
        db.execute("CREATE INDEX detail_plan ON plan_detail(plan_id)")
    return directory, targets, map_names


def results(db, directory, targets):
    reference_index = {}

    def reference_keys(raw):
        return [reference_index.setdefault(url, len(reference_index)) for url in json.loads(raw)]

    per_school = {school: {"annual": {}, "campuses": [], "colleges": {}, "college_totals": {}} for school in sorted(targets)}
    query = """
      SELECT school, year, province, kind, total, assigned, campus_only, pending, sources, published_detail_complete
      FROM province_plan ORDER BY school, year, province
    """
    for school, year, region, kind, total, assigned, campus_only, pending, refs, complete in db.execute(query):
        record = per_school[school]["annual"].setdefault(year, {"total": 0, "assigned": 0, "campus_only": 0,
                                                               "pending": 0, "regions": {}})
        record["total"] += total
        record["assigned"] += assigned
        record["campus_only"] += campus_only
        record["pending"] += pending
        origin = {OFFICIAL_LABEL: 1, MIRROR_LABEL: 2, PROVINCE_LABEL: 3}.get(kind, 0)
        values = [total, assigned, campus_only, origin, reference_keys(refs), complete]
        if region == UNSPLIT:
            record["unsplit"] = values
        else:
            record["regions"][region] = values

    for school, college, total in db.execute("""
        SELECT p.school, d.college, SUM(d.seats) FROM plan_detail d JOIN province_plan p ON d.plan_id=p.id
        WHERE COALESCE(d.college,'') != '' GROUP BY p.school, d.college ORDER BY p.school, d.college
    """):
        per_school[school]["colleges"][college] = {}
        if total > 0:
            per_school[school]["college_totals"][college] = total

    for school, year, reason, total in db.execute("""
        SELECT p.school, p.year,
            CASE WHEN d.major='' THEN '校方只公布了部分专业明细'
                 WHEN COALESCE(d.college,'')='' AND COALESCE(d.campus,'')='' THEN '缺少可确认的学院和教学校区'
                 WHEN COALESCE(d.college,'')='' THEN '缺少可确认的学院或大类分流名额'
                 ELSE '缺少对应届别的教学校区依据' END AS reason, SUM(d.seats)
        FROM province_plan p JOIN plan_detail d ON d.plan_id=p.id
        WHERE d.status<>'已归集' AND d.seats>0
        GROUP BY p.school,p.year,reason
    """):
        per_school[school]["annual"][year].setdefault("gaps", {})[reason] = total

    allocation = """
      SELECT p.school, d.campus, d.college, p.year, SUM(d.seats)
      FROM plan_detail d JOIN province_plan p ON d.plan_id=p.id
      WHERE COALESCE(d.campus,'') != '' AND d.seats > 0
      GROUP BY p.school, d.campus, d.college, p.year
    """
    places = defaultdict(lambda: defaultdict(lambda: {"assigned": Counter(), "campus_only": Counter(), "colleges": set()}))
    for school, campus, college, year, total in db.execute(allocation):
        record = places[school][campus]
        column = "assigned" if college else "campus_only"
        record[column][year] += total
        if college:
            record["colleges"].add(college)
            colleges = per_school[school]["colleges"].setdefault(college, {})
            colleges.setdefault(campus, {})[year] = total
    for school, value in per_school.items():
        addresses = directory[school].campuses
        for name in sorted(places[school].keys() | addresses.keys()):
            record = places[school][name]
            value["campuses"].append(dict(name=name, **addresses.get(name, {}),
                assigned=dict(record["assigned"]), campus_only=dict(record["campus_only"]),
                colleges=len(record["colleges"])))
        related = [name for name in SEPARATE_ADMISSION.get(school, ()) if name in targets]
        if related:
            value["separate_admission"] = related
    return {"years": YEARS, "provinces": REGIONS, "sources": list(reference_index), "schools": per_school}


def write_reports(folder, data, map_names, directory, priority):
    def table(name, header, rows):
        with (folder / name).open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(header)
            writer.writerows(rows)

    campuses, colleges, coverage, campus_coverage = [], [], [], []
    priority_colleges, priority_gaps = defaultdict(list), defaultdict(list)
    for school, row in data["schools"].items():
        roster = directory[school].colleges
        school_colleges = set(roster) | row["colleges"].keys()
        placed = sum(bool(row["colleges"].get(name) or roster.get(name, {}).get("placements"))
                     for name in school_colleges)
        teaching = sum(bool(row["colleges"].get(name) or any(p["kind"] in {"本科就读", "新生就读"}
                         for p in roster.get(name, {}).get("placements", []))) for name in school_colleges)
        if school in priority:
            tier = priority[school]
            if not school_colleges:
                for year in YEARS:
                    priority_colleges[tier].append([school, "", year, "", None, "缺可核验的院系名录", ""])
            for name in sorted(school_colleges):
                evidence = roster.get(name, {})
                placements = evidence.get("placements", [])
                allocated = row["colleges"].get(name, {})
                for year in YEARS:
                    applicable = [p for p in placements if not p.get("years") or year in p["years"]]
                    known = {campus: counts[year] for campus, counts in allocated.items() if year in counts}
                    teaching_places = {p["campus"] for p in applicable if p["kind"] in {"本科就读", "新生就读"}}
                    all_places = set(known) | {p["campus"] for p in applicable}
                    if known:
                        reason = "已有部分名额可归集，完整性须结合分省覆盖和大类分流核验"
                    elif teaching_places:
                        reason = "有就读资料，缺可关联的分省专业名额或适用范围待核对"
                    elif applicable:
                        reason = "现有地点资料仅能确认报到、办公或院系分布等，缺该届本科就读依据"
                    else:
                        reason = "缺该届本科教学校区依据，或招生资料未单列该学院"
                    refs = sorted(set(evidence.get("sources", ())) | {p["source"] for p in applicable})
                    priority_colleges[tier].append([school, name, year, "、".join(sorted(all_places)),
                                                     sum(known.values()) if known else None, reason, " | ".join(refs)])
            for year in YEARS:
                summary = row["annual"].get(year, {})
                for reason, count in summary.get("gaps", {}).items():
                    priority_gaps[tier].append([school, year, reason, count, ""])
                missing_regions = [region for region in REGIONS if region not in summary.get("regions", {})]
                if missing_regions:
                    reason = "有未分省计划，以下地区缺分省记录" if summary.get("unsplit") else "缺已核对的分省记录，无法区分未招生和未取得原表"
                    priority_gaps[tier].append([school, year, reason, None, "、".join(missing_regions)])
        campus_coverage.append([school, "是" if school in map_names else "否", len(school_colleges), placed,
                                teaching, len(school_colleges) - placed, len(row["campuses"]),
                                sum(bool(c["assigned"] or c["campus_only"]) for c in row["campuses"])])
        for year in YEARS:
            summary = row["annual"].get(year, {})
            regions = summary.get("regions", {})
            coverage.append([school, "是" if school in map_names else "否", year, len(regions),
                             sum(r[3] > 0 for r in regions.values()), summary.get("total"), summary.get("assigned"),
                             summary.get("campus_only"), summary.get("pending"),
                             "校方未分省发布" if summary.get("unsplit") else "、".join(p for p in REGIONS if p not in regions)])
        for campus in row["campuses"]:
            for year in YEARS:
                campuses.append([school, campus["name"], campus.get("location", ""), year,
                                 campus["assigned"].get(year), campus["campus_only"].get(year), campus.get("source", "")])
            if campus["assigned"] or campus["campus_only"]:
                campuses.append([school, campus["name"], campus.get("location", ""), "已知四年小计",
                                 sum(campus["assigned"].values()), sum(campus["campus_only"].values()), campus.get("source", "")])
        for college, places in row["colleges"].items():
            for campus, annual in places.items():
                colleges.append([school, college, campus, *[annual.get(y) for y in YEARS], sum(annual.values())])
    table("高校分年分省覆盖.csv", ["学校", "原地图学校", "年份", "有记录地区", "校方原表地区", "计划小计", "按学院归集", "仅确认校区", "待确认校区", "无记录地区"], coverage)
    table("各校区全国招生名额.csv", ["学校", "校区", "地址", "年份", "按学院归集", "仅确认校区", "地址来源"], campuses)
    table("学院各校区全国招生名额.csv", ["学校", "学院", "校区", *YEARS, "已知合计"], colleges)
    table("高校院系校区覆盖.csv", ["学校", "原地图学校", "已收录院系", "有校区资料", "有本科教学资料", "校区待核验", "已收录校区", "可估算名额的校区"], campus_coverage)
    for tier in sorted(set(priority.values())):
        table(f"{tier}逐校逐院待核验.csv", ["学校", "学院", "入学届别", "已收录地点", "已归集名额", "核验结果或缺失原因", "院系及地点来源"], priority_colleges[tier])
        table(f"{tier}逐校逐年缺口.csv", ["学校", "年份", "缺失原因", "涉及名额", "涉及省级地区"], priority_gaps[tier])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--historical", required=True, type=Path)
    parser.add_argument("--dataset", type=Path, default=Path("dataset"))
    parser.add_argument("--output", type=Path, default=Path("dataset/national_plan.json"))
    parser.add_argument("--include-directory", action="store_true", help="Include historical data for every listed undergraduate institution")
    parser.add_argument("--platform", nargs="+", type=Path, default=[])
    parser.add_argument("--official", nargs="+", type=Path, default=[])
    parser.add_argument("--province-official", nargs="*", type=Path, default=[])
    parser.add_argument("--guangdong", nargs="+", type=Path, default=[])
    parser.add_argument("--mappings", nargs="+", type=Path, default=[])
    parser.add_argument("--rosters", type=Path)
    args = parser.parse_args()
    args.archive.mkdir(parents=True, exist_ok=True)
    destination = args.archive / "全国分省招生归集.sqlite3"
    temporary = destination.with_suffix(".tmp")
    temporary.unlink(missing_ok=True)
    directory, targets, map_names = build_database(args, temporary)
    with closing(sqlite3.connect(temporary)) as db:
        data = results(db, directory, targets)
        assert db.execute("PRAGMA quick_check").fetchone() == ("ok",)
    temporary.replace(destination)
    priority = {row["name"]: row["tier"] for row in load(args.dataset / "index.json")
                if row.get("tier") in {"985", "211", "双一流"}}
    priority.update({name: "独立学院" for name, record in load(args.dataset / "school_directory.json")["schools"].items()
                     if record.get("school_type") == "独立学院"})
    write_reports(args.archive, data, map_names, directory, priority)
    args.output.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{len(data['schools'])} schools, {len(data['sources'])} source URLs")


if __name__ == "__main__":
    main()
