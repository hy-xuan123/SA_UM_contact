"""Save public all-subject plan results by school, province, and year."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import requests

from archive_national_plans import PROVINCES
from import_gd_plan_bulk import BAIDU_URL, Pace, SESSION, key, read_journal


PROVIDER_NAMES = {"华北电力大学": "华北电力大学(北京)", "第二军医大学": "海军军医大学",
                  "第四军医大学": "空军军医大学", "山东大学威海分校": "山东大学(威海)",
                  "国防科技大学": "中国人民解放军国防科技大学"}


def archive_query(task, pace):
    school, query, year, province = task
    if not hasattr(SESSION, "value"):
        SESSION.value = requests.Session()
        SESSION.value.trust_env = False
        SESSION.value.headers["User-Agent"] = "Mozilla/5.0"
    record = {"school": school, "query": query, "year": year, "province": province, "rows": []}
    expected = None
    try:
        while expected is None or len(record["rows"]) < expected:
            pace.wait()
            offset = len(record["rows"])
            response = SESSION.value.get(BAIDU_URL, params={"query": query, "province": province, "year": year,
                                                          "pn": offset, "rn": 200}, timeout=(6, 18))
            response.raise_for_status()
            payload = response.json()
            if payload.get("errno") not in (0, "0"):
                raise ValueError(f"provider error {payload.get('errno')}")
            data = payload.get("data") or {}
            if not data.get("list") and not data.get("disp_num") and expected is None:
                record["empty"] = True
                break
            resolved = parse_qs(urlsplit(data["url"]).query).get("word", [None])[0]
            count = int(data["disp_num"])
            rows = data["list"]
            if expected is None:
                expected = count
                record.update(source=data["url"], resolved=resolved, expected=count)
            if (int(data["pn"]) != offset or expected != count or resolved != record["resolved"] or not rows
                    or offset + len(rows) > expected):
                raise ValueError("inconsistent pagination")
            record["rows"].extend(rows)
    except (requests.RequestException, ValueError, KeyError, TypeError) as error:
        record["error"] = str(error)
    return record


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("--dataset", type=Path, default=Path("dataset"))
    cli.add_argument("--missing-historical", type=Path)
    cli.add_argument("--historical-only", action="store_true")
    cli.add_argument("--priority-only", action="store_true")
    cli.add_argument("--tier", choices=["985", "211"])
    cli.add_argument("--school", nargs="+", help="Query explicitly named admissions entries")
    cli.add_argument("--years", nargs="+", type=int, choices=[2023, 2024, 2025, 2026], default=[2026])
    cli.add_argument("--history-gaps", type=Path, help="Use a built national plan to select missing 2023–2025 rows")
    cli.add_argument("--finished-queries", nargs="+", type=Path, default=[])
    args = cli.parse_args()
    rows = sorted(json.loads((args.dataset / "index.json").read_text(encoding="utf-8")),
                  key=lambda row: ({"985": 0, "211": 1}.get(row["tier"], 2), row["name"]))
    schools = list(dict.fromkeys(args.school or [row["name"] for row in rows
                                 if (not args.tier or args.tier == row["tier"])
                                 and (not args.priority_only or row["tier"] in {"985", "211"})]))
    if args.historical_only and not (args.missing_historical or args.history_gaps):
        cli.error("--historical-only requires --missing-historical or --history-gaps")
    probes = [] if args.historical_only else [(year, name) for year in args.years for name in PROVINCES.values()]
    if args.missing_historical:
        manifest = json.loads(args.missing_historical.read_text(encoding="utf-8"))
        probes += [(row["year"], row["province"]) for row in manifest if "rows" not in row]
    targets = {(name, year, province) for name in schools for year, province in probes}
    if args.history_gaps:
        coverage = json.loads(args.history_gaps.read_text(encoding="utf-8"))["schools"]
        for school in schools:
            for year in (2023, 2024, 2025):
                present = coverage.get(school, {}).get("annual", {}).get(str(year), {}).get("regions", {})
                targets.update((school, year, province) for province in PROVINCES.values() if province not in present)
    done = {(row["school"], row["year"], row["province"]) for path in [args.output, *args.finished_queries]
            for row in read_journal(path) if not row.get("error")}
    priority = {school: rank for rank, school in enumerate(schools)}
    tasks = [(name, PROVIDER_NAMES.get(name, name), year, province) for name, year, province in
             sorted(targets - done, key=lambda row: (priority[row[0]], row[1], row[2]))]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    print(f"{len(tasks)} province queries", flush=True)
    pace = Pace(0.24)
    with ThreadPoolExecutor(max_workers=8) as executor, args.output.open("a", encoding="utf-8") as stream:
        jobs = [executor.submit(archive_query, task, pace) for task in tasks]
        positive = mismatched = failed = 0
        for index, job in enumerate(as_completed(jobs), 1):
            row = job.result()
            stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
            stream.flush()
            positive += bool(row["rows"])
            failed += bool(row.get("error"))
            mismatched += bool(row.get("resolved") and key(row["resolved"]) != key(row["query"]))
            if index % 50 == 0 or index == len(tasks):
                print(f"{index}/{len(tasks)} archived, {positive} with records, {mismatched} name redirects, {failed} failures", flush=True)


if __name__ == "__main__":
    main()
