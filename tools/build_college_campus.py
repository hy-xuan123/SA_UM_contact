"""Join Guangdong plan rows to source-backed colleges and campus assignments."""

import argparse
import csv
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlsplit

YEARS = (2023, 2024, 2025, 2026)
PLACE_TYPES = {"本科就读", "新生就读"}


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def key(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(value or ""))).casefold()


def valid_source(value):
    parsed = urlsplit(str(value or ""))
    return parsed.scheme in {"https", "http"} and bool(parsed.netloc)


def sources(value):
    if isinstance(value, str):
        value = [value]
    return list(dict.fromkeys(url for url in value or [] if valid_source(url)))


def scope_key(value):
    return key(value).replace("物理类、历史类", "历史类、物理类")


def select_plan(official, reference):
    if not official:
        return reference, False
    if (official.get("published_total") and not official["rows"] and reference and reference["complete"]
            and scope_key(official["scope"]) == scope_key(reference["scope"])
            and sum(row["count"] for row in reference["rows"]) == official["published_total"]):
        return dict(reference, source=sources(official["source"]) + sources(reference["source"]),
                    scope=official["scope"], published_total=official["published_total"]), False
    return official, True


class School:
    def __init__(self):
        self.colleges = {}
        self.college_aliases = {}
        self.campuses = {}
        self.campus_aliases = {}
        self.college_rules = defaultdict(list)
        self.major_rules = defaultdict(list)
        self.roster_sources = []
        self.roster_complete = False
        self.annual = {}
        self.allocations = defaultdict(Counter)
        self.college_quota = defaultdict(Counter)
        self.campus_basis = defaultdict(set)
        self.plan_links = defaultdict(set)
        self.derived_places = defaultdict(set)

    def campus(self, name):
        found = self.campus_aliases.get(key(name))
        if found:
            return found
        if not name:
            return None
        # Composite locations and general descriptions cannot receive the whole row.
        if key(name) in {"学校", "校本部", "校区", "主校区", "学校本部", "本部", "待定"}:
            return None
        if (any(char in name for char in "/、；;，,+＋|—→")
                or re.search(r"(?:[一二三四1234]年级|大[一二三四]|分别|前[一二三四]年|后[一二三四]年|之间)", name)
                or re.search(r"(?:校区|校园)(?:和|及|与|或|至|到).*(?:校区|校园)", name)):
            return None
        if re.search(r"(?:校区|校园|校本部|分校|教学点|院区)$", name):
            return name.strip()
        return None

    def record_campus(self, item):
        name = item.get("name")
        if not name:
            return
        record = self.campuses.setdefault(name, {})
        if item.get("location"):
            record.update(location=item["location"], source=item.get("source"))
        for alias in [name, *item.get("aliases", [])]:
            alias_key = key(alias)
            if alias_key not in self.campus_aliases:
                self.campus_aliases[alias_key] = name
            elif self.campus_aliases[alias_key] != name:
                self.campus_aliases[alias_key] = None

    def college(self, name, *refs, aliases=()):
        if not name:
            return None
        normalized = key(name)
        title = self.college_aliases.get(normalized) or name.strip()
        self.college_aliases[normalized] = title
        entry = self.colleges.setdefault(title, {"sources": set(), "placements": []})
        entry["sources"].update(sources(refs))
        for alias in aliases:
            self.college_aliases.setdefault(key(alias), title)
        return title

    def placement(self, row):
        name, source = row.get("college"), row.get("source")
        if not name or not valid_source(source):
            return
        title = self.college(name, row.get("major_source") or source)
        entries = row.get("years", [])
        if not isinstance(entries, list):
            entries = [entries]
        years = tuple(int(y) for y in entries if str(y).isdigit() and int(y) in YEARS)
        campus = self.campus(row.get("campus"))
        major = key(row.get("major"))
        kind = row.get("kind") or "校方分布"
        scope = row.get("scope") or kind
        provinces = row.get("provinces") or []
        if not provinces and re.search(r"(?:广东(?:省)?(?:招生|普通|综合|本科|生源|艺术|地方|计划)|在粤|粤生)", scope):
            provinces = ["广东"]
        rule = {
            "name": title, "campus": campus, "source": source, "kind": kind,
            "use_campus": row.get("allocation") is True and kind in PLACE_TYPES,
            "major_source": row.get("major_source") or source,
            "provinces": provinces,
            "block_secondary_campus": row.get("block_secondary_campus") is True,
        }
        for year in years:
            if major:
                self.major_rules[(year, major)].append(rule)
            elif rule["use_campus"] and campus:
                self.college_rules[(year, title)].append(rule)
        if row.get("campus"):
            entry = {"campus": campus or row["campus"], "scope": scope,
                     "kind": kind, "source": source}
            if years:
                entry["years"] = sorted(set(years))
            for field in ("major", "as_of", "notes"):
                if row.get(field):
                    entry[field] = row[field]
            self.colleges[title]["placements"].append(entry)

    def import_staging(self, data):
        self.roster_complete |= data.get("roster_complete") is True
        self.roster_sources.extend(sources([data.get("roster_source")]))
        for entry in data.get("colleges", []):
            if isinstance(entry, dict):
                self.college(entry["name"], entry.get("source"), aliases=entry.get("aliases", []))
        for row in data.get("placements", []):
            self.placement(row)

    def use_plan(self, year, plan, official, province="广东"):
        refs = sources(plan.get("source"))
        if not refs:
            raise ValueError(f"Plan {year} has no valid source")
        annual = Counter()
        for row in plan.get("rows", []):
            count = row["count"]
            if type(count) is not int or count < 0 or not row.get("major"):
                raise ValueError(f"Invalid admission row {year}: {row}")
            annual["rows"] += 1
            annual["rows_total"] += count
            major = key(row["major"])
            plain_major = re.sub(r"\((?:包含专业|含专业|办学地点|就读地点|培养地点|学习地点)[:：].*\)$", "", major)
            qualifier = re.match(r"\([^()]{1,60}\)", key(row.get("major_note")))
            qualified = self.major_rules.get((year, major + qualifier[0]), []) if qualifier else []
            same_name_rules = qualified or self.major_rules.get((year, major)) or self.major_rules.get((year, plain_major), [])
            major_rules = [rule for rule in same_name_rules
                           if not rule["provinces"] or province in rule["provinces"]]
            names = {rule["name"] for rule in major_rules}
            title = self.college(row["college"], row.get("college_source") or refs[0]) if row.get("college") else None
            if title:
                college_sources = sources([row.get("college_source")]) or refs
            elif len(names) == 1:
                title = next(iter(names))
                college_sources = list(dict.fromkeys(rule["major_source"] for rule in major_rules))
            else:
                college_sources = []
            if title:
                self.college_quota[title][year] += count
                annual["college_mapped"] += count
            rule_set = [rule for rule in [*major_rules, *self.college_rules.get((year, title), [])]
                        if rule["name"] == title and rule["campus"] and rule["use_campus"]
                        and (not rule["provinces"] or province in rule["provinces"])]
            major_campuses = {r["campus"] for r in rule_set if r in major_rules}
            rule_campuses = major_campuses or {r["campus"] for r in rule_set}
            campus = self.campus(row.get("campus"))
            place_sources = sources([row.get("placement_source")])
            campus_basis = row.get("placement_scope") or "招生资料列出的办学地点"
            if title and campus and place_sources and "报到" in campus_basis:
                self.derived_places[title].add((year, campus, campus_basis, place_sources[0]))
                campus = None
                place_sources = []
            if campus and place_sources and (official or not rule_campuses or campus in rule_campuses):
                pass
            elif len(rule_campuses) == 1:
                campus = next(iter(rule_campuses))
                location_rules = [r for r in rule_set if r["campus"] == campus]
                place_sources = list(dict.fromkeys(r["source"] for r in location_rules))
                campus_basis = "、".join(sorted({r["kind"] for r in location_rules}))
            else:
                campus = None
                place_sources = []
            complete = bool(title and campus and place_sources)
            if complete:
                self.allocations[title, campus][year] += count
                self.campus_basis[title, campus].add(campus_basis)
                self.plan_links[title, campus].update([*place_sources, *college_sources])
                annual["allocated"] += count
                self.campuses.setdefault(campus, {})
                scope = campus_basis if official else f"{campus_basis}（二次资料）"
                self.derived_places[title].add((year, campus, scope, place_sources[0]))
            elif campus:
                annual["campus_only"] += count
            detail = {
                "year": year, "major": row["major"], "college": title or "", "campus": campus or "",
                "raw_campus": row.get("campus", ""), "count": count, "subject": row.get("subject", ""),
                "batch": row.get("batch", ""), "group": row.get("group", ""), "major_code": row.get("major_code", ""),
                "kind": "校方计划" if official else "二次资料", "scope": plan.get("scope", ""),
                "status": "已归集" if complete else "缺学院归属" if not title else "校区归属待核对",
                "plan_sources": " | ".join(refs), "college_sources": " | ".join(college_sources),
                "campus_sources": " | ".join(place_sources), "placement_scope": campus_basis if campus else "",
            }
            yield detail
        published = plan.get("published_total")
        total = annual["rows_total"] if published is None else published
        if type(total) is not int or annual["rows_total"] > total:
            raise ValueError(f"{year} row total {annual['rows_total']} exceeds published count {total}")
        missing_detail = total - annual["rows_total"]
        if missing_detail:
            yield {"year": year, "major": "", "count": missing_detail, "kind": "校方计划",
                   "scope": plan.get("scope", ""), "status": "校方公布总额与已收录明细的差额",
                   "plan_sources": " | ".join(refs)}
        self.annual[year] = {
            "scope": plan.get("scope", ""), "total": total, "allocated": annual["allocated"],
            "college_mapped": annual["college_mapped"], "campus_only": annual["campus_only"],
            "not_allocated": total - annual["allocated"],
            "confirmed_total": plan.get("complete") is True or (official and published is not None),
            "row_detail_complete": plan.get("complete") is True,
            "reference": not official, "sources": refs,
        }

    def summary(self):
        by_campus = defaultdict(Counter)
        result = []
        for name, details in sorted(self.colleges.items()):
            plan = self.college_quota[name]
            places = list(details["placements"])
            for year, campus, scope, source in sorted(self.derived_places[name]):
                if not any(p["campus"] == campus and year in p.get("years", []) and p["source"] == source
                           and not p.get("major") for p in places):
                    places.append({"campus": campus, "scope": scope, "kind": "招生计划归属",
                                   "source": source, "years": [year]})
            # When the same year and scope are proven by a whole-college entry, omit redundant program display rows.
            overall = {(p["campus"], p["scope"], tuple(p.get("years", []))) for p in places if not p.get("major")}
            unique = {json.dumps(p, sort_keys=True, ensure_ascii=False): p for p in places
                      if not p.get("major") or (p["campus"], p["scope"], tuple(p.get("years", []))) not in overall}
            campus_rows = []
            for (college, campus), annual in self.allocations.items():
                if name == college:
                    by_campus[campus].update(annual)
                    campus_rows.append({"name": campus, "annual": annual, "total": sum(annual.values()),
                                        "basis": sorted(self.campus_basis[college, campus]),
                                        "sources": sorted(self.plan_links[college, campus])})
            result.append({
                "name": name, "placements": list(unique.values()), "sources": sorted(details["sources"]),
                "annual": plan, "total": sum(plan.values()) if plan else None, "campus_plan": campus_rows,
            })
        plan_years = {year for year in self.annual if self.annual[year]["confirmed_total"]}
        same_scope = len({scope_key(r["scope"]) for r in self.annual.values()}) <= 1
        return {
            "roster_complete": self.roster_complete,
            "roster_sources": sorted(set(self.roster_sources)),
            "colleges": result,
            "annual": self.annual,
            "four_year_comparable": plan_years == set(YEARS) and same_scope,
            "campuses": [
                {"name": title, **point, "annual": by_campus[title],
                 "total": sum(by_campus[title].values()) if by_campus[title] else None,
                 "colleges_mapped": sum(title == c for _, c in self.allocations)}
                for title, point in sorted(self.campuses.items())
                if point.get("location") or title in by_campus
            ],
        }


