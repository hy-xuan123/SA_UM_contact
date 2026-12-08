const schoolLookup = (() => {
  const datasets = {
    admissions: 'dataset/guangdong_admissions.json',
    verifiedAdmissions: 'dataset/verified_admission_results.json',
    campus: 'dataset/campus_profiles.json',
    enrollment: 'dataset/enrollment_profiles.json',
    directory: 'dataset/school_directory.json',
    locations: 'dataset/campus_locations.json',
    collegeCampus: 'dataset/college_campus_directory.json',
    nationalPlan: 'dataset/national_plan.json?v=20261208-totals',
  };
  const data = {};
  const failed = new Set();
  const schoolByName = new Map();
  const number = new Intl.NumberFormat('zh-CN');

  function normalize(value) {
    return i18n.searchKey(value);
  }

  function load(readJson, refresh) {
    for (const [key, path] of Object.entries(datasets)) {
      readJson(path).then(json => {
        data[key] = json;
      }).catch(() => {
        failed.add(key);
      }).then(refresh);
    }
  }

  function build(contactSchools) {
    schoolByName.clear();
    const official = Object.entries(data.directory?.schools || {});
    const officialNames = new Map(official.map(([name]) => [normalize(name), name]));
    const aliasOwners = new Map();
    for (const [name, record] of official) {
      for (const alias of record.aliases || []) {
        const id = normalize(alias);
        if (aliasOwners.has(id) && aliasOwners.get(id) !== name) aliasOwners.set(id, null);
        else aliasOwners.set(id, name);
      }
    }
    const officialName = name => officialNames.get(normalize(name)) || aliasOwners.get(normalize(name)) || name;
    for (const school of contactSchools) {
      if (!school.name) continue;
      const name = officialName(school.name);
      const id = normalize(name);
      if (schoolByName.has(id) && normalize(school.name) !== id) continue;
      schoolByName.set(id, { ...school, name, contactName: school.name, contactSchool: true });
    }
    for (const key of ['directory', 'admissions', 'verifiedAdmissions', 'campus', 'enrollment', 'locations', 'collegeCampus', 'nationalPlan']) {
      for (const [listedName, record] of Object.entries(data[key]?.schools || {})) {
        const name = officialName(listedName);
        const id = normalize(name);
        const school = schoolByName.get(id) || { name, contactSchool: false };
        if (key === 'verifiedAdmissions') {
          school.verifiedAdmissions = [...(school.verifiedAdmissions || []), ...record];
        } else if (key === 'admissions' && school[key]) {
          const merged = [...school[key].records, ...record.records];
          const groups = new Map(merged.map(row => [
            [row.year, row.subject, row.batch, row.school_code, row.group].join('|'), row
          ]));
          school[key] = {
            ...record,
            aliases: [...(school[key].aliases || []), ...(record.aliases || [])],
            records: [...groups.values()]
          };
        } else if (!school[key] || normalize(listedName) === id) {
          school[key] = record;
        }
        school.school_type ||= record.school_type;
        if (key === 'directory') {
          school.school_type = record.school_type || school.school_type;
          school.city ||= record.city;
          school.province ||= record.province;
          school.level ||= record.level;
          school.department ||= record.authority;
        }
        schoolByName.set(id, school);
      }
    }
    for (const school of schoolByName.values()) {
      const canonical = normalize(school.name);
      const aliases = new Map();
      for (const key of ['directory', 'admissions', 'campus', 'enrollment']) {
        for (const alias of school[key]?.aliases || []) {
          const normalized = normalize(alias);
          if (normalized && normalized !== canonical && !aliases.has(normalized)) {
            aliases.set(normalized, alias);
          }
        }
      }
      school.aliases = [...aliases.values()];
    }
    return [...schoolByName.values()].filter(school => school.contactSchool);
  }

  function exact(query, schools) {
    const key = normalize(query);
    if (!key) return undefined;
    const canonical = schools.find(school => normalize(school.name) === key);
    if (canonical) return canonical;
    const aliases = schools.filter(school => searchAliases(school).some(alias => normalize(alias) === key));
    if (aliases.length) return aliases.length === 1 ? aliases[0] : undefined;
    const profiles = schools.filter(school => profileNames(school).some(name => normalize(school.name + name) === key));
    return profiles.length === 1 ? profiles[0] : undefined;
  }

  function search(query) {
    const key = normalize(query);
    if (!key) return [];
    if (['独立学院', 'independentcollege', 'independentcolleges'].includes(key)) {
      return [...schoolByName.values()].filter(school => school.directory?.school_type === '独立学院')
        .sort((a, b) => a.name.localeCompare(b.name, 'zh-CN'));
    }
    const result = [];
    for (const school of schoolByName.values()) {
      const name = normalize(school.name);
      const aliases = searchAliases(school).map(normalize);
      if (name === key) result.push([0, school]);
      else if (aliases.includes(key)) result.push([1, school]);
      else if (name.startsWith(key) || aliases.some(alias => alias.startsWith(key))) result.push([2, school]);
      else if (name.includes(key) || aliases.some(alias => alias.includes(key))) result.push([3, school]);
      else if (matchesSecondary(school, key)) result.push([4, school]);
    }
    return result.sort((a, b) => a[0] - b[0] || a[1].name.localeCompare(b[1].name, 'zh-CN'))
      .map(([, school]) => school);
  }

  function searchAliases(school) {
    const english = i18n.english(school.name);
    return english ? [...school.aliases, english] : school.aliases;
  }

  function matchesSecondary(school, key) {
    const fields = [school.city, school.province, school.school_type];
    fields.push(...fields.map(i18n.english));
    for (const name of profileNames(school)) fields.push(name, school.name + name);
    for (const dept of Object.values(school.depts || {})) {
      if (dept) fields.push(dept.url, dept.wechat, dept.contact_note, dept.email, dept.phone);
    }
    return fields.flat().some(value => normalize(value).includes(key));
  }

  function profileNames(school) {
    return [
      ...['campus', 'enrollment', 'locations', 'collegeCampus'].flatMap(key =>
        (school[key]?.campuses || []).map(campus => campus.name)),
      ...(school.campus?.college_placements || []).map(entry => entry.college),
      ...(school.collegeCampus?.colleges || []).flatMap(entry =>
        [entry.name, ...entry.placements.map(place => place.campus)]),
      ...(school.nationalPlan?.campuses || []).map(campus => campus.name),
      ...Object.keys(school.nationalPlan?.colleges || {}),
    ];
  }

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = i18n.text(text);
    if (className) node.className = className;
    return node;
  }

  function block(title) {
    const section = element('section', null, 'lookup-block');
    section.append(element('h4', title));
    return section;
  }

  function resolvedSource(ref, key, label) {
    if (!ref) return null;
    const source = typeof ref === 'string' ? data[key]?.sources?.[ref] || { url: ref } : ref;
    try {
      const url = new URL(source.url);
      if (url.protocol === 'https:' || url.protocol === 'http:') {
        return { url: url.href, label: source.label || label };
      }
    } catch {
      return null;
    }
    return null;
  }

  function sourceLinks(refs, key, label = i18n.t('来源')) {
    const links = element('div', null, 'source-links');
    const seen = new Set();
    for (const ref of refs) {
      const source = resolvedSource(ref, key, label);
      if (!source || seen.has(source.url)) continue;
      seen.add(source.url);
      const link = element('a', source.label);
      link.href = source.url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      links.append(link);
    }
    return links;
  }

  function scoreTable(records, heading, canonicalName) {
    const table = element('table', null, 'score-table');
    table.createCaption().textContent = heading;
    const header = table.createTHead().insertRow();
    for (const label of [i18n.t('院校代码'), i18n.t('专业组'), i18n.t('最低分'), i18n.t('最低排位')]) {
      const th = element('th', label);
      th.scope = 'col';
      header.append(th);
    }
    const rows = table.createTBody();
    for (const record of records) {
      const row = rows.insertRow();
      const school = row.insertCell();
      school.textContent = record.school_code || '—';
      if (record.admission_name && normalize(record.admission_name) !== normalize(canonicalName)) {
        school.append(element('p', record.admission_name));
      }
      row.insertCell().textContent = record.group || '—';
      row.insertCell().textContent = Number.isFinite(record.score) ? record.score : '—';
      row.insertCell().textContent = Number.isFinite(record.rank) ? number.format(record.rank) : '—';
    }
    return table;
  }

  function renderAdmissions(school) {
    const section = block(i18n.t('广东高考投档分数线'));
    const records = school.admissions?.records || [];
    const verified = school.verifiedAdmissions || [];
    const missingProjection = failed.has('admissions') ? i18n.t('广东投档数据加载失败，请刷新重试。')
      : data.admissions ? i18n.t('现有广东普通本科正式投档数据中未查到相应记录。')
      : i18n.t('正在加载广东投档数据…');
    if (!records.length && !verified.length) {
      section.append(element('p', missingProjection));
      return section;
    }
    if (records.length) section.append(element('p', i18n.t('按科类、批次和专业组展示正式投档最低分与最低排位。')));
    const years = [...new Set([...records, ...verified].map(record => Number(record.year)))].sort((a, b) => b - a);
    const year = element('select');
    const label = element('label', i18n.t('高考年份'), 'year-control');
    label.append(year);
    for (const value of years) {
      const option = element('option', i18n.t("{0} 年", value));
      option.value = value;
      year.append(option);
    }
    const savedYear = document.getElementById('d-admissions').querySelector('select');
    if (savedYear?.dataset.school === school.name && savedYear.dataset.selected && years.includes(Number(savedYear.value))) {
      year.value = savedYear.value;
      year.dataset.selected = 'true';
    }
    year.dataset.school = school.name;
    section.append(label);
    const results = element('div');
    section.append(results);

    function showYear() {
      const selected = records.filter(record => Number(record.year) === Number(year.value));
      const groups = new Map();
      for (const record of selected) {
      const label = [record.subject, record.batch].filter(Boolean).map(i18n.text).join(' · ');
        if (!groups.has(label)) groups.set(label, []);
        groups.get(label).push(record);
      }
      results.replaceChildren();
      if (!selected.length) results.append(element('p', missingProjection));
      for (const [heading, rows] of groups) results.append(scoreTable(rows, heading, school.name));
      if (selected.some(record => record.score == null || record.rank == null)) {
        results.append(element('p', i18n.t('表中的「—」表示该项无投档数值。')));
      }
      const refs = [...new Set(selected.map(record => record.source))];
      const announcements = refs.map(ref => {
        const url = data.admissions.sources?.[ref]?.announcement;
        return url ? { url, label: i18n.t('广东省教育考试院公告') } : null;
      });
      if (refs.length) results.append(sourceLinks([...announcements, ...refs], 'admissions', i18n.t('正式投档表')));
      const selectedVerified = verified.filter(record => Number(record.year) === Number(year.value));
      if (selectedVerified.length) results.append(renderVerifiedAdmissions(selectedVerified));
    }

    year.addEventListener('change', () => {
      year.dataset.selected = 'true';
      showYear();
    });
    showYear();
    return section;
  }

  function renderVerifiedAdmissions(records) {
    const section = element('section', null, 'verified-admissions');
    section.append(element('h5', i18n.t('学校公布的录取最低分')));
    const list = element('ul', null, 'profile-list');
    for (const record of records) {
      const item = element('li');
      item.append(element('strong', i18n.t("{0} {1} 分", record.subject, number.format(record.score))));
      if (record.scope) item.append(element('p', record.scope));
      item.append(sourceLinks([record.source], 'verifiedAdmissions', i18n.t('学校录取公告')));
      list.append(item);
    }
    section.append(list);
    return section;
  }

  function renderEnrollment(items, key) {
    const list = element('ul', null, 'profile-list');
    for (const item of items) {
      const count = number.format(item.count);
      const qualifier = item.qualifier || (item.approximate ? '约' : '');
      const amount = i18n.language !== 'en' && ['余', '多'].includes(qualifier)
        ? count + i18n.text(qualifier) : i18n.text(qualifier) + count;
      const when = item.as_of ? ' (' + i18n.text(item.as_of) + ')' : '';
      const line = element('li', i18n.t("{0} {1} 人{2}", item.scope || '在读学生', amount, when));
      const links = sourceLinks([item.source], key);
      if (links.childElementCount) line.append(links);
      list.append(line);
    }
    return list;
  }

  function campusEntries(school) {
    const entries = new Map();
    const names = new Map();
    for (const campus of school.locations?.campuses || []) {
      const canonical = normalize(campus.name);
      for (const alias of [campus.name, ...(campus.aliases || [])]) {
        names.set(normalize(alias), canonical);
      }
    }
    for (const key of ['campus', 'enrollment', 'locations']) {
      for (const campus of school[key]?.campuses || []) {
        const name = normalize(campus.name);
        if (!name) continue;
        const canonical = names.get(name) || name;
        const primary = entries.get(canonical);
        if (key === 'locations') {
          entries.set(canonical, { key: primary?.key || key, campus: {
            ...primary?.campus,
            ...campus,
            profile_source: primary?.campus.source,
            address_source: campus.source,
            address_checked: Boolean(campus.location),
          }});
        } else if (!primary) {
          entries.set(canonical, { campus: { ...campus }, key });
        } else {
          primary.campus = {
            ...campus,
            ...primary.campus,
            supplemental_source: campus.source,
          };
        }
      }
    }
    const directory = school.collegeCampus;
    if (directory) {
      const colleges = new Map();
      for (const college of directory.colleges) {
        for (const row of college.placements) {
          const id = names.get(normalize(row.campus)) || normalize(row.campus);
          if (!colleges.has(id)) colleges.set(id, new Set());
          colleges.get(id).add(college.name);
        }
      }
      for (const campus of directory.campuses) {
        const name = normalize(campus.name);
        const id = names.get(name) || name;
        if (!entries.has(id)) entries.set(id, { key: 'collegeCampus', campus: { name: campus.name } });
        const current = entries.get(id).campus;
        if (campus.location && !current.address_checked) {
          current.location = campus.location;
          current.address_source = campus.source;
          current.address_checked = Boolean(campus.source);
        }
        current.college_coverage = colleges.get(id)?.size;
      }
    }
    for (const campus of school.nationalPlan?.campuses || []) {
      const name = normalize(campus.name);
      const id = names.get(name) || name;
      if (!entries.has(id)) entries.set(id, { key: 'nationalPlan', campus: { name: campus.name } });
      const current = entries.get(id).campus;
      if (campus.location && !current.address_checked) {
        current.location = campus.location;
        current.address_source = campus.source;
        current.address_checked = Boolean(campus.source);
      }
      current.national_plan_total = (current.national_plan_total || 0) +
        sumYears(campus.assigned) + sumYears(campus.campus_only);
    }
    const main = normalize(school.locations?.main_campus);
    return [...entries.values()].sort((a, b) =>
      Number(normalize(b.campus.name) === main) - Number(normalize(a.campus.name) === main)
    );
  }

  function renderCampus(campus, key, main) {
    const card = element('article', null, 'campus-card');
    card.append(element('h5', i18n.text(campus.name) + (main ? i18n.t('（主校区）') : '')));
    const coordinates = Number.isFinite(campus.latitude) && Number.isFinite(campus.longitude)
      ? `${campus.latitude}, ${campus.longitude}` : '';
    card.append(element('p', campus.location || coordinates || i18n.t('地理位置暂无资料')));
    if (campus.address_checked || campus.status) {
      const metadata = [campus.address_checked ? i18n.t('已核对官网地址') : '', campus.as_of, campus.status].filter(Boolean);
      card.append(element('p', metadata.join(' · ')));
    } else if (campus.location && data.locations) {
      card.append(element('p', i18n.t('已有地址待本轮复核。')));
    }
    if (campus.enrollment?.length) card.append(renderEnrollment(campus.enrollment, key));
    else card.append(element('p', i18n.t('校区实际在读人数暂无可核验数据。')));
    card.append(element('p', planCount(campus.national_plan_total)));
    if (campus.colleges?.length) card.append(element('p', i18n.t("已核实学院　{0}", campus.colleges.join('、'))));
    else if (campus.college_coverage) card.append(element('p', i18n.t("已有 {0} 个院系的校区资料，详见上方逐学院明细。", campus.college_coverage)));
    else card.append(element('p', i18n.t('校区学院名单暂无可核验数据。')));
    if (campus.notes) card.append(element('p', campus.notes));
    card.append(sourceLinks([
      campus.address_source || campus.source, campus.profile_source, campus.colleges_source,
      campus.additional_source, campus.supplemental_source
    ], key));
    return card;
  }

  function sumYears(counts) {
    return Object.values(counts).reduce((sum, count) => sum + count, 0);
  }

  function planCount(total) {
    if (total > 0) return i18n.t('本科招生计划合计 {0} 人', number.format(total));
    if (failed.has('nationalPlan')) return i18n.t('招生计划加载失败，请刷新重试。');
    return data.nationalPlan ? i18n.t('本科招生计划人数暂无可核验数据。')
      : i18n.t('正在加载本科招生计划人数…');
  }

  function renderSchoolPlanTotal(school) {
    const section = block(i18n.t('全校本科招生计划'));
    const annual = Object.values(school.nationalPlan?.annual || {});
    const total = annual.reduce((sum, year) => sum + year.total, 0);
    section.append(element('p', planCount(total)));
    section.append(element('p', i18n.t('以上及校区、学院的招生人数均按 2023–2026 年全国本科计划汇总。资料不全时显示已收录小计。')));
    return section;
  }

  function renderCollegeChoices(school) {
    const section = block(i18n.t('学院校区与招生计划人数'));
    const colleges = new Map();
    const national = school.nationalPlan?.colleges || {};
    const totals = school.nationalPlan?.college_totals;
    const campusNames = new Map();
    for (const campus of school.locations?.campuses || []) {
      for (const name of [campus.name, ...(campus.aliases || [])]) {
        campusNames.set(normalize(name), campus.name);
      }
    }
    function addCollege(name, campuses) {
      const places = colleges.get(name) || new Set();
      for (const campus of campuses) {
        if (campus) places.add(campusNames.get(normalize(campus)) || campus);
      }
      colleges.set(name, places);
    }
    for (const row of school.collegeCampus?.colleges || []) {
      const teaching = row.placements.filter(place => ['本科就读', '新生就读'].includes(place.kind));
      addCollege(row.name, teaching.map(place => place.campus));
    }
    for (const row of school.campus?.college_placements || []) {
      if (row.undergraduate) addCollege(row.college, [row.campus]);
    }
    for (const [name, counts] of Object.entries(national)) addCollege(name, Object.keys(counts));
    if (!colleges.size) {
      section.append(element('p', i18n.t('院系名单待核验。')));
      return section;
    }
    const details = element('details', null, 'college-campus-list');
    details.append(element('summary', i18n.t('查看逐学院校区与人数')));
    const filter = element('input');
    filter.type = 'search';
    filter.placeholder = i18n.t('输入学院或校区名称');
    filter.setAttribute('aria-label', i18n.t('查找学院或校区'));
    const list = element('div');
    details.append(filter, list);
    const renderRows = () => {
      const query = normalize(filter.value);
      list.replaceChildren();
      for (const [name, campuses] of colleges) {
        if (query && ![name, ...campuses].some(value =>
          [value, i18n.english(value)].some(label => normalize(label).includes(query))
        )) continue;
        const card = element('article', null, 'campus-card');
        card.append(element('h5', i18n.text(name)));
        const campusList = [...campuses].map(campus => i18n.text(campus)).join(i18n.language === 'en' ? ', ' : '、');
        card.append(element('p', campusList ? i18n.t('本科教学校区　{0}', campusList)
          : i18n.t('校区归属待核验，缺少对应届别的本科就读地点依据。')));
        // Older cached datasets hold only seats assigned to both a college and a campus.
        const total = totals ? totals[name] : Object.values(national[name] || {})
          .reduce((sum, counts) => sum + sumYears(counts), 0);
        card.append(element('p', planCount(total)));
        list.append(card);
      }
      if (!list.childElementCount) list.append(element('p', i18n.t('没有匹配的学院。')));
    };
    details.addEventListener('toggle', () => {
      if (details.open && !list.childElementCount) renderRows();
    });
    filter.addEventListener('input', renderRows);
    section.append(details);
    const sources = school.collegeCampus?.roster_sources || [];
    if (sources.length) section.append(sourceLinks(sources, 'collegeCampus', i18n.t('院系名录来源')));
    return section;
  }

  function renderProfile(school) {
    const content = document.createDocumentFragment();
    if (school.directory?.admission_note) {
      const status = block(i18n.t('招生状态'));
      status.append(element('p', school.directory.admission_note));
      status.append(sourceLinks(school.directory.admission_note_sources, 'directory', i18n.t('招生状态来源')));
      content.append(status);
    }
    const enrollment = school.campus?.enrollment?.length
      ? { records: school.campus.enrollment, key: 'campus' }
      : { records: school.enrollment?.enrollment || [], key: 'enrollment' };
    const totals = block(i18n.t('学校在读规模'));
    if (enrollment.records.length) totals.append(renderEnrollment(enrollment.records, enrollment.key));
    else totals.append(element('p', !data.enrollment && !failed.has('enrollment')
      ? i18n.t('正在加载学校在读规模…') : i18n.t('暂无可核验的学校在读人数。')));
    content.append(totals, renderSchoolPlanTotal(school), renderCollegeChoices(school));
    const campuses = block(i18n.t('校区信息'));
    const campusRows = campusEntries(school);
    const main = normalize(school.locations?.main_campus);
    const address = school.locations?.institution_address;
    if (main && school.locations?.main_campus_source) {
      campuses.append(sourceLinks([school.locations.main_campus_source], 'locations', i18n.t('主校区认定来源')));
    }
    const listedAddress = campusRows.some(({ campus }) => normalize(campus.location) === normalize(address?.location));
    if (!main && address?.location && !listedAddress) {
      campuses.append(element('p', i18n.t("校方公布地址　{0}", address.location)));
      campuses.append(sourceLinks([address.source], 'locations', i18n.t('学校地址来源')));
    }
    for (const { campus, key } of campusRows) {
      campuses.append(renderCampus(campus, key, normalize(campus.name) === main));
    }
    if (!campusRows.length) campuses.append(element('p', failed.has('campus') ? i18n.t('校区资料加载失败，请刷新重试。')
      : data.campus ? i18n.t('暂无可核验的校区资料。') : i18n.t('正在加载校区资料…')));
    content.append(campuses);

    const related = [...new Set([
      ...(school.directory?.related_independent_schools || []),
      ...(school.nationalPlan?.separate_admission || []),
    ])];
    if (related.length) {
      const section = block(i18n.t('关联院校（独立招生）'));
      const list = element('ul', null, 'profile-list');
      for (const name of related) {
        const item = element('li');
        const button = element('button', name, 'related-school');
        button.type = 'button';
        button.dataset.schoolName = name;
        item.append(button);
        list.append(item);
      }
      section.append(list);
      content.append(section);
    }
    if (school.directory) {
      const links = sourceLinks([data.directory.source], 'directory', i18n.t('教育部院校名录'));
      const renameSource = sourceLinks([school.campus?.alias_source], 'campus', i18n.t('校名来源'));
      const typeSource = sourceLinks([school.directory.school_type_source], 'directory', i18n.t('独立学院认定依据'));
      if (links.childElementCount || renameSource.childElementCount) {
        const sources = block(i18n.t('院校名录与校名来源'));
        sources.append(links, typeSource, renameSource);
        content.append(sources);
      }
    }
    return content;
  }

  function render(school, preserveCollegeSearch) {
    const profile = document.getElementById('d-profile');
    const previousList = preserveCollegeSearch ? profile.querySelector('.college-campus-list') : null;
    const previousSearch = previousList?.querySelector('input[type="search"]');
    const restoreFocus = previousSearch && document.activeElement === previousSearch;
    const aliases = document.getElementById('d-aliases');
    aliases.hidden = !school.aliases.length;
    aliases.textContent = school.aliases.length ? i18n.t("曾用名或其他名称　{0}", school.aliases.join('、')) : '';
    document.getElementById('d-admissions').replaceChildren(renderAdmissions(school));
    profile.replaceChildren(renderProfile(school));
    const list = profile.querySelector('.college-campus-list');
    if (previousList?.open && list) {
      list.open = true;
      const search = list.querySelector('input[type="search"]');
      search.value = previousSearch.value;
      search.dispatchEvent(new Event('input'));
      if (restoreFocus) search.focus({ preventScroll: true });
    }
  }

  return { load, build, search, exact, render };
})();
