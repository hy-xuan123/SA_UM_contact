"""Build address records and a review report from locally archived official pages."""

import argparse
import csv
import json
import re
import unicodedata
from pathlib import Path
from urllib.parse import urldefrag, urlsplit

RETRIEVED_ON = "2026-12-02"


def normalize(value):
    return re.sub(r"[\s·、]", "", unicodedata.normalize("NFKC", value or ""))


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def get_old_locations(dataset):
    locations = {}
    for name in ("enrollment_profiles", "campus_profiles"):
        for school, profile in read_json(dataset / f"{name}.json")["schools"].items():
            for campus in profile.get("campuses", []):
                if campus.get("location"):
                    locations[school, normalize(campus["name"])] = campus
    return locations


def build(archive, dataset):
    candidates = dict(
        json.loads(line)
        for line in (archive / "候选地址摘录.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    )
    snapshot_index = archive / "直接来源快照索引.json"
    direct_snapshots = read_json(snapshot_index) if snapshot_index.exists() else {}
    schools = {}
    old_locations = get_old_locations(dataset)
    for line in (archive / "已核验地址.txt").read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        school, pointer, name, address, *tail = line.split("|")
        source = pointer
        archived_html = None
        if pointer.isdecimal():
            source, archived_html, _ = candidates[school][int(pointer) - 1]
        source = re.sub(r";jsessionid=[^/?#;]+", "", source, flags=re.IGNORECASE)
        parsed = urlsplit(source)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError(f"{school} {name}: invalid address source")
        profile = schools.setdefault(school, {"campuses": []})
        record = {
            "location": address,
            "source": source,
            "retrieved_on": RETRIEVED_ON,
        }
        snapshot = f"原网页/{archived_html}" if archived_html else direct_snapshots.get(urldefrag(source).url)
        if snapshot:
            record["source_file"] = snapshot
        if not name:
            if "institution_address" in profile:
                raise ValueError(f"{school}: duplicate reported institution address")
            profile["institution_address"] = record
            continue
        record["name"] = name.removesuffix("!")
        if any(normalize(c["name"]) == normalize(record["name"]) for c in profile["campuses"]):
            raise ValueError(f"{school} {name}: duplicate campus")
        if name.endswith("!"):
            if "main_campus" in profile:
                raise ValueError(f"{school}: two campuses marked as primary")
            profile["main_campus"] = record["name"]
            profile["main_campus_source"] = source
        if tail and tail[0]:
            record["aliases"] = tail[0].split(",")
        if len(tail) > 1 and tail[1]:
            record["as_of"] = tail[1]
        if len(tail) > 2 and tail[2]:
            record["notes"] = tail[2]
        for campus_name in [record["name"], *record.get("aliases", [])]:
            old = old_locations.get((school, normalize(campus_name)))
            if old:
                record["prior_location"] = old["location"]
                record["address_review"] = (
                    "已有地址复核相符"
                    if normalize(old["location"]) == normalize(address)
                    else "已核对校方地址并保留原文"
                )
                break
        else:
            record["address_review"] = "本次补录校区地址"
        profile["campuses"].append(record)
    return {"retrieved_on": RETRIEVED_ON, "schools": dict(sorted(schools.items()))}


def save_csv(archive, dataset, data):
    file = archive / "高校与校区地址核验.csv"
    school_names = set(data["schools"]) | {
        item["name"] for item in read_json(dataset / "index.json")
    }
    fields = [
        "学校", "记录类型", "校区", "本次校址", "原页面地址", "核验状态",
        "来源", "源网页快照", "文件日期", "抓取日期",
    ]
    legacy = get_old_locations(dataset)
    with file.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(fields)
        for name in sorted(school_names):
            profile = data["schools"].get(name, {})
            locations = [("校区", c) for c in profile.get("campuses", [])]
            if "institution_address" in profile:
                locations.append(("校方公布校址", profile["institution_address"]))
            checked_legacy_names = {
                normalize(campus_name)
                for _, loc in locations
                for campus_name in [loc.get("name", ""), *loc.get("aliases", [])]
                if campus_name
            }
            unverified = [
                item for (school, campus_name), item in legacy.items()
                if school == name and campus_name not in checked_legacy_names
            ]
            if not locations and not unverified:
                writer.writerow([name, "", "", "", "", "待完成官方地址复核", "", "", "", RETRIEVED_ON])
            for category, loc in locations:
                campus = loc.get("name", "")
                if campus and campus == profile.get("main_campus"):
                    category = "主校区"
                writer.writerow([
                    name, category, campus, loc["location"], loc.get("prior_location", ""),
                    loc.get("address_review", "已核对校方公布校址"),
                    loc["source"], loc.get("source_file", ""), loc.get("as_of", ""), RETRIEVED_ON,
                ])
            for loc in unverified:
                writer.writerow([
                    name, "原校区", loc["name"], "", loc["location"], "原有地址待独立复核",
                    loc.get("source", ""), "", "", RETRIEVED_ON,
                ])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--dataset", type=Path, default=Path("dataset"))
    args = parser.parse_args()
    data = build(args.archive, args.dataset)
    output = args.dataset / "campus_locations.json"
    output.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    save_csv(args.archive, args.dataset, data)
    print(
        len(data["schools"]),
        sum(len(s["campuses"]) for s in data["schools"].values()),
        sum("main_campus" in s for s in data["schools"].values()),
    )
