"""Archive the 2023–2025 provincial planning extracts at a fixed source revision."""

import argparse
import csv
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

from import_gd_plan_bulk import COMPASS_ROOT


PROVINCES = dict(zip(
    "anhui beijing chongqing fujian gansu guangdong guangxi guizhou hainan hebei heilongjiang "
    "henan hubei hunan jiangsu jiangxi jilin liaoning neimenggu ningxia qinghai shaanxi shandong "
    "shanghai shanxi sichuan tianjin xinjiang xizang yunnan zhejiang".split(),
    "安徽 北京 重庆 福建 甘肃 广东 广西 贵州 海南 河北 黑龙江 河南 湖北 湖南 江苏 江西 吉林 辽宁 "
    "内蒙古 宁夏 青海 陕西 山东 上海 山西 四川 天津 新疆 西藏 云南 浙江".split(),
    strict=True,
))
SOURCE_YEARS = (2023, 2024, 2025)
CSV_NAME = "enrollment-plan.csv"


def inspect(path, year, region):
    year_values, province_values = set(), set()
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not {"year", "province", "university_name", "major_name", "plan_count"} <= set(reader.fieldnames or []):
            raise ValueError(f"unexpected header in {path}")
        count = 0
        for row in reader:
            year_values.add(row["year"])
            name = row["province"].strip()
            province_values.add({"内蒙": "内蒙古", "内蒙古自治区": "内蒙古", "西藏自治区": "西藏"}.get(name, name))
            count += 1
    if year_values != {str(year)} or province_values != {region}:
        raise ValueError(f"unexpected geography or year: {year_values}, {province_values}")
    return count


def archive(root, task):
    year, province = task
    region = PROVINCES[province]
    relative = Path(str(year)) / province / CSV_NAME
    url = f"{COMPASS_ROOT}/{relative.as_posix()}"
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    result = {"year": year, "province": region, "path": relative.as_posix(), "source": url}
    temporary = target.with_suffix(".tmp")
    for attempt in range(3):
        try:
            if target.exists():
                rows = inspect(target, year, region)
            else:
                request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urlopen(request, timeout=25) as response, temporary.open("wb") as output:
                    while chunk := response.read(65536):
                        output.write(chunk)
                rows = inspect(temporary, year, region)
                temporary.replace(target)
            result.pop("error", None)
            return dict(result, rows=rows, sha256=hashlib.sha256(target.read_bytes()).hexdigest())
        except (OSError, URLError, ValueError) as error:
            result["error"] = str(error)
            temporary.unlink(missing_ok=True)
            if attempt < 2:
                time.sleep(2 ** attempt)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    tasks = [(year, province) for year in SOURCE_YEARS for province in PROVINCES]
    results = []
    with ThreadPoolExecutor(max_workers=8) as executor:
        for index, row in enumerate(executor.map(lambda task: archive(args.archive, task), tasks), 1):
            results.append(row)
            if index % len(PROVINCES) == 0 or row.get("error"):
                print(index, row, flush=True)
    (args.archive / "manifest.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{sum('rows' in row for row in results)}/{len(tasks)} files, {sum(row.get('rows', 0) for row in results)} rows")


if __name__ == "__main__":
    main()
