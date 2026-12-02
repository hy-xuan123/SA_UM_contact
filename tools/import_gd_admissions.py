"""Build the website's Guangdong undergraduate filing data from six official tables.

Usage (Python 3.10+, PyMuPDF):
    python tools/import_gd_admissions.py PATH_TO_ARCHIVED_PDFS
"""

import argparse
import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from unicodedata import normalize

import pymupdf


EEA = "https://eea.gd.gov.cn"
BATCH = "普通本科批（正式投档）"
ARCHIVE_2024 = "2024年广东本科批正式投档表（合册）.pdf"
MIRROR_2024 = (
    "https://zhaosheng.szpu.edu.cn/__local/C/EE/F3/"
    "8747B84B905E4E518C85028238C_BE1AE0F1_1B3A6A.pdf"
)


@dataclass(frozen=True)
class Table:
    year: int
    subject: str
    post: str
    attachment: str
    mirror: str
    first_page: int
    last_page: int
    placed_total: int | None = None

    @property
    def filename(self):
        if self.year == 2024:
            return ARCHIVE_2024
        return f"{self.year}年广东本科普通类（{self.subject}）正式投档表.pdf"

    @property
    def source_id(self):
        return f"{self.year}-{'history' if self.subject == '历史' else 'physics'}"


TABLES = (
    Table(2024, "物理", "4458330", "0/554/554636/4458330.zip", MIRROR_2024, 1, 58, 209754),
    Table(2024, "历史", "4458330", "0/554/554636/4458330.zip", MIRROR_2024, 59, 87, 70827),
    Table(2025, "历史", "4746781", "0/585/585885/4746781.pdf",
          "https://img.gaokaozhitongche.com/uploads/file/2025/0730/1753866741271565.pdf", 1, 35, 66013),
    Table(2025, "物理", "4746781", "0/585/585886/4746786.pdf",
          "https://img.gaokaozhitongche.com/uploads/file/2025/0730/1753866684743476.pdf", 1, 67, 218024),
    Table(2026, "历史", "4926622", "0/620/620024/4926622.pdf",
          "https://attres.nfnews.com/20260719/3405f12dcdd9455e9cb2271818c4bf03.pdf", 1, 30),
    Table(2026, "物理", "4926622", "0/620/620025/4926622.pdf",
          "https://attres.nfnews.com/20260719/204717479a9e4593a24c26c591d84241.pdf", 1, 70),
)

TRANSFERS = {
    "浙大城市学院": (
        "浙江大学城市学院", "https://hudong.moe.gov.cn/srcsite/A03/s181/202001/t20200119_416031.html",
        "公办本科",
    ),
    "浙大宁波理工学院": (
        "浙江大学宁波理工学院", "https://www.moe.gov.cn/srcsite/A03/s181/202001/t20200119_416028.html",
        "公办本科",
    ),
    "珠海科技学院": (
        "吉林大学珠海学院", "https://hudong.moe.gov.cn/srcsite/A03/s181/202102/t20210208_512974.html",
        "民办本科",
    ),
    "广州南方学院": (
        "中山大学南方学院", "https://www.moe.gov.cn/srcsite/A03/s181/202101/t20210111_509411.html",
        "民办本科",
    ),
    "广州新华学院": (
        "中山大学新华学院", "https://www.xhsysu.edu.cn/xxgk/xxjj.htm",
        "民办本科",
    ),
    "广州城市理工学院": (
        "华南理工大学广州学院", "https://www.gcut.edu.cn/xxfmt/list.htm",
        "民办本科",
    ),
}

INDEPENDENT_COLLEGES = {
    "广东外语外贸大学南国商学院": "https://www.gwng.edu.cn/zsb/2026/0626/c562a109908/page.htm",
    "浙江工业大学之江学院": "https://www.zzjc.edu.cn/xygk/xyjj1.htm",
    "浙江师范大学行知学院": "https://www.zjxz.edu.cn/2026/0513/c1354a27674/page.htm",
    "电子科技大学中山学院": "https://xxgk.zsc.edu.cn/gxzsxxgk/resource/453c6bc54494075eb9d6930cf4cc1d47.pdf#page=2",
}

