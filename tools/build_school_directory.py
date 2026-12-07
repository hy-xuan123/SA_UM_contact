"""Build the searchable undergraduate catalogue from the archived Ministry of Education workbooks."""

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

import xlrd

PUBLISHED_YEAR = 2026
PUBLISHED_ROW_COUNT = 2952
PUBLISHED_UNDERGRADUATE_COUNT = 1412
SOURCE = {
    "label": "教育部《全国普通高等学校名单》",
    "url": "https://www.moe.gov.cn/jyb_xxgk/s5743/s5744/A03/202606/t20260618_1441074.html",
    "as_of": "2026-06-17",
    "archive": "https://github.com/dataxiv/data-universities/tree/main/%E6%99%AE%E9%80%9A%E9%AB%98%E7%AD%89%E5%AD%A6%E6%A0%A1",
    "previous_lists": "https://www.moe.gov.cn/jyb_xxgk/s5743/s5744/A03/",
}
# These names are used in the site's older map or were approved after the June snapshot.
VERIFIED_ALIASES = {
    "中国人民解放军海军军医大学": ("第二军医大学",),
    "中国人民解放军空军军医大学": ("第四军医大学",),
    "上海体育大学": ("上海体育学院",),
}
POST_SNAPSHOT_CHANGES = {
    "北京理工大学珠海学院": (
        "广东江门南粤学院",
        "https://www.moe.gov.cn/srcsite/A03/s181/202607/t20260706_1442820.html",
        "江门市",
    ),
}
INDEPENDENT_COLLEGE_RULE = "https://www.moe.gov.cn/jyb_xxgk/xxgk/zhengce/guizhang/202112/t20211206_585052.html"
INDEPENDENT_COLLEGE_EXCEPTIONS = {
    "北京师范大学珠海分校": "https://news.bnu.edu.cn/zx/zhxw/110003.htm",
}
INDEPENDENT_COLLEGE_NOTES = {
    "电子科技大学中山学院": (
        "2026年校方公开分省计划表列出13个省级地区、3,726个名额。录取公告另报实际录取3,763人，其中广东3,504人。",
        "https://zsb.zsc.edu.cn/zsdtlm/zskx/1jr4lvmeg67hj.shtml",
        "https://www.zsc.edu.cn/newscenter/xxyw/1jvd9nsbkp10j.shtml",
    ),
    "北京师范大学珠海分校": (
        "学校公告明确于2021年停止招生、2024年终止办学。新设的北京师范大学珠海校区有独立的招生代码。",
        "https://news.bnu.edu.cn/zx/zhxw/109390.htm",
    ),
    "西安电子科技大学长安学院": (
        "仍列在教育部名录。近期报道援引陕西省教育厅消息称已停止办学，未查到恢复招生的公告、广东投档线或可核验的现行教学校区。",
        "https://ehsb.hspress.net/shtml/hsb/20260709/736130.shtml",
    ),
    "山西财经大学华商学院": (
        "教育部已批准变更社会方举办者。公开报道援引省教育厅答复称2020年起暂停招生，未查到恢复招生公告及广东投档线。",
        "https://www.moe.gov.cn/srcsite/A03/s181/202611/t20261120_1459004.html",
        "https://acabridge.cn/zxhz/202610/t20261014_2782455.shtml",
    ),
}


def read_schools(path):
    sheet = xlrd.open_workbook(path).sheet_by_index(0)
    schools = {}
    province = ""
    for row_number in range(sheet.nrows):
        number, name, code, authority, city, level, note = sheet.row_values(row_number)[:7]
        if not isinstance(number, float):
            header = re.fullmatch(r"(.+?)[（(]\d+所[）)]", str(number).strip())
            if header:
                province = header[1]
            continue
        school_id = str(int(code)) if isinstance(code, float) else str(code).strip()
        school_name = re.sub(r"\s+", "", str(name))
        if school_id in schools or not re.fullmatch(r"\d{10}", school_id) or not school_name or not province:
            raise ValueError(f"{path.name}:{row_number + 1} 校名、标识码或省份无效")
        schools[school_id] = {
            "name": school_name, "province": province, "city": str(city).strip(),
            "level": str(level).strip(), "authority": str(authority).strip(), "remark": str(note).strip(),
        }
    return schools


