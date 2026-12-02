"""Validate and total Guangdong undergraduate plans from archived school-level tables."""

import argparse
import csv
import json
import re
import unicodedata
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlparse

YEARS = ("2023", "2024", "2025", "2026")
DETAIL_COLUMNS = (
    "school", "year", "scope", "complete", "batch", "subject", "group", "major_code",
    "major", "college", "campus", "placement_scope", "school_code", "subject_requirements",
    "includes", "major_note", "notes", "source_row", "count", "source", "placement_source", "coverage_validation", "source_kind",
)
ROW_LABELS = DETAIL_COLUMNS[4:18]


def label(value):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value).strip())


def web_url(value):
    url = urlparse(value)
    return url.scheme in {"http", "https"} and url.netloc


def normalize_year(school, year, record):
    if year not in YEARS or not isinstance(record.get("complete"), bool) or not record.get("scope"):
        raise ValueError(f"{school} {year}: 需要明确年份、统计范围及资料完整性")
    refs = record["source"]
    if isinstance(refs, str):
        refs = [refs]
    if not refs or not all(web_url(url) for url in refs):
        raise ValueError(f"{school} {year}: 缺少来源")
    entries = []
    for row in record["rows"]:
        if type(row["count"]) is not int or row["count"] < 0 or not row["major"]:
            raise ValueError(f"{school} {year}: 无效计划记录 {row}")
        fields = {field: label(row[field]) for field in ROW_LABELS if row.get(field)}
        if fields.get("campus"):
            if not web_url(row.get("placement_source", "")):
                raise ValueError(f"{school} {year}: 校区分配缺少来源 {row}")
            fields.setdefault("placement_scope", "招生表办学地点")
            fields["placement_source"] = row["placement_source"]
        elif fields.get("placement_scope"):
            raise ValueError(f"{school} {year}: 缺少校区 {row}")
        entries.append({**fields, "count": row["count"]})
    announced = record.get("published_total")
    if announced is not None and (type(announced) is not int or announced < 0):
        raise ValueError(f"{school} {year}: 无效的校方公布合计")
    if not entries and announced is None:
        raise ValueError(f"{school} {year}: 无明细或公布合计")
    keys = [tuple(row.get(field, "") for field in ROW_LABELS) for row in entries]
    if len(set(keys)) != len(keys):
        raise ValueError(f"{school} {year}: 招生明细重复，需核对招生类别或学院归属")
    total = sum(row["count"] for row in entries)
    if announced is not None and (total > announced or record["complete"] and total != announced):
        raise ValueError(f"{school} {year}: 逐行合计 {total} 与公布合计 {announced} 不一致")
    return {"scope": record["scope"], "complete": record["complete"], "source": refs, "rows": entries,
            "published_total": announced, "coverage_validation": record.get("coverage_validation", ""),
            "source_kind": record.get("source_kind", "校方公布")}


def add_year(target, year, value):
    target[year] = target.get(year, 0) + value


def roll_up(school_years, reference=False):
    annual = {}
    major = defaultdict(dict)
    college = defaultdict(dict)
    campuses = defaultdict(dict)
    for year, record in sorted(school_years.items()):
        rows = record["rows"]
        announced = record["published_total"]
        annual[year] = {
            "total": sum(r["count"] for r in rows) if announced is None else announced,
            "total_complete": record["complete"] or announced is not None,
            "college_mapped": sum(r["count"] for r in rows if r.get("college")),
            "campus_mapped": sum(r["count"] for r in rows if r.get("campus")),
            "scope": record["scope"], "complete": record["complete"], "source": record["source"],
            "coverage_validation": record["coverage_validation"],
            "source_kind": record["source_kind"],
        }
        for row in rows:
            count = row["count"]
            add_year(major[(row["major"], row.get("college", ""))], year, count)
            if row.get("college"):
                add_year(college[(row["college"],)], year, count)
            if row.get("campus"):
                scope = "二次资料列出的办学地点" if reference else row["placement_scope"]
                add_year(campuses[(row["campus"], scope)], year, count)

    def records(grouped, keys):
        return [dict(zip(keys, names), by_year=values, total=sum(values.values()))
                for names, values in sorted(grouped.items())]

    comparable = len(annual) == len(YEARS) and all(y["total_complete"] for y in annual.values()) and len({
        y["scope"] for y in annual.values()
    }) == 1
    return {
        "annual": annual,
        "known_year_total": sum(y["total"] for y in annual.values()),
        "total": sum(y["total"] for y in annual.values()) if comparable else None,
        "majors": records(major, ("name", "college")),
        "colleges": records(college, ("name",)),
        "campuses": records(campuses, ("name", "scope")),
    }


