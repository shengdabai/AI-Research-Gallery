(function () {
  'use strict';

  var PAGE_SIZE = 24;
  var THEME_KEY = 'arg-theme';
  var BOOKMARK_KEY = 'arg-bookmarks';

  var state = {
    items: [],
    categories: [],
    q: '',
    cat: 'all',
    minStar: 0,
    sort: 'date-desc',
    savedOnly: false,
    visibleLimit: PAGE_SIZE,
    isComposing: false,
    bookmarks: new Set(),
    storageBlocked: false,
    fetchController: null,
    searchTimer: null,
    staticFallbackItems: []
  };

  var els = {
    themeToggle: document.getElementById('themeToggle'),
    themeToggleText: document.getElementById('themeToggleText'),
    searchInput: document.getElementById('searchInput'),
    searchClearBtn: document.getElementById('searchClearBtn'),
    starFilter: document.getElementById('starFilter'),
    sortSelect: document.getElementById('sortSelect'),
    savedToggleBtn: document.getElementById('savedToggleBtn'),
    categoryBar: document.getElementById('categoryBar'),
    resultsCount: document.getElementById('resultsCount'),
    resetFiltersBtn: document.getElementById('resetFiltersBtn'),
    resetHint: document.getElementById('resetHint'),
    loadingState: document.getElementById('loadingState'),
    emptyState: document.getElementById('emptyState'),
    emptyDesc: document.getElementById('emptyDesc'),
    emptyResetBtn: document.getElementById('emptyResetBtn'),
    catalogGrid: document.getElementById('catalogGrid'),
    paginationBar: document.getElementById('paginationBar'),
    paginationStatus: document.getElementById('paginationStatus'),
    loadMoreBtn: document.getElementById('loadMoreBtn'),
    showAllBtn: document.getElementById('showAllBtn'),
    offlineBanner: document.getElementById('offlineBanner'),
    errorBanner: document.getElementById('errorBanner'),
    errorMessage: document.getElementById('errorMessage'),
    retryFetchBtn: document.getElementById('retryFetchBtn'),
    permissionBanner: document.getElementById('permissionBanner'),
    permissionText: document.getElementById('permissionText'),
    permissionCopyInput: document.getElementById('permissionCopyInput'),
    permissionDismissBtn: document.getElementById('permissionDismissBtn')
  };

  function syncThemeButton() {
    if (!els.themeToggle) return;
    var current = document.documentElement.getAttribute('data-theme') || 'light';
    var isDark = current === 'dark';
    els.themeToggle.setAttribute('aria-pressed', String(isDark));
    if (els.themeToggleText) {
      els.themeToggleText.textContent = isDark ? '切换浅色' : '切换深色';
    }
  }

  function toggleTheme() {
    var current = document.documentElement.getAttribute('data-theme') || 'light';
    var next = current === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', next);
    document.documentElement.style.colorScheme = next;
    try {
      window.localStorage.setItem(THEME_KEY, next);
    } catch (e) {
      showPermissionNotice('浏览器限制本地存储权限，深浅色切换仅在当前页面生效。', null);
    }
    syncThemeButton();
  }

  function showPermissionNotice(message, fallbackUrl) {
    if (!els.permissionBanner || !els.permissionText) return;
    els.permissionText.textContent = message;
    if (els.permissionCopyInput) {
      if (fallbackUrl) {
        els.permissionCopyInput.hidden = false;
        els.permissionCopyInput.value = fallbackUrl;
        els.permissionCopyInput.focus();
        els.permissionCopyInput.select();
      } else {
        els.permissionCopyInput.hidden = true;
        els.permissionCopyInput.value = '';
      }
    }
    els.permissionBanner.hidden = false;
  }

  function hidePermissionNotice() {
    if (els.permissionBanner) els.permissionBanner.hidden = true;
  }

  function loadBookmarks() {
    try {
      var raw = window.localStorage.getItem(BOOKMARK_KEY);
      if (raw) {
        var arr = JSON.parse(raw);
        if (Array.isArray(arr)) {
          state.bookmarks = new Set(arr.filter(function (x) { return typeof x === 'string'; }));
        }
      }
    } catch (e) {
      state.storageBlocked = true;
    }
  }

  function saveBookmarks() {
    try {
      window.localStorage.setItem(BOOKMARK_KEY, JSON.stringify(Array.from(state.bookmarks)));
      state.storageBlocked = false;
    } catch (e) {
      state.storageBlocked = true;
      showPermissionNotice('浏览器限制本地存储权限，收藏状态仅保存在当前会话。', null);
    }
  }

  function parseUrlParams() {
    var params = new URLSearchParams(window.location.search);
    state.q = (params.get('q') || '').trim();
    state.cat = params.get('cat') || 'all';
    var ms = parseInt(params.get('minStar') || '0', 10);
    state.minStar = ms >= 3 && ms <= 5 ? ms : 0;
    var sort = params.get('sort') || 'date-desc';
    state.sort = ['date-desc', 'date-asc', 'stars-desc', 'title-asc'].indexOf(sort) >= 0 ? sort : 'date-desc';
    state.savedOnly = params.get('saved') === '1';
  }

  function syncUrlParams() {
    if (!window.history || !window.history.replaceState) return;
    var params = new URLSearchParams();
    if (state.q) params.set('q', state.q);
    if (state.cat && state.cat !== 'all') params.set('cat', state.cat);
    if (state.minStar > 0) params.set('minStar', String(state.minStar));
    if (state.sort && state.sort !== 'date-desc') params.set('sort', state.sort);
    if (state.savedOnly) params.set('saved', '1');
    var qs = params.toString();
    var target = window.location.pathname + (qs ? '?' + qs : '') + window.location.hash;
    try {
      window.history.replaceState(null, '', target);
    } catch (e) {
      // Ignore in restricted history contexts
    }
  }

  function syncControlsFromState() {
    if (els.searchInput && els.searchInput.value !== state.q) {
      els.searchInput.value = state.q;
    }
    if (els.searchClearBtn) {
      els.searchClearBtn.hidden = state.q.length === 0;
    }
    if (els.starFilter) {
      els.starFilter.value = String(state.minStar);
    }
    if (els.sortSelect) {
      els.sortSelect.value = state.sort;
    }
    if (els.savedToggleBtn) {
      els.savedToggleBtn.setAttribute('aria-pressed', String(state.savedOnly));
      els.savedToggleBtn.textContent = state.savedOnly
        ? '已收藏 (' + state.bookmarks.size + ')'
        : '仅看收藏 (' + state.bookmarks.size + ')';
    }
    var hasActiveFilter =
      state.q.length > 0 ||
      state.cat !== 'all' ||
      state.minStar > 0 ||
      state.sort !== 'date-desc' ||
      state.savedOnly;

    if (els.resetFiltersBtn) {
      els.resetFiltersBtn.disabled = !hasActiveFilter;
      els.resetFiltersBtn.setAttribute('aria-disabled', String(!hasActiveFilter));
      els.resetFiltersBtn.title = hasActiveFilter ? '重置全部筛选条件' : '当前未启用筛选条件';
    }
    if (els.resetHint) {
      els.resetHint.textContent = hasActiveFilter ? '' : '当前未启用筛选条件';
    }
  }

  function extractStaticFallbackFromDOM() {
    if (!els.catalogGrid) return [];
    var cards = els.catalogGrid.querySelectorAll('article.essay-card');
    var list = [];
    for (var i = 0; i < cards.length; i++) {
      var card = cards[i];
      var link = card.querySelector('.card-title a');
      var excerpt = card.querySelector('.card-excerpt');
      list.push({
        path: card.getAttribute('data-path') || (link ? link.getAttribute('href') : ''),
        category: card.getAttribute('data-cat') || 'uncategorized',
        categoryZh: card.getAttribute('data-cat-zh') || '',
        title: link ? link.textContent.trim() : '',
        description: excerpt ? excerpt.textContent.trim() : '',
        date: card.getAttribute('data-date') || '',
        stars: parseInt(card.getAttribute('data-stars') || '3', 10),
        readMinutes: parseInt(card.getAttribute('data-read-min') || '5', 10),
        metadataStatus: card.getAttribute('data-meta-status') || 'complete'
      });
    }
    return list;
  }

  function renderCategoryPills() {
    if (!els.categoryBar) return;
    els.categoryBar.textContent = '';

    var counts = {};
    state.items.forEach(function (item) {
      counts[item.category] = (counts[item.category] || 0) + 1;
    });

    var allBtn = document.createElement('button');
    allBtn.type = 'button';
    allBtn.className = 'cat-pill';
    allBtn.setAttribute('data-cat', 'all');
    allBtn.setAttribute('aria-pressed', String(state.cat === 'all'));
    allBtn.appendChild(document.createTextNode('全部主题 '));
    var allCnt = document.createElement('span');
    allCnt.className = 'cat-count';
    allCnt.textContent = String(state.items.length);
    allBtn.appendChild(allCnt);
    allBtn.addEventListener('click', function () {
      state.cat = 'all';
      state.visibleLimit = PAGE_SIZE;
      renderAll();
    });
    els.categoryBar.appendChild(allBtn);

    state.categories.forEach(function (cat) {
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'cat-pill';
      btn.setAttribute('data-cat', cat.slug);
      btn.setAttribute('aria-pressed', String(state.cat === cat.slug));
      btn.appendChild(document.createTextNode(cat.zh + ' '));
      var cnt = document.createElement('span');
      cnt.className = 'cat-count';
      cnt.textContent = String(counts[cat.slug] || 0);
      btn.appendChild(cnt);
      btn.addEventListener('click', function () {
        state.cat = cat.slug;
        state.visibleLimit = PAGE_SIZE;
        renderAll();
      });
      els.categoryBar.appendChild(btn);
    });
  }

  function filterAndSortItems() {
    var tokens = state.q
      .toLowerCase()
      .split(/\s+/)
      .filter(function (t) { return t.length > 0; });

    var filtered = state.items.filter(function (item) {
      if (state.cat !== 'all' && item.category !== state.cat) return false;
      if (state.minStar > 0 && item.stars < state.minStar) return false;
      if (state.savedOnly && !state.bookmarks.has(item.path)) return false;
      if (tokens.length > 0) {
        var hay = (
          item.title + ' ' +
          item.description + ' ' +
          item.categoryZh + ' ' +
          item.category + ' ' +
          item.date + ' ' +
          item.path
        ).toLowerCase();
        for (var i = 0; i < tokens.length; i++) {
          if (hay.indexOf(tokens[i]) === -1) return false;
        }
      }
      return true;
    });

    filtered.sort(function (a, b) {
      if (state.sort === 'date-asc') {
        return a.date.localeCompare(b.date) || a.title.localeCompare(b.title, 'zh-CN');
      }
      if (state.sort === 'stars-desc') {
        return (b.stars - a.stars) || b.date.localeCompare(a.date) || a.title.localeCompare(b.title, 'zh-CN');
      }
      if (state.sort === 'title-asc') {
        return a.title.localeCompare(b.title, 'zh-CN');
      }
      return b.date.localeCompare(a.date) || (b.stars - a.stars) || a.title.localeCompare(b.title, 'zh-CN');
    });

    return filtered;
  }

  function copyEssayUrl(relPath, triggerBtn) {
    var fullUrl;
    try {
      fullUrl = new URL(relPath, window.location.href).href;
    } catch (e) {
      fullUrl = relPath;
    }

    var onCopied = function () {
      if (!triggerBtn) return;
      var orig = triggerBtn.textContent;
      triggerBtn.textContent = '已复制';
      window.setTimeout(function () {
        triggerBtn.textContent = orig;
      }, 1500);
    };

    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(fullUrl).then(onCopied, function () {
        showPermissionNotice('剪贴板写入权限受限，请按 ⌘C / Ctrl+C 手动复制链接：', fullUrl);
      });
    } else {
      showPermissionNotice('当前环境未开放剪贴板权限，请手动复制链接：', fullUrl);
    }
  }

  function buildCardElement(item) {
    var article = document.createElement('article');
    article.className = 'essay-card';
    article.setAttribute('data-path', item.path);
    article.setAttribute('data-cat', item.category);
    article.setAttribute('data-date', item.date);
    article.setAttribute('data-stars', String(item.stars));
    article.setAttribute('data-meta-status', item.metadataStatus || 'complete');

    var top = document.createElement('div');
    top.className = 'card-meta-top';

    var catBadge = document.createElement('span');
    catBadge.className = 'card-cat';
    catBadge.textContent = item.categoryZh || item.category;
    top.appendChild(catBadge);

    var starsEl = document.createElement('span');
    starsEl.className = 'card-stars';
    starsEl.setAttribute('aria-label', '推荐度 ' + item.stars + ' 星');
    starsEl.textContent = '★'.repeat(item.stars);
    top.appendChild(starsEl);
    article.appendChild(top);

    var h3 = document.createElement('h3');
    h3.className = 'card-title';
    var link = document.createElement('a');
    link.href = item.path;
    link.textContent = item.title;
    h3.appendChild(link);
    article.appendChild(h3);

    var excerpt = document.createElement('p');
    excerpt.className = 'card-excerpt';
    excerpt.textContent = item.description || '点击查看完整研究报告与可视化分析。';
    article.appendChild(excerpt);

    var badges = document.createElement('div');
    badges.className = 'card-badges';
    var dateSpan = document.createElement('span');
    dateSpan.textContent = item.date;
    badges.appendChild(dateSpan);

    var readSpan = document.createElement('span');
    readSpan.textContent = '约 ' + (item.readMinutes || 5) + ' 分钟';
    badges.appendChild(readSpan);

    if (item.metadataStatus === 'partial') {
      var partialBadge = document.createElement('span');
      partialBadge.className = 'partial-badge';
      partialBadge.textContent = '部分元数据';
      partialBadge.title = '该报告摘要由正文首段自动提取';
      badges.appendChild(partialBadge);
    }
    article.appendChild(badges);

    var footer = document.createElement('div');
    footer.className = 'card-footer';

    var actions = document.createElement('div');
    actions.className = 'card-actions';

    var isSaved = state.bookmarks.has(item.path);
    var saveBtn = document.createElement('button');
    saveBtn.type = 'button';
    saveBtn.className = 'card-action-btn';
    saveBtn.setAttribute('aria-pressed', String(isSaved));
    saveBtn.textContent = isSaved ? '★ 已收藏' : '☆ 收藏';
    saveBtn.addEventListener('click', function () {
      if (state.bookmarks.has(item.path)) {
        state.bookmarks.delete(item.path);
      } else {
        state.bookmarks.add(item.path);
      }
      saveBookmarks();
      renderAll();
    });
    actions.appendChild(saveBtn);

    var copyBtn = document.createElement('button');
    copyBtn.type = 'button';
    copyBtn.className = 'card-action-btn';
    copyBtn.textContent = '复制链接';
    copyBtn.addEventListener('click', function () {
      copyEssayUrl(item.path, copyBtn);
    });
    actions.appendChild(copyBtn);

    footer.appendChild(actions);

    var readLink = document.createElement('a');
    readLink.className = 'card-read-link';
    readLink.href = item.path;
    readLink.textContent = '阅读报告 →';
    footer.appendChild(readLink);

    article.appendChild(footer);
    return article;
  }

  function renderAll() {
    syncControlsFromState();
    syncUrlParams();
    renderCategoryPills();

    var filtered = filterAndSortItems();
    var total = state.items.length;
    var matched = filtered.length;

    if (els.resultsCount) {
      if (matched === total) {
        els.resultsCount.textContent = '共 ' + total + ' 篇研究报告';
      } else {
        els.resultsCount.textContent = '已筛选出 ' + matched + ' / ' + total + ' 篇研究报告';
      }
    }

    if (!els.catalogGrid) return;
    els.catalogGrid.textContent = '';

    if (matched === 0) {
      els.catalogGrid.hidden = true;
      if (els.paginationBar) els.paginationBar.hidden = true;
      if (els.emptyState) {
        els.emptyState.hidden = false;
        if (els.emptyDesc) {
          els.emptyDesc.textContent = state.q
            ? '未找到包含「' + state.q + '」的研究报告，你可以清空关键词或重置筛选条件。'
            : '当前主题或星级筛选下暂无匹配报告，点击下方按钮即可恢复全部目录。';
        }
      }
      return;
    }

    if (els.emptyState) els.emptyState.hidden = true;
    els.catalogGrid.hidden = false;

    var visibleCount = Math.min(state.visibleLimit, matched);
    var frag = document.createDocumentFragment();
    for (var i = 0; i < visibleCount; i++) {
      frag.appendChild(buildCardElement(filtered[i]));
    }
    els.catalogGrid.appendChild(frag);

    if (els.paginationBar) {
      var remaining = matched - visibleCount;
      els.paginationBar.hidden = matched <= PAGE_SIZE;
      if (els.paginationStatus) {
        els.paginationStatus.textContent = '当前显示 ' + visibleCount + ' / ' + matched + ' 篇';
      }
      if (els.loadMoreBtn) {
        els.loadMoreBtn.hidden = remaining <= 0;
        els.loadMoreBtn.textContent = '加载更多 (+' + Math.min(PAGE_SIZE, remaining) + ')';
      }
      if (els.showAllBtn) {
        els.showAllBtn.hidden = remaining <= 0;
      }
    }
  }

  function resetAllFilters() {
    if (state.searchTimer) {
      window.clearTimeout(state.searchTimer);
      state.searchTimer = null;
    }
    state.q = '';
    state.cat = 'all';
    state.minStar = 0;
    state.sort = 'date-desc';
    state.savedOnly = false;
    state.visibleLimit = PAGE_SIZE;
    renderAll();
    if (els.searchInput) els.searchInput.focus();
  }

  function setLoading(isLoading) {
    if (els.loadingState) {
      els.loadingState.hidden = !isLoading;
      els.loadingState.setAttribute('aria-busy', String(isLoading));
    }
    if (els.catalogGrid && isLoading) {
      els.catalogGrid.hidden = true;
    }
  }

  function updateOfflineBanner() {
    if (!els.offlineBanner) return;
    els.offlineBanner.hidden = navigator.onLine !== false;
  }

  function fetchCatalog() {
    if (state.fetchController) {
      state.fetchController.abort();
    }
    var controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    state.fetchController = controller;

    if (els.errorBanner) els.errorBanner.hidden = true;
    setLoading(true);

    window.fetch('./assets/catalog.json', controller ? { signal: controller.signal } : undefined)
      .then(function (resp) {
        if (!resp.ok) {
          throw new Error('HTTP ' + resp.status);
        }
        return resp.json();
      })
      .then(function (data) {
        if (!data || !Array.isArray(data.essays)) {
          throw new Error('目录数据格式无效');
        }
        state.categories = Array.isArray(data.categories) ? data.categories : [];
        state.items = data.essays;
        setLoading(false);
        renderAll();
      })
      .catch(function (err) {
        if (err && err.name === 'AbortError') return;
        setLoading(false);
        if (els.errorBanner) {
          els.errorBanner.hidden = false;
          if (els.errorMessage) {
            els.errorMessage.textContent = '目录索引加载失败（' + (err && err.message ? err.message : '网络异常') + '），已保留你的搜索词并切换为页面内静态目录。';
          }
        }
        if (state.items.length === 0 && state.staticFallbackItems.length > 0) {
          state.items = state.staticFallbackItems.slice();
          var seenCats = {};
          state.categories = [];
          state.items.forEach(function (it) {
            if (!seenCats[it.category]) {
              seenCats[it.category] = true;
              state.categories.push({ slug: it.category, zh: it.categoryZh || it.category });
            }
          });
        }
        renderAll();
      });
  }

  function bindEvents() {
    if (els.themeToggle) {
      els.themeToggle.addEventListener('click', toggleTheme);
    }

    if (els.searchInput) {
      els.searchInput.addEventListener('compositionstart', function () {
        state.isComposing = true;
        if (state.searchTimer) {
          window.clearTimeout(state.searchTimer);
          state.searchTimer = null;
        }
      });
      els.searchInput.addEventListener('compositionend', function () {
        state.isComposing = false;
        if (state.searchTimer) {
          window.clearTimeout(state.searchTimer);
          state.searchTimer = null;
        }
        state.q = els.searchInput.value.trim();
        state.visibleLimit = PAGE_SIZE;
        renderAll();
      });
      els.searchInput.addEventListener('input', function () {
        if (state.isComposing) return;
        if (state.searchTimer) window.clearTimeout(state.searchTimer);
        state.searchTimer = window.setTimeout(function () {
          state.searchTimer = null;
          if (state.isComposing) return;
          state.q = els.searchInput.value.trim();
          state.visibleLimit = PAGE_SIZE;
          renderAll();
        }, 80);
      });
      els.searchInput.addEventListener('keydown', function (e) {
        if (e.isComposing || e.keyCode === 229 || state.isComposing) return;
        if (e.key === 'Enter') {
          e.preventDefault();
          if (state.searchTimer) window.clearTimeout(state.searchTimer);
          state.q = els.searchInput.value.trim();
          state.visibleLimit = PAGE_SIZE;
          renderAll();
        } else if (e.key === 'Escape') {
          if (els.searchInput.value) {
            e.preventDefault();
            els.searchInput.value = '';
            state.q = '';
            state.visibleLimit = PAGE_SIZE;
            renderAll();
          }
        }
      });
    }

    if (els.searchClearBtn) {
      els.searchClearBtn.addEventListener('click', function () {
        if (els.searchInput) els.searchInput.value = '';
        state.q = '';
        state.visibleLimit = PAGE_SIZE;
        renderAll();
        if (els.searchInput) els.searchInput.focus();
      });
    }

    if (els.starFilter) {
      els.starFilter.addEventListener('change', function () {
        state.minStar = parseInt(els.starFilter.value, 10) || 0;
        state.visibleLimit = PAGE_SIZE;
        renderAll();
      });
    }

    if (els.sortSelect) {
      els.sortSelect.addEventListener('change', function () {
        state.sort = els.sortSelect.value;
        state.visibleLimit = PAGE_SIZE;
        renderAll();
      });
    }

    if (els.savedToggleBtn) {
      els.savedToggleBtn.addEventListener('click', function () {
        state.savedOnly = !state.savedOnly;
        state.visibleLimit = PAGE_SIZE;
        renderAll();
      });
    }

    if (els.resetFiltersBtn) {
      els.resetFiltersBtn.addEventListener('click', resetAllFilters);
    }

    if (els.emptyResetBtn) {
      els.emptyResetBtn.addEventListener('click', resetAllFilters);
    }

    if (els.loadMoreBtn) {
      els.loadMoreBtn.addEventListener('click', function () {
        state.visibleLimit += PAGE_SIZE;
        renderAll();
      });
    }

    if (els.showAllBtn) {
      els.showAllBtn.addEventListener('click', function () {
        state.visibleLimit = Math.max(state.items.length, PAGE_SIZE);
        renderAll();
      });
    }

    if (els.retryFetchBtn) {
      els.retryFetchBtn.addEventListener('click', fetchCatalog);
    }

    if (els.permissionDismissBtn) {
      els.permissionDismissBtn.addEventListener('click', hidePermissionNotice);
    }

    document.addEventListener('keydown', function (e) {
      if (e.isComposing || e.keyCode === 229 || state.isComposing) return;
      var tag = e.target && e.target.tagName ? e.target.tagName.toLowerCase() : '';
      var isEditable = tag === 'input' || tag === 'textarea' || tag === 'select' || (e.target && e.target.isContentEditable);
      if (e.key === '/' && !isEditable && !e.ctrlKey && !e.metaKey && !e.altKey) {
        if (els.searchInput) {
          e.preventDefault();
          els.searchInput.focus();
          els.searchInput.select();
        }
      } else if (e.key === 'Escape' && els.permissionBanner && !els.permissionBanner.hidden) {
        hidePermissionNotice();
      }
    });

    window.addEventListener('online', updateOfflineBanner);
    window.addEventListener('offline', updateOfflineBanner);
    window.addEventListener('popstate', function () {
      parseUrlParams();
      state.visibleLimit = PAGE_SIZE;
      renderAll();
    });
    window.addEventListener('beforeunload', function () {
      if (state.fetchController) {
        state.fetchController.abort();
      }
    });
  }

  function init() {
    syncThemeButton();
    loadBookmarks();
    state.staticFallbackItems = extractStaticFallbackFromDOM();
    parseUrlParams();
    syncControlsFromState();
    updateOfflineBanner();
    bindEvents();
    fetchCatalog();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