SCHOOL_CODE = re.compile(r"[1-9][0-9]{4}")
PROGRAM_QUALIFIER = re.compile(r"\(([^()]*)\)$")
ORIGINAL_NAME = re.compile(r"\(原([^()]*)\)")
PROGRAM_TERMS = (
    "合作", "培养", "互认", "办学", "双学位", "双学士", "交流计划", "专项", "预科",
    "民族班", "国际班", "艺术类", "医学护理类", "农学", "预防医学", "公共卫生类",
)


def school_name(admission_name):
    """Remove program qualifiers while retaining campus identities."""
    name = normalize("NFKC", admission_name)
    while qualifier := PROGRAM_QUALIFIER.search(name):
        detail = qualifier[1]
        if not detail.startswith("原") and not any(term in detail for term in PROGRAM_TERMS):
            break
        name = name[:qualifier.start()]
    return name


def parse_page(page, table):
    # Diagonal watermarks in the scanned layout have taller boxes than table text.
    words = [word for word in page.get_text("words") if word[3] - word[1] < 16]
    row_starts = [
        word for word in words if word[0] < 90 and SCHOOL_CODE.fullmatch(word[4])
    ]
    for start in row_starts:
        row = sorted(
            (word for word in words if abs(word[1] - start[1]) < 3),
            key=lambda word: word[0],
        )
        digits = [word[4] for word in row if word[0] > 270]
        name = "".join(word[4] for word in row[1:] if word[0] <= 270)
        context = f"{table.filename}, page {page.number + 1}: {start[4]} {name} {digits}"
        if row[0] != start or not name or len(digits) != 5:
            raise ValueError(f"Unexpected row layout: {context}")
        group, raw_plan, raw_placed, raw_score, raw_rank = digits
        if not re.fullmatch(r"[0-9]{3}", group):
            raise ValueError(f"Invalid professional group: {context}")
        plan, placed = int(raw_plan), int(raw_placed)
        score = None if raw_score == "-" else int(raw_score)
        rank = None if raw_rank == "-" else int(raw_rank)
        if placed and (score is None or not 0 < score <= 750 or rank is None or rank < 1):
            raise ValueError(f"Invalid score or rank: {context}")
        if placed == 0 and (score is not None or rank is not None):
            raise ValueError(f"Unexpected score for an empty group: {context}")
        record = {
            "year": table.year,
            "subject": f"{table.subject}类",
            "batch": BATCH,
            "school_code": start[4],
            "group": group,
            "score": score,
            "rank": rank,
            "source": table.source_id,
            "admission_name": name,
            "plan": plan,
            "placed": placed,
            "page": page.number + 1,
        }
        if table.year == 2024 and start[4] == "11847" and name.count("(") == name.count(")") + 1:
            # The PDF clips the closing parenthesis on five rows for Foshan University.
            record["source_admission_name"] = name
            record["admission_name"] = f"{name})"
        yield record


def extract_table(directory, table):
    path = directory / table.filename
    with pymupdf.open(path) as document:
        expected_title = f"广东省{table.year}年本科普通类({table.subject})投档情况"
        start = document[table.first_page - 1]
        if expected_title not in normalize("NFKC", start.get_text()):
            raise ValueError(f"{path.name}: wrong table on page {table.first_page}")
        records = []
        for page_index in range(table.first_page - 1, table.last_page):
            page_rows = list(parse_page(document[page_index], table))
            if not page_rows:
                raise ValueError(f"{path.name}: no records extracted on page {page_index + 1}")
            records.extend(page_rows)

    placement_total = sum(row["placed"] for row in records)
    if table.placed_total is not None and placement_total != table.placed_total:
        raise ValueError(f"{path.name}: expected {table.placed_total} placed, got {placement_total}")
    keys = [(row["school_code"], row["group"]) for row in records]
    duplicates = [key for key, count in Counter(keys).items() if count > 1]
    if duplicates:
        raise ValueError(f"{path.name}: repeated school/group pairs {duplicates}")

    source = {
        "label": f"广东省教育考试院 · {table.year}年本科普通类（{table.subject}）投档情况",
        "url": f"{EEA}/attachment/{table.attachment}",
        "announcement": f"{EEA}/ptgk/content/post_{table.post}.html",
        "archive_url": table.mirror,
        "archive_file": table.filename,
        "archive_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "pages": [table.first_page, table.last_page],
        "row_count": len(records),
        "placed_total": placement_total,
    }
    return source, records