def build_directory(archive):
    workbooks = sorted(archive.glob("*全国普通高等学校名单*.xls"))
    if not workbooks:
        raise ValueError(f"{archive} 未找到教育部名单")
    previous_names = defaultdict(dict)
    public_names = set()
    latest = None
    for path in workbooks:
        year = int(path.name[:4])
        entries = read_schools(path)
        public_names.update(row["name"] for row in entries.values()
                            if row["level"] == "本科" and not row["remark"])
        if year == PUBLISHED_YEAR:
            if latest is not None:
                raise ValueError("找到多份 2026 名单")
            latest = entries
        elif year < PUBLISHED_YEAR:
            for school_id, record in entries.items():
                previous_names[school_id][record["name"]] = year

    if latest is None or len(latest) != PUBLISHED_ROW_COUNT:
        raise ValueError("2026 普通高等学校名单记录数与教育部公示不符")
    directory = {}
    for school_id, record in latest.items():
        if record["level"] != "本科":
            continue
        name = record["name"]
        historical = {old_name: year for old_name, year in previous_names[school_id].items() if old_name != name}
        change = POST_SNAPSHOT_CHANGES.get(name)
        if change:
            historical[name] = PUBLISHED_YEAR
            name, change_source, record["city"] = change
            record["name_change_source"] = change_source
        school = {
            **{key: value for key, value in record.items() if key != "name"},
            "school_id": school_id,
            "school_type": {"民办": "民办本科", "中外合作办学": "中外合作办学", "内地与港澳台地区合作办学": "内地与港澳台地区合作办学"}.get(
                record["remark"], record["remark"] or "公办本科"),
        }
        if (name in INDEPENDENT_COLLEGE_EXCEPTIONS or
                (school["school_type"] == "民办本科" and name.endswith("学院") and
                 any(name != parent and name.startswith(parent) for parent in public_names))):
            school["school_type"] = "独立学院"
            school["school_type_source"] = INDEPENDENT_COLLEGE_EXCEPTIONS.get(name, INDEPENDENT_COLLEGE_RULE)
        if name in INDEPENDENT_COLLEGE_NOTES:
            note, *refs = INDEPENDENT_COLLEGE_NOTES[name]
            school["admission_note"] = note
            school["admission_note_sources"] = refs
        if historical or name in VERIFIED_ALIASES:
            school["aliases"] = list(dict.fromkeys((*historical, *VERIFIED_ALIASES.get(name, ()))))
            school["alias_list_years"] = historical
        if name in directory:
            raise ValueError(f"重复校名 {name}")
        directory[name] = school

    if len(directory) != PUBLISHED_UNDERGRADUATE_COUNT:
        raise ValueError("2026 本科学校记录数与教育部公示不符")

    public_school_names = sorted(
        (name for name, data in directory.items() if data["school_type"] == "公办本科"),
        key=len, reverse=True,
    )
    for name, school in directory.items():
        # Approved independent-college names are prefixed by their founding public school.
        # Current and former name relationships aid discovery and do not change scores or campus affiliation.
        names = [*school.get("aliases", ())]
        if school["school_type"] in {"民办本科", "独立学院"}:
            names.append(name)
        for candidate in names:
            if not candidate.endswith("学院") and candidate not in INDEPENDENT_COLLEGE_EXCEPTIONS:
                continue
            parent = next((parent for parent in public_school_names if candidate.startswith(parent) and len(candidate) > len(parent)), None)
            if parent and parent != name:
                relations = directory[parent].setdefault("related_independent_schools", [])
                if name not in relations:
                    relations.append(name)

    return {"source": SOURCE, "schools": dict(sorted(directory.items()))}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Directory containing the official XLS lists")
    parser.add_argument("--output", type=Path, default=Path("dataset/school_directory.json"))
    args = parser.parse_args()
    directory = build_directory(args.archive)
    args.output.write_text(json.dumps(directory, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