def load_directory(data, mapping_paths, rosters, additional_names=()):
    contact = load(data / "index.json")
    map_names = {row["name"] for row in contact}
    names = map_names | set(additional_names)
    schools = defaultdict(School)
    mappings = [load(filepath)["schools"] for filepath in mapping_paths]
    names.update(name for mapping in mappings for name in mapping)
    for name, campus in load(data / "campus_locations.json")["schools"].items():
        for point in campus.get("campuses", []):
            schools[name].record_campus(point)
    for name, profile in load(data / "campus_profiles.json")["schools"].items():
        school = schools[name]
        for location in profile.get("campuses", []):
            if not school.campus(location["name"]) in school.campuses:
                school.record_campus(location)
            for college in location.get("colleges", []):
                school.placement(dict(college=college, campus=location["name"], source=location.get("colleges_source"),
                                      scope="校方公布的校区院系分布"))
        for placement in profile.get("college_placements", []):
            school.placement(dict(placement, years=[]))
    for mapping in mappings:
        for name, mapping_row in mapping.items():
            for campus in mapping_row.get("campuses", []):
                schools[name].record_campus(campus)
    for mapping in mappings:
        for name, mapping_row in mapping.items():
            schools[name].import_staging(mapping_row)
    for name, records in load(data / "colleges.json").items():
        if name in names:
            for row in records:
                schools[name].college(row["name"], row.get("url"))
    if rosters:
        for line in rosters.read_text(encoding="utf-8").splitlines():
            name, rows, _ = json.loads(line)
            if name in names:
                for row in rows:
                    if row["name"].endswith(("体系", "栏目", "公告", "一览", "概况", "简介")):
                        continue
                    schools[name].college(row["name"], row.get("source"), row.get("unit_url"))
                    schools[name].roster_sources += sources([row.get("source")])
    return schools, names, map_names