def group_schools(records):
    by_code = defaultdict(list)
    for row in records:
        by_code[row["school_code"]].append(row)

    schools = {}
    for rows in by_code.values():
        dates = defaultdict(set)
        for row in rows:
            dates[row["year"]].add(school_name(row["admission_name"]))
        if any(len(names) > 1 for names in dates.values()):
            # Some sources keep a campus and the parent university under one code.
            for row in rows:
                name = school_name(row["admission_name"])
                schools.setdefault(name, {"records": []})["records"].append(row)
            continue
        name = next(iter(dates[max(dates)]))
        school = schools.setdefault(name, {"records": []})
        alias_names = set().union(*dates.values()) - {name}
        for row in rows:
            alias_names.update(ORIGINAL_NAME.findall(normalize("NFKC", row["admission_name"])))
        alias_names.discard(name)
        if alias_names:
            school["aliases"] = sorted(set(school.get("aliases", ())) | alias_names)
        school["records"].extend(rows)

    for name, (old_name, url, school_type) in TRANSFERS.items():
        school = schools.setdefault(name, {"records": []})
        school["aliases"] = sorted(set(school.get("aliases", ())) | {old_name})
        school["alias_sources"] = {old_name: url}
        school["school_type"] = school_type
        school["school_type_source"] = url
    for name, url in INDEPENDENT_COLLEGES.items():
        if name in schools:
            schools[name]["school_type"] = "独立学院"
            schools[name]["school_type_source"] = url

    for school in schools.values():
        school["records"].sort(key=lambda r: (-r["year"], r["subject"], r["school_code"], r["group"]))
    return dict(sorted(schools.items()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_dir", type=Path)
    parser.add_argument(
        "--output", type=Path,
        default=Path(__file__).resolve().parents[1] / "dataset" / "guangdong_admissions.json",
    )
    parser.add_argument("--csv", type=Path, help="Optionally export flattened UTF-8 CSV")
    args = parser.parse_args()
    sources = {}
    records = []
    for table in TABLES:
        source, rows = extract_table(args.source_dir, table)
        sources[table.source_id] = source
        records.extend(rows)
        print(f"{table.source_id}: {len(rows)} rows, {source['placed_total']} placements")

    schools = group_schools(records)
    metadata = {
        "province": "广东省",
        "score_kind": "院校专业组最低投档分",
        "sources": sources,
    }
    with args.output.open("w", encoding="utf-8", newline="\n") as output:
        # Keep one school per line so changes in the generated data are reviewable.
        output.write(json.dumps(metadata, ensure_ascii=False, indent=2).removesuffix("\n}"))
        output.write(',\n  "schools": {\n')
        output.write(",\n".join(
            f"    {json.dumps(name, ensure_ascii=False)}: "
            f"{json.dumps(school, ensure_ascii=False, separators=(',', ':'))}"
            for name, school in schools.items()
        ))
        output.write("\n  }\n}\n")
    if args.csv:
        headers = [
            "学校", "常用旧名", "年份", "首选科目", "批次", "原表院校代码", "原表院校名称",
            "专业组代码", "投档最低分", "投档最低排位", "计划数", "投档人数", "来源公告",
            "原始附件", "存档附件", "存档页码",
        ]
        with args.csv.open("w", encoding="utf-8-sig", newline="") as output:
            writer = csv.writer(output)
            writer.writerow(headers)
            for name, school in schools.items():
                for row in school["records"]:
                    source = sources[row["source"]]
                    writer.writerow([
                        name, "、".join(school.get("aliases", [])), row["year"], row["subject"],
                        row["batch"], row["school_code"],
                        row.get("source_admission_name", row["admission_name"]), row["group"],
                        row["score"], row["rank"], row["plan"], row["placed"],
                        source["announcement"], source["url"], source["archive_url"], row["page"],
                    ])
    print(f"{len(schools)} searchable schools, {len(records)} professional groups")


if __name__ == "__main__":
    main()
