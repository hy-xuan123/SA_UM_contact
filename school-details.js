const schoolLookup = (() => {
  const datasets = {
    admissions: 'dataset/guangdong_admissions.json',
    verifiedAdmissions: 'dataset/verified_admission_results.json',
    campus: 'dataset/campus_profiles.json',
    enrollment: 'dataset/enrollment_profiles.json',
    directory: 'dataset/school_directory.json',
    locations: 'dataset/campus_locations.json',
    plans: 'dataset/guangdong_plan.json',
    referencePlans: 'dataset/guangdong_plan_reference.json',
    collegeCampus: 'dataset/college_campus_directory.json',
    nationalPlan: 'dataset/national_plan.json',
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
    for (const key of ['directory', 'admissions', 'verifiedAdmissions', 'campus', 'enrollment', 'locations', 'plans', 'referencePlans', 'collegeCampus', 'nationalPlan']) {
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
        current.college_plan = campus.total == null ? null : campus;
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
      current.national_plan = campus;
    }
    const main = normalize(school.locations?.main_campus);
    return [...entries.values()].sort((a, b) =>
      Number(normalize(b.campus.name) === main) - Number(normalize(a.campus.name) === main)
    );
  }

  function renderCampus(campus, key, main, plans, reference) {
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
    if (campus.national_plan) {
      const { assigned, campus_only: campusOnly } = campus.national_plan;
      const assignedSeats = sumYears(assigned);
      const campusOnlySeats = sumYears(campusOnly);
      if (assignedSeats || campusOnlySeats) {
        card.append(element('p', i18n.t("全国已有教学地点依据的名额 {0} 个，其中按学院归集 {1} 个。", number.format(assignedSeats + campusOnlySeats), number.format(assignedSeats))));
      } else {
        card.append(element('p', i18n.t('全国计划名额待核验。')));
      }
    }
    const names = [campus.name, ...(campus.aliases || [])].map(normalize);
    if (campus.college_plan) {
      const { total, annual, colleges_mapped: collegeCount } = campus.college_plan;
      card.append(element('p', i18n.t("按学院归集广东计划 {0} 人 · {1} 个学院 · {2} 年", number.format(total), collegeCount, Object.keys(annual).join('、'))));
    } else {
      for (const row of plans?.campuses || []) {
        if (!names.includes(normalize(row.name))) continue;
        const kind = row.scope?.includes('报到') ? i18n.t('广东招生计划报到参考')
          : reference ? i18n.t('广东招生计划参考小计') : i18n.t('广东招生计划归集');
        card.append(element('p', i18n.t("{0} {1} 人 · {2} · {3} 年", kind, number.format(row.total), row.scope, Object.keys(row.by_year).join('、'))));
      }
    }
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

  function planTable(caption, rows, years, complete) {
    const details = element('details', null, 'plan-table');
    details.append(element('summary', caption));
    details.addEventListener('toggle', () => {
      if (!details.open || details.querySelector('table')) return;
      const table = element('table', null, 'score-table');
      table.createCaption().textContent = caption;
      const heading = table.createTHead().insertRow();
      for (const text of [i18n.t('名称／口径'), ...years, complete ? i18n.t('合计') : i18n.t('已核验小计')]) {
        const th = element('th', text);
        th.scope = 'col';
        heading.append(th);
      }
      const body = table.createTBody();
      for (const row of rows) {
        const line = body.insertRow();
        line.insertCell().textContent = [row.name, row.college || row.scope].filter(Boolean).map(i18n.text).join(' · ');
        for (const year of years) {
          line.insertCell().textContent = row.by_year[year] == null ? '—' : number.format(row.by_year[year]);
        }
        line.insertCell().textContent = number.format(row.total);
      }
      details.append(table);
    });
    return details;
  }

  function sumYears(row) {
    return Object.values(row).reduce((sum, count) => sum + count, 0);
  }

  function renderNationalPlan(school) {
    const section = block(i18n.t('全国分省本科招生计划（2023–2026）'));
    const plan = school.nationalPlan;
    if (!plan || !Object.keys(plan.annual).length) {
      section.append(element('p', data.nationalPlan || failed.has('nationalPlan')
        ? i18n.t('全国分省本科计划待核验。') : i18n.t('正在加载全国分省本科计划…')));
      return section;
    }
    const { years, provinces, sources } = data.nationalPlan;
    section.append(element('p', i18n.t('累计大陆 31 个省级招生地区的公开计划。校方有明确学段安排时，按相应学段归集。缺记录的地区标为待核验。')));
    if (plan.separate_admission?.length) {
      section.append(element('p', i18n.t('本校单列招生代码可分别查看')));
      for (const name of plan.separate_admission) {
        const button = element('button', name, 'related-school');
        button.type = 'button';
        button.dataset.schoolName = name;
        section.append(button);
      }
    }
    const rows = plan.campuses.map(campus => ({
      name: campus.name, by_year: campus.assigned, total: sumYears(campus.assigned),
    })).filter(campus => campus.total);
    if (rows.length) section.append(planTable(i18n.t('校区名额汇总（按学院归集）'), rows, years, false));
    const other = plan.campuses.map(campus => ({
      name: campus.name, by_year: campus.campus_only, total: sumYears(campus.campus_only),
    })).filter(campus => campus.total);
    if (other.length) section.append(planTable(i18n.t('已确认校区、学院待核验的名额'), other, years, false));
    for (const year of years) {
      const annual = plan.annual[year];
      if (!annual) {
        section.append(element('p', i18n.t("{0} 年 · 暂无分省记录", year)));
        continue;
      }
      if (annual.unsplit) {
        const [total, assigned, campusOnly, , urls] = annual.unsplit;
        section.append(element('p', i18n.t("{0} 年 · 全国未分省计划 {1} 个 · 按学院归集 {2} 个 · 仅确认校区 {3} 个 · 校区待核验 {4} 个", year, number.format(total), number.format(assigned), number.format(campusOnly), number.format(annual.pending))));
        section.append(sourceLinks(urls.map(index => sources[index]), 'nationalPlan', i18n.t('校方未分省原表')));
        for (const [reason, count] of Object.entries(annual.gaps || {})) {
          section.append(element('p', i18n.t("{0} · {1} 个", reason, number.format(count))));
        }
        continue;
      }
      const details = element('details', null, 'plan-table');
      const count = Object.keys(annual.regions).length;
      details.append(element('summary', i18n.t("{0} 年 · {1}/{2} 个地区有记录 · {3} 个计划名额", year, count, provinces.length, number.format(annual.total))));
      details.append(element('p', i18n.t("按学院归集 {0} 个，已确认校区、学院待核验 {1} 个，校区待核验 {2} 个。", number.format(annual.assigned), number.format(annual.campus_only), number.format(annual.pending))));
      for (const [reason, count] of Object.entries(annual.gaps || {})) {
        details.append(element('p', i18n.t("{0} · {1} 个", reason, number.format(count))));
      }
      details.addEventListener('toggle', () => {
        if (!details.open || details.querySelector('table')) return;
        const table = element('table', null, 'score-table');
        table.createCaption().textContent = i18n.t("{0} 年分省招生计划覆盖", year);
        const heading = table.createTHead().insertRow();
        for (const label of [i18n.t('地区'), i18n.t('计划名额'), i18n.t('按学院归集'), i18n.t('仅确认校区'), i18n.t('来源')]) {
          const th = element('th', label);
          th.scope = 'col';
          heading.append(th);
        }
        const body = table.createTBody();
        for (const region of provinces) {
          const line = body.insertRow();
          line.insertCell().textContent = i18n.text(region);
          const values = annual.regions[region];
          if (!values) {
            const pending = line.insertCell();
            pending.colSpan = 4;
            pending.textContent = i18n.t('暂无可核验的分省计划明细');
            continue;
          }
          const [total, assigned, campusOnly, origin, urls, complete] = values;
          for (const value of [total, assigned, campusOnly]) line.insertCell().textContent = number.format(value);
          const label = [i18n.t('二次汇编'), complete ? i18n.t('校方原表') : i18n.t('校方原表（部分明细）'), i18n.t('校方原表转载'), i18n.t('考试院原表')][origin];
          line.insertCell().append(sourceLinks(urls.map(index => sources[index]), 'nationalPlan', label));
        }
        details.append(table);
      });
      section.append(details);
    }
    return section;
  }

  function renderPlans(school) {
    const reference = !school.plans && Boolean(school.referencePlans);
    const plan = school.plans || school.referencePlans;
    const section = block(i18n.t('广东本科招生计划（2023–2026）'));
    if (!plan) {
      section.append(element('p', (data.plans || failed.has('plans')) && (data.referencePlans || failed.has('referencePlans'))
        ? i18n.t('暂无已收录的广东分专业计划。') : i18n.t('正在加载招生计划…')));
      return section;
    }
    const years = (reference ? data.referencePlans : data.plans).years;
    if (reference) section.append(element('p', i18n.t('二次资料整理的普通本科历史类、物理类年度计划。')));
    for (const year of years) {
      const yearly = plan.annual[year];
      if (!yearly) {
        section.append(element('p', i18n.t("{0} 年 · 暂无来源", year)));
        continue;
      }
      const coverage = reference
        ? (yearly.complete ? i18n.t(' · 已比对正式投档计划总量') : i18n.t(' · 覆盖待核实'))
        : (yearly.complete ? '' : i18n.t(' · 部分明细'));
      section.append(element('p', i18n.t("{0} 年 · {1} 人 · {2}{3}", year, number.format(yearly.total), yearly.scope, coverage)));
      section.append(sourceLinks(yearly.source, 'plans', i18n.t("{0} 年招生计划", year)));
    }
    if (plan.total != null) {
      section.append(element('p', i18n.t("{0} {1} 人。", reference ? '四年参考合计' : '四年计划合计', number.format(plan.total))));
    } else if (reference) {
      section.append(element('p', i18n.t("已收录明细小计 {0} 人，四年资料有待核实。", number.format(plan.known_year_total))));
    } else {
      section.append(element('p', i18n.t('四年同口径资料待补齐。')));
    }
    section.append(element('p', i18n.t('计划名额按广东生源汇总。实际在读人数见学校与校区资料。招生大类保留原名。“—”表示该年无同名记录或资料缺失。')));
    const allMajors = plan.total != null && Object.values(plan.annual).every(y => y.complete);
    if (plan.majors?.length) section.append(planTable(i18n.t('按专业或招生大类'), plan.majors, years, allMajors));
    if (plan.colleges?.length) section.append(planTable(i18n.t('按学院（已确认归属）'), plan.colleges, years,
      plan.total != null && Object.values(plan.annual).every(y => y.college_mapped === y.total)));
    if (plan.campuses?.length) {
      const includesRegistration = plan.campuses.some(row => row.scope?.includes('报到'));
      const caption = includesRegistration ? i18n.t('按校区（含新生报到安排）')
        : reference ? i18n.t('按校区（办学地点参考）') : i18n.t('按校区（已确认归属）');
      section.append(planTable(caption, plan.campuses, years,
        !reference && allMajors && Object.values(plan.annual).every(y => y.campus_mapped === y.total)));
    }
    return section;
  }

  function renderPlacements(placements) {
    const section = block(i18n.t('目标学院本科生所在校区'));
    const list = element('ul', null, 'profile-list');
    for (const entry of placements) {
      const row = element('li');
      row.append(element('span', [entry.college, entry.campus].join(' · ')));
      if (entry.scope || entry.as_of) {
        row.append(element('p', [entry.scope, entry.as_of].filter(Boolean).join(' · ')));
      }
      row.append(sourceLinks([entry.source, entry.additional_source], 'campus'));
      list.append(row);
    }
    if (placements.length) section.append(list);
    else section.append(element('p', data.campus || failed.has('campus')
      ? i18n.t('暂无可核验的本科生校区安排。') : i18n.t('正在加载校区资料…')));
    return section;
  }

  function renderCollegeChoices(school) {
    const section = block(i18n.t('学院校区与招生计划人数'));
    const profile = school.collegeCampus || { campuses: [], colleges: [], annual: {}, roster_sources: [] };
    const years = (data.collegeCampus || data.nationalPlan).years;
    const campuses = new Map(profile.campuses.map(campus => [campus.name, campus]));
    const national = school.nationalPlan?.colleges || {};
    const colleges = new Map(profile.colleges.map(row => [row.name, row]));
    for (const name of Object.keys(national)) {
      if (!colleges.has(name)) colleges.set(name, { name, placements: [], campus_plan: [], sources: [] });
    }
    const figures = profile.campuses.filter(campus => Number.isFinite(campus.total));
    const annual = Object.values(profile.annual);
    const known = annual.reduce((sum, year) => sum + year.total, 0);
    const assigned = annual.reduce((sum, year) => sum + year.allocated, 0);
    const label = profile.roster_complete ? i18n.t('校方公布院系名录') : i18n.t('已收录院系');
    const located = [...colleges.values()].filter(row => row.placements.length || Object.keys(national[row.name] || {}).length).length;
    section.append(element('p', i18n.t("{0} {1} 个，其中 {2} 个有校区资料。展开可查看分学院的全国与广东名额。", label, colleges.size, located)));
    if (annual.length) {
      section.append(element('p', i18n.t("已归集 {0} 个，已收录 {1} 个名额。", number.format(assigned), number.format(known))));
    }
    if (annual.some(year => year.reference)) {
      section.append(element('p', i18n.t('部分年度来自二次资料。')));
    }
    if (!profile.four_year_comparable && annual.length) {
      section.append(element('p', i18n.t('部分年份或计划类型尚未完全核齐。')));
    }
    if (figures.length) {
      section.append(planTable(i18n.t('校区招生计划汇总'), figures.map(row => ({
        name: row.name, by_year: row.annual, total: row.total,
      })), years, profile.four_year_comparable && annual.every(y => y.total === y.allocated)));
    }
    if (annual.length) {
      const remainder = years.map(year => {
        const row = profile.annual[year];
        return row ? i18n.t("{0} 年 {1}", year, number.format(row.not_allocated)) : i18n.t("{0} 年资料缺失", year);
      });
      section.append(element('p', i18n.t("校区或学院归属待核验　{0}", remainder.join(' · '))));
    }
    if (!colleges.size) {
      section.append(element('p', i18n.t('院系名单待核验。')));
      return section;
    }
    const details = element('details', null, 'college-campus-list');
    const heading = element('summary', i18n.t('查看逐学院校区与人数'));
    details.append(heading);
    const filter = element('input');
    filter.type = 'search';
    filter.placeholder = i18n.t('输入学院或校区名称');
    filter.setAttribute('aria-label', i18n.t('查找学院或校区'));
    const list = element('div');
    details.append(filter, list);
    const renderRows = () => {
      const query = normalize(filter.value);
      const rows = [...colleges.values()].filter(row => !query || [
        row.name, ...row.placements.map(place => place.campus), ...row.campus_plan.map(place => place.name),
        ...Object.keys(national[row.name] || {}),
      ].some(value => [value, i18n.english(value)].some(name => normalize(name).includes(query))));
      list.replaceChildren();
      for (const row of rows) {
        const card = element('article', null, 'campus-card');
        card.append(element('h5', row.name));
        for (const [campus, counts] of Object.entries(national[row.name] || {})) {
          const address = (school.nationalPlan.campuses.find(point => point.name === campus) || campuses.get(campus))?.location;
          const yearly = years.filter(year => counts[year] != null).map(year => i18n.t("{0} 年 {1}", year, number.format(counts[year])));
          card.append(element('p', [campus, address, i18n.t("全国已归集 {0} 个名额", number.format(sumYears(counts))), yearly.join('、')].filter(Boolean).join(' · ')));
        }
        const total = Number.isFinite(row.total) ? i18n.t("已收录广东计划 {0} 人", number.format(row.total)) : i18n.t('该院广东计划待核验');
        card.append(element('p', total));
        for (const quota of row.campus_plan) {
          const yearly = years.filter(year => quota.annual[year] != null).map(year => i18n.t("{0} 年 {1}", year, number.format(quota.annual[year])));
          card.append(element('p', i18n.t("{0} · {1} 人 · {2}", quota.name, number.format(quota.total), yearly.join('、'))));
          card.append(sourceLinks(quota.sources, 'collegeCampus', i18n.t('计划归属来源')));
        }
        const hasNationalQuota = Object.keys(national[row.name] || {}).length > 0;
        if (!row.placements.length && !hasNationalQuota) {
          card.append(element('p', i18n.t('校区归属待核验，缺少对应届别的本科就读地点依据。')));
          if (row.sources.length) card.append(sourceLinks(row.sources, 'collegeCampus', i18n.t('学院资料')));
        } else {
          const places = new Map();
          for (const place of row.placements) {
            const id = [place.campus, place.scope, place.major || ''].join('|');
            if (places.has(id)) {
              const saved = places.get(id);
              saved.years = [...new Set([...saved.years, ...(place.years || [])])].sort();
              saved.sources.add(place.source);
            } else {
              places.set(id, { ...place, years: place.years || [], sources: new Set([place.source]) });
            }
          }
          for (const place of places.values()) {
            const address = campuses.get(place.campus)?.location;
            const dates = place.years.length ? i18n.t("{0} 级", place.years.join('、')) : place.as_of;
            card.append(element('p', [place.campus, address, place.scope, dates, place.major].filter(Boolean).join(' · ')));
            card.append(sourceLinks([...place.sources], 'collegeCampus', i18n.t('校区归属来源')));
          }
          if (!hasNationalQuota) card.append(element('p', i18n.t('全国名额待归集，现有地点资料与分省招生明细尚无法按届别核对。')));
        }
        list.append(card);
      }
      if (!rows.length) list.append(element('p', i18n.t('没有匹配的学院。')));
    };
    details.addEventListener('toggle', () => {
      if (details.open && !list.childElementCount) renderRows();
    });
    filter.addEventListener('input', renderRows);
    section.append(details);
    if (profile.roster_sources.length) section.append(sourceLinks(profile.roster_sources, 'collegeCampus', i18n.t('院系名录来源')));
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
    content.append(totals, renderNationalPlan(school), renderPlans(school));

    if (school.collegeCampus || Object.keys(school.nationalPlan?.colleges || {}).length) content.append(renderCollegeChoices(school));
    else content.append(renderPlacements((school.campus?.college_placements || []).filter(entry => entry.undergraduate)));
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
      campuses.append(renderCampus(campus, key, normalize(campus.name) === main, school.plans || school.referencePlans, !school.plans));
    }
    if (!campusRows.length) campuses.append(element('p', failed.has('campus') ? i18n.t('校区资料加载失败，请刷新重试。')
      : data.campus ? i18n.t('暂无可核验的校区资料。') : i18n.t('正在加载校区资料…')));
    content.append(campuses);

    const related = school.directory?.related_independent_schools || [];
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

  function render(school) {
    const aliases = document.getElementById('d-aliases');
    aliases.hidden = !school.aliases.length;
    aliases.textContent = school.aliases.length ? i18n.t("曾用名或其他名称　{0}", school.aliases.join('、')) : '';
    document.getElementById('d-admissions').replaceChildren(renderAdmissions(school));
    document.getElementById('d-profile').replaceChildren(renderProfile(school));
  }

  return { load, build, search, exact, render };
})();