def export_csv(archive, schools, summaries):
    def save(filename, fields, rows):
        with (archive / filename).open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, fields)
            writer.writeheader()
            writer.writerows(rows)

    detail_rows = (
        dict(row, school=school, year=year, scope=record["scope"], complete=record["complete"],
             source=" | ".join(record["source"]), coverage_validation=record["coverage_validation"],
             source_kind=record["source_kind"])
        for school, years in schools.items() for year, record in years.items() for row in record["rows"]
    )
    save("招生计划明细.csv", DETAIL_COLUMNS, detail_rows)
    fields = ("school", "name", "scope", "college", "covered_years", "four_year_complete", *YEARS, "total", "known_year_total")
    summary_rows = (
        dict(school=school, name=school, covered_years=len(years), four_year_complete=summary["total"] is not None,
             scope=" 或 ".join(sorted({rec["scope"] for rec in years.values()})),
             total=summary["total"], known_year_total=summary["known_year_total"], **{year: record["total"] for year, record in summary["annual"].items()})
        for school, years in schools.items() for summary in [summaries[school]]
    )
    save("学校年度计划汇总.csv", fields, summary_rows)
    for kind, name in (("majors", "专业"), ("colleges", "学院"), ("campuses", "校区")):
        rows = (
            dict(school=school, name=row["name"], college=row.get("college", ""), scope=row.get("scope", ""),
                 covered_years=len(row["by_year"]), known_year_total=row["total"], **row["by_year"])
            for school, summary in summaries.items() for row in summary[kind]
        )
        save(f"{name}已核验计划汇总.csv", fields, rows)


def write_json(path, schools):
    path.write_text(json.dumps(
        {"province": "广东省", "years": YEARS, "schools": schools}, ensure_ascii=False, indent=2
    ) + "\n", encoding="utf-8")


def campus_name_index(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        school: {label(alias): campus["name"] for campus in profile.get("campuses", [])
                 for alias in [campus["name"], *campus.get("aliases", [])]}
        for school, profile in data["schools"].items()
    }


def read_references(paths, campus_names):
    schools = defaultdict(dict)
    for path in paths:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        for school, entry in data["schools"].items():
            for year, record in entry["years"].items():
                previous = schools[school].get(year)
                if previous and (previous["complete"] or not record["complete"]):
                    continue
                working = dict(record, scope="广东普通本科批历史类、物理类（二次整理）")
                normalized = normalize_year(school, year, working)
                for row in normalized["rows"]:
                    raw_campus = row.get("campus")
                    canonical = campus_names.get(school, {}).get(raw_campus)
                    if canonical:
                        row["campus"] = canonical
                schools[school][year] = normalized
    return schools


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("inputs", nargs="+", type=Path)
    cli.add_argument("--output", type=Path, default=Path("dataset/guangdong_plan.json"))
    cli.add_argument("--archive", type=Path)
    cli.add_argument("--references", nargs="+", type=Path, default=[])
    cli.add_argument("--reference-archive", type=Path)
    cli.add_argument("--reference-output", type=Path)
    cli.add_argument("--reference-map", type=Path, default=Path("dataset/index.json"))
    cli.add_argument("--campus-directory", type=Path, default=Path("dataset/campus_locations.json"))
    args = cli.parse_args()
    schools = defaultdict(dict)
    for path in args.inputs:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        for school, entry in data["schools"].items():
            for year, record in entry["years"].items():
                if year in schools[school]:
                    raise ValueError(f"{path}: {school} {year} 重复")
                schools[school][year] = normalize_year(school, year, record)
    summaries = {school: roll_up(years) for school, years in sorted(schools.items())}
    write_json(args.output, summaries)
    if args.archive:
        args.archive.mkdir(parents=True, exist_ok=True)
        export_csv(args.archive, schools, summaries)
    if args.references:
        reference_schools = read_references(args.references, campus_name_index(args.campus_directory))
        reference_summaries = {school: roll_up(years, reference=True) for school, years in sorted(reference_schools.items())}
        if args.reference_archive:
            args.reference_archive.mkdir(parents=True, exist_ok=True)
            export_csv(args.reference_archive, reference_schools, reference_summaries)
        if args.reference_output:
            map_names = {row["name"] for row in json.loads(args.reference_map.read_text(encoding="utf-8"))}
            reference_years = {
                school: {
                    "annual": summary["annual"],
                    "total": summary["total"],
                    "known_year_total": summary["known_year_total"],
                    "campuses": summary["campuses"],
                }
                for school, summary in reference_summaries.items()
                if school in map_names and school not in summaries
            }
            write_json(args.reference_output, reference_years)


if __name__ == "__main__":
    main()
