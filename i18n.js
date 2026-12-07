const i18n = (() => {
  const supported = ['zh-CN', 'zh-TW', 'en'];
  const preferenceKey = 'sa-um-language';
  let language = 'zh-CN';
  try {
    const requested = new URLSearchParams(location.search).get('lang');
    const preferred = localStorage.getItem(preferenceKey);
    if (supported.includes(requested)) language = requested;
    else if (supported.includes(preferred)) language = preferred;
  } catch {
    // The interface still works with browser storage disabled.
  }

  function convert(value, mapping) {
    return value.replace(/[\u3400-\u9fff]/g, ch => mapping[ch] || ch);
  }

  function text(value) {
    if (typeof value !== 'string') return value;
    if (language === 'en') return english(value) ?? value;
    if (language === 'zh-TW') {
      return Object.hasOwn(localeData.traditional, value)
        ? localeData.traditional[value] : convert(value, localeData.simplifiedToTraditional);
    }
    return value;
  }

  function english(value) {
    return Object.hasOwn(localeData.english, value) ? localeData.english[value] : undefined;
  }

  function t(message, ...values) {
    return text(message).replace(/\{(\d+)\}/g, (_, index) => text(values[index]) ?? '');
  }

  function searchKey(value) {
    return convert(String(value ?? '').normalize('NFKC'), localeData.traditionalToSimplified)
      .toLowerCase().replace(/[’‘]/g, "'").replace(/\s+/g, '');
  }

  function setLanguage(value) {
    if (!supported.includes(value)) return;
    language = value;
    try {
      const url = new URL(location.href);
      url.searchParams.set('lang', value);
      history.replaceState(history.state, '', url);
      localStorage.setItem(preferenceKey, value);
    } catch {
      // Language switching also works without writable storage or history.
    }
  }

  function applyStatic() {
    document.documentElement.lang = language;
    for (const node of document.querySelectorAll('[data-i18n]')) {
      const key = node.dataset.i18n || node.textContent;
      node.dataset.i18n = key;
      node.textContent = text(key);
    }
    for (const attr of ['placeholder', 'aria-label']) {
      const marker = 'data-i18n-' + attr;
      for (const node of document.querySelectorAll('[' + marker + ']')) {
        const key = node.getAttribute(marker) || node.getAttribute(attr);
        node.setAttribute(marker, key);
        node.setAttribute(attr, text(key));
      }
    }
  }

  return { text, t, english, searchKey, setLanguage, applyStatic, get language() { return language; } };
})();