def build(args):
    official_plans = defaultdict(dict)
    for filepath in args.plans:
        for name, record in load(filepath)["schools"].items():
            for year, plan in record["years"].items():
                year = int(year)
                if year in official_plans[name]:
                    raise ValueError(f"{name} {year} official plan specified twice")
                if year in YEARS:
                    official_plans[name][year] = plan
    schools, names, map_names = load_directory(args.dataset, args.mappings, args.rosters, official_plans)
    references = load(args.reference)["schools"] if args.reference else {}
    details = []
    output = {}
    for name in sorted(names):
        school = schools[name]
        for year in YEARS:
            plan, official = select_plan(official_plans[name].get(year),
                                         references.get(name, {}).get("years", {}).get(str(year)))
            if plan:
                for row in school.use_plan(year, plan, official):
                    details.append(dict(school=name, **row))
        output[name] = school.summary()
    return {"years": YEARS, "schools": output}, details, map_names


def csv_table(path, rows, header):
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, header)
        writer.writeheader()
        writer.writerows(rows)


def save_reports(folder, result, details, map_schools):
    folder.mkdir(parents=True, exist_ok=True)
    if details:
        columns = ["school", "year", "major", "college", "campus", "raw_campus", "count", "subject", "batch",
                   "group", "major_code", "kind", "scope", "status", "plan_sources", "college_sources",
                   "campus_sources", "placement_scope"]
        csv_table(folder / "招生计划逐条归集.csv", details, columns)
        csv_table(folder / "待核验招生名额.csv", (row for row in details if row["status"] != "已归集"), columns)
    mapped = []
    location_rows = []
    counts = []
    coverage = []
    for school, record in result["schools"].items():
        annual = record["annual"].values()
        coverage.append({"学校": school, "原地图学校": "是" if school in map_schools else "否",
                         "已收录院系": len(record["colleges"]),
                         "有校区依据的院系": sum(bool(c["placements"]) for c in record["colleges"]),
                         "有计划归集的学院": sum(bool(c["campus_plan"]) for c in record["colleges"]),
                         "已有名额的校区": sum(c["total"] is not None for c in record["campuses"]),
                         "已收录名额": sum(y["total"] for y in annual) if annual else None,
                         "已归集名额": sum(y["allocated"] for y in annual) if annual else None,
                         "待归集名额": sum(y["not_allocated"] for y in annual) if annual else None,
                         "已有计划年份": "、".join(map(str, record["annual"])),
                         "四年同口径": "是" if record["four_year_comparable"] else "待核验"})
        points = {point["name"]: point for point in record["campuses"]}
        for college in record["colleges"]:
            for placement in college["placements"] or [{}]:
                name = placement.get("campus", "")
                location_rows.append({"学校": school, "学院": college["name"], "校区": name,
                                      "地址": points.get(name, {}).get("location", ""),
                                      "届别": "、".join(map(str, placement.get("years", []))),
                                      "专业": placement.get("major", ""), "口径": placement.get("scope", ""),
                                      "状态": "有归属依据" if name else "校区待核验",
                                      "来源": placement.get("source") or " | ".join(college["sources"])})
            for row in college["campus_plan"]:
                mapped.append({"学校": school, "校区": row["name"], "学院": college["name"],
                               **{str(y): row["annual"].get(y) for y in YEARS}, "已归集名额": row["total"],
                               "口径": " | ".join(row["basis"]), "归属来源": " | ".join(row["sources"])})
        for row in record["campuses"]:
            counts.append({"学校": school, "校区": row["name"], "地址": row.get("location", ""),
                           **{str(y): row["annual"].get(y) for y in YEARS}, "已归集名额": row["total"],
                           "有归集的学院数": row["colleges_mapped"], "地址来源": row.get("source", "")})
    csv_table(folder / "学院校区位置.csv", location_rows, ["学校", "学院", "校区", "地址", "届别", "专业", "口径", "状态", "来源"])
    years = [str(y) for y in YEARS]
    csv_table(folder / "校区按学院招生计划汇总.csv", mapped, ["学校", "校区", "学院", *years, "已归集名额", "口径", "归属来源"])
    csv_table(folder / "校区招生计划汇总.csv", counts, ["学校", "校区", "地址", *years, "已归集名额", "有归集的学院数", "地址来源"])
    csv_table(folder / "高校核验覆盖.csv", coverage, list(coverage[0]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=Path("dataset"))
    parser.add_argument("--plans", type=Path, nargs="+", default=[])
    parser.add_argument("--mappings", type=Path, nargs="+", default=[])
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--rosters", type=Path)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("dataset/college_campus_directory.json"))
    args = parser.parse_args()
    result, details, map_schools = build(args)
    save_reports(args.archive, result, details, map_schools)
    args.output.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(len(result["schools"]), len(details))


if __name__ == "__main__":
    main()
