# SA_UM_contact

**SA_UM_contact**（SA = 澳门大学信息学院）全国高校一览 · 硕士招生目标院校库

GitHub Pages 在线地址：**https://hy-xuan123.github.io/SA_UM_contact/**

本仓库为澳门大学信息学院与工学院硕士招生组提供目标高校的集中调研视图：以交互式地图呈现全国高校分布，并整合各校就业中心、研究生院、国际处的官方渠道（官网、公众号、邮箱、电话），辅助招生对接与线下/线上活动策划。

> 語言切換：本文件同時提供 [简体中文](#简体中文版) 與 [繁體中文](#繁體中文版) 兩種版本。

---

# 简体中文版

## 页面功能

- `index.html` — 高校地图总览（Leaflet 在线地图）
  - 按省份 / 院校档次（985 → 211 → 双一流 → 双非）筛选
  - 点击高校图标高亮显示该院校
  - 展示部门渠道：就业中心 / 研究生院 / 国际处的官网、公众号、邮箱、电话

## 广东高考与校区查询

在搜索框输入全称、曾用名或学院名。校名精确匹配时自动打开详情，其余匹配可在结果列表选择。独立招生院校（含已转设的原独立学院）各自展示分数和资料。例如“浙江大学城市学院”会打开“浙大城市学院”。

| 数据文件 | 来源和口径 |
| --- | --- |
| `dataset/guangdong_admissions.json` | 广东省教育考试院 2024–2026 年普通本科历史类和物理类正式投档表。保留当年院校名、院校代码、专业组、投档最低分、最低排位和来源。投档分与校方最终录取分口径不同；未投档的分数与排位字段为空。提前批、征集志愿、艺体类和专科批次未纳入。 |
| `dataset/verified_admission_results.json` | 已核实的部分学校在广东最终录取最低分。每条标注年份、科类、录取口径和校方来源。 |
| `dataset/school_directory.json` | 教育部 2026 年全国名单中的 1,412 所本科学校。按学校标识码核对早年名单建立曾用名索引。广东投档表另行保留当年单列的校区和招生单位。 |
| `dataset/campus_profiles.json` | 高校官网、招生章程、入学通知和本科质量报告中的校区位置、学生规模、学院及本科生就读安排。部分安排依年级或专业而异。 |
| `dataset/enrollment_profiles.json` | 从高校官网核对的全校在读规模和部分校区资料。保留“约”“余”“近”等原始口径，以及来源能确认的统计日期。 |

学校和校区人数采用来源分别公布的口径。校区缺少人数、学院或本科生安排时，详情会提示资料待核验。教育部名单的办学类型和冠名关系可用于查询，独立招生院校的投档结果各自保留。

在当前仓库目录运行 `python -m http.server 8000 --bind 127.0.0.1` 即可预览本地数据。原始 PDF、XLS 与方便在 Excel 中查看的 UTF-8 CSV 另有本地归档。可使用以下命令用归档重建两个索引。

```powershell
python tools/import_gd_admissions.py "D:/CodeBuddy/SA_UM_contact_sources/广东投档"
python tools/build_school_directory.py "D:/CodeBuddy/SA_UM_contact_sources/教育部"
```

## 校址与广东招生计划

- `dataset/campus_locations.json` 保存校方地址、主校区证据及复核来源。校方未明确指定主校区时，单列登记、校本部或主要分校地址。校区地址和统计日期以相应来源为准。
- `dataset/guangdong_plan.json` 保存 2023–2026 年学校公布的广东年度计划，按招生专业或大类、学院及已知校区进行加总。招生大类保留一个名额口径。专业缺失不填零，校方明确无招生的年份可填零。若只有学校公布的年度总数，只用于学校层级汇总。
- `dataset/guangdong_plan_reference.json` 保存原地图学校的二次资料年度参考合计及公开办学地点小计。已比对标记指计划汇总数与同期广东正式投档表的计划数相符。数据覆盖欠缺时保留当年明细小计。
- 四年计划按广东生源累加。校方公布的实际在读人数另显示统计对象和统计日期。新生报到校区按每届安排归集。

本地归档目录 `D:/CodeBuddy/SA_UM_contact_sources` 下有 `校区地址`、`校区人数` 和 `广东招生计划`。招生计划包含校方原表、二次来源快照、专业及学院和校区 CSV 汇总。校方核验文件和二次资料汇总是独立数据视图，导入时按来源选择同一学校及年份。

## 数据说明

`dataset/` 目录为数据资产，已纳入版本库，随 GitHub Pages 自动部署。其结构如下：

| 路径 | 说明 |
| --- | --- |
| `index.json` | 地图高校汇总数据（188 所，含经纬度、院校档次和部门渠道） |
| `index_depts.json` | 各部门渠道抓取中间数据 |
| `contact_audit.json` | 联系方式归属核验数据 |
| `全国重点院校/` | 各高校数据 JSON（按省份组织） |
| `全国重点院校/全国重点院校_汇总.csv` | 广东 + 东北三省（吉辽黑）157 所高校汇总表 |
| `全国重点院校/全国高校汇总.csv` | 全国 285 所高校汇总表 |
| `全国重点院校/全国高校汇总表.xlsx` | Excel 汇总表（含公众号二维码图片，按层次配色） |
| `qrcodes/` | 公众号二维码图片 |

## 本地预览

```bash
python -m http.server 8000
# 浏览器打开 http://localhost:8000/index.html
```

## 数据更新

重新抓取 / 更新高校数据后，通过以下脚本重建汇总表：

```bash
python build_index.py    # 汇总各校 JSON -> index.json
python gen_summary.py    # 生成各省及全国汇总 CSV
python gen_excel.py      # 生成带二维码与层次配色的 Excel
python record_changes.py # 记录数据变更日志（可选）
```

## GitHub Pages 部署

- 在线地址：**https://hy-xuan123.github.io/SA_UM_contact/**
- 发布源：`gh-pages` 分支（当前）/ 或 `main` 分支
- 数据文件统一为 UTF-8 编码，浏览器可直接解析

更新线上数据：

```bash
git add -A
git commit -m "更新数据"
git push origin <branch>
```

## 声明

- 数据来源于各高校官方网站 / 微信公众号等公开渠道，仅供招生对接参考。
- 部分院校官网因网络策略（WAF、超时等）未能抓取，对应字段标注为「未获取」。
- 澳门大学保留对数据口径的最终解释权。

---

# 繁體中文版

## 頁面功能

- `index.html` — 高校地圖總覽（Leaflet 線上地圖）
  - 按省份／院校檔次（985 → 211 → 雙一流 → 雙非）篩選
  - 點擊高校圖示高亮顯示該院校
  - 展示部門渠道：就業中心／研究生院／國際處的官網、公眾號、電郵、電話

## 資料說明

`dataset/` 目錄為資料資產，已納入版本庫，隨 GitHub Pages 自動部署。其結構如下：

| 路徑 | 說明 |
| --- | --- |
| `index.json` | 全部高校彙總資料（285 所，含經緯度、院校檔次、軟科排名、部門渠道） |
| `index_depts.json` | 各部門渠道抓取中間資料 |
| `contact_audit.json` | 聯絡方式歸屬核驗資料 |
| `全國重點院校/` | 各高校資料 JSON（按省份組織） |
| `全國重點院校/全國重點院校_彙總.csv` | 廣東 + 東北三省（吉遼黑）157 所高校彙總表 |
| `全國重點院校/全國高校彙總.csv` | 全國 285 所高校彙總表 |
| `全國重點院校/全國高校彙總表.xlsx` | Excel 彙總表（含公眾號二維碼圖片，按層次配色） |
| `qrcodes/` | 公眾號二維碼圖片 |

## 本地預覽

```bash
python -m http.server 8000
# 瀏覽器開啟 http://localhost:8000/index.html
```

## 資料更新

重新抓取／更新高校資料後，透過以下腳本重建彙總表：

```bash
python build_index.py    # 彙總各校 JSON -> index.json
python gen_summary.py    # 產生各省及全國彙總 CSV
python gen_excel.py      # 產生含二維碼與層次配色的 Excel
python record_changes.py # 記錄資料變更日誌（可選）
```

## GitHub Pages 部署

- 線上地址：**https://hy-xuan123.github.io/SA_UM_contact/**
- 發布源：`gh-pages` 分支（目前）／或 `main` 分支
- 資料檔案統一為 UTF-8 編碼，瀏覽器可直接解析

更新線上資料：

```bash
git add -A
git commit -m "更新資料"
git push origin <branch>
```

## 聲明

- 資料來源於各高校官方網站／微信公眾號等公開渠道，僅供招生對接參考。
- 部分院校官網因網路策略（WAF、逾時等）未能抓取，對應欄位標註為「未取得」。
- 澳門大學保留對資料口徑之最終解釋權。
