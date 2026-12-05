/* 全局功能搜索：界面、匹配、最近使用与定位
 *
 * 索引清单位于 feature-search-config.js；本文件只负责搜索和跳转。
 * 定位只做导航：切页、展开折叠区、切换原页签、打开只读弹窗、滚动、高亮 1.5 秒，
 * 不触发保存、运行、删除、解锁等任何实际操作。
 */
(function () {
  'use strict';

  var MAX_RECENT = 6;
  var RECENT_KEY = 'tgp_feature_recent_v1';
  var HIT_MS = 1500;
  var ITEMS = Array.isArray(window.FEATURE_SEARCH_ITEMS) ? window.FEATURE_SEARCH_ITEMS : [];

  var ICONS = {
    grid: '<rect x="3.5" y="3.5" width="7" height="7" rx="2"/><rect x="13.5" y="3.5" width="7" height="7" rx="2"/><rect x="3.5" y="13.5" width="7" height="7" rx="2"/><rect x="13.5" y="13.5" width="7" height="7" rx="2"/>',
    bolt: '<path d="M13 2 4.5 13H11l-1 9 8.5-11H12z"/>',
    shield: '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
    server: '<rect x="4" y="3" width="16" height="7" rx="2"/><rect x="4" y="14" width="16" height="7" rx="2"/><path d="M8 6.5h.01M8 17.5h.01"/>',
    users: '<path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM23 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/>',
    spark: '<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/><path d="M19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z"/>',
    key: '<circle cx="7.5" cy="15.5" r="4.5"/><path d="m11 12 9-9M16 3h5v5"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    link: '<path d="M10 13a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1 1"/><path d="M14 11a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1-1"/>',
    code: '<path d="m8 5-6 7 6 7m8-14 6 7-6 7m-3-16-2 18"/>',
    button: '<path d="M4 4h16v12H9l-5 4zM8 8h8M8 12h5"/>',
    cc: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 9h10M7 13h6"/>',
    monitor: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2M8 3 6 1M16 3l2-2"/>',
    gift: '<path d="M20 12v10H4V12M12 22V8M2 8h20v4H2zM12 8H7.5A2.5 2.5 0 1 1 10 5.5zM12 8h4.5A2.5 2.5 0 1 0 14 5.5z"/>',
    game: '<path d="M12 2l3 7h7l-5.6 4.3 2.1 7.7L12 17l-6.5 4 2.1-7.7L2 9h7z"/>',
    water: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM19 8v6M22 11h-6"/>',
    check: '<path d="M20 6 9 17l-5-5"/>',
    bot: '<rect x="4" y="7" width="16" height="13" rx="4"/><path d="M12 3v4M8 12h.01M16 12h.01M9 16h6"/>',
    book: '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20M4 19.5V5a2 2 0 0 1 2-2h14v14H6.5A2.5 2.5 0 0 0 4 19.5zM8 7h8"/>',
    test: '<rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 10a7 7 0 0 0 14 0M12 17v5M8 22h8"/>',
    image: '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="8.5" cy="9" r="1.5"/><path d="m5 17 4-4 3 3 2-2 5 5"/>',
    chat: '<path d="M21 15a4 4 0 0 1-4 4H8l-5 3V7a4 4 0 0 1 4-4h10a4 4 0 0 1 4 4z"/><path d="M8 9h8M8 13h5"/>',
    play: '<path d="M3 5h18v14H3z"/><path d="M10 9l5 3-5 3z"/>',
    custom: '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
    search: '<circle cx="11" cy="11" r="7"/><path d="m16.5 16.5 4 4"/>',
    filter: '<path d="M3 5h18l-7 8v5l-4 2v-7z"/>',
    list: '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    gear: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1-2.8 2.8-.1-.1a1.7 1.7 0 0 0-1.9-.3 1.7 1.7 0 0 0-1 1.6V21h-4v-.1A1.7 1.7 0 0 0 9 19.4a1.7 1.7 0 0 0-1.9.3l-.1.1L4.2 17l.1-.1a1.7 1.7 0 0 0 .3-1.9A1.7 1.7 0 0 0 3 14H3v-4h.1A1.7 1.7 0 0 0 4.6 9a1.7 1.7 0 0 0-.3-1.9L4.2 7 7 4.2l.1.1A1.7 1.7 0 0 0 9 4.6 1.7 1.7 0 0 0 10 3V3h4v.1A1.7 1.7 0 0 0 15 4.6a1.7 1.7 0 0 0 1.9-.3l.1-.1L19.8 7l-.1.1a1.7 1.7 0 0 0-.3 1.9A1.7 1.7 0 0 0 21 10h.1v4H21a1.7 1.7 0 0 0-1.6 1z"/>',
    palette: '<circle cx="12" cy="12" r="9"/><circle cx="8" cy="9" r="1"/><circle cx="12" cy="7" r="1"/><circle cx="16" cy="9" r="1"/><path d="M12 21a9 9 0 0 1 0-18c5 0 9 3 9 7 0 3-2 5-5 5h-2a2 2 0 0 0-2 2z"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M19.1 4.9l-1.4 1.4M6.3 17.7l-1.4 1.4"/>',
    moon: '<path d="M21 12.8A9 9 0 1 1 11.2 3 7 7 0 0 0 21 12.8z"/>',
    layers: '<path d="m12 2 9 5-9 5-9-5zM3 12l9 5 9-5M3 17l9 5 9-5"/>',
    bell: '<path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9M13.7 21a2 2 0 0 1-3.4 0"/>',
    alert: '<path d="M12 3 2 21h20z"/><path d="M12 9v5M12 18h.01"/>',
    globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.6 2.4 4 5.6 4 9s-1.4 6.6-4 9c-2.6-2.4-4-5.6-4-9s1.4-6.6 4-9z"/>',
    terminal: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="m7 8 4 4-4 4M13 16h4"/>',
    folder: '<path d="M3 6h7l2 2h9v11H3z"/>',
    trash: '<path d="M3 6h18M8 6V4h8v2M6 6l1 15h10l1-15M10 10v7M14 10v7"/>',
    download: '<path d="M12 3v12M7 10l5 5 5-5M4 21h16"/>',
    upload: '<path d="M12 21V9M7 14l5-5 5 5M4 3h16"/>',
    api: '<path d="M4 7h16v10H4z"/><path d="M8 12h.01M12 12h.01M16 12h.01"/>',
    chart: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
    upgrade: '<path d="M21 12a9 9 0 1 1-2.64-6.36M21 3v6h-6"/>',
    help: '<circle cx="12" cy="12" r="9"/><path d="M9.5 9a2.7 2.7 0 1 1 4.5 2c-.9.7-2 1.2-2 2.5M12 17h.01"/>',
    exit: '<path d="M10 17l5-5-5-5M15 12H3M15 3h6v18h-6"/>'
  };

  var layer = null;
  var input = null;
  var listEl = null;
  var titleEl = null;
  var countEl = null;
  var lastFocus = null;
  var activeIndex = -1;
  var currentResults = [];
  var hitTimer = 0;
  var isOpen = false;

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c];
    });
  }

  function norm(s) {
    return String(s == null ? '' : s).toLowerCase().replace(/\s+/g, '');
  }

  function terms(q) {
    return String(q == null ? '' : q).toLowerCase().trim().split(/\s+/).filter(Boolean);
  }

  function isMobile() {
    return window.innerWidth <= 759;
  }

  function itemFields(item) {
    return [item.name].concat(item.aliases || [], [item.py || '']).concat(item.path || []).map(norm);
  }

  function score(item, q) {
    var raw = String(q || '').trim();
    if (!raw) return 0;
    var nq = norm(raw);
    var fs = itemFields(item);
    var best = 0;
    if (!nq) return 0;
    if (fs.some(function (v) { return v === nq; })) best = 100;
    else if (fs.some(function (v) { return v.indexOf(nq) === 0; })) best = 80;
    else if (fs.some(function (v) { return v.indexOf(nq) >= 0; })) best = 60;

    var pyTokens = String(item.py || '').toLowerCase().split(/\s+/).filter(Boolean);
    if (pyTokens.some(function (v) { return v === nq; })) best = Math.max(best, 95);
    else if (pyTokens.some(function (v) { return v.indexOf(nq) === 0; })) best = Math.max(best, 75);

    var parts = terms(raw);
    if (parts.length > 1 && parts.every(function (part) {
      var p = norm(part);
      return fs.some(function (v) { return v.indexOf(p) >= 0; });
    })) best = Math.max(best, 50);

    if (best === 0 && /^[a-z0-9]+$/.test(nq) && norm(item.py || '').indexOf(nq) >= 0) best = 45;
    return best > 0 ? best + (Number(item.weight) || 0) : 0;
  }

  function search(q) {
    return ITEMS.map(function (item) {
      return {item: item, score: score(item, q)};
    }).filter(function (row) {
      return row.score > 0;
    }).sort(function (a, b) {
      return b.score - a.score || a.item.path.length - b.item.path.length;
    }).slice(0, 40).map(function (row) { return row.item; });
  }

  function readRecent() {
    try {
      var raw = JSON.parse(localStorage.getItem(RECENT_KEY) || '[]');
      return Array.isArray(raw) ? raw.filter(function (key) { return typeof key === 'string'; }).slice(0, MAX_RECENT) : [];
    } catch (e) {
      return [];
    }
  }

  function writeRecent(keys) {
    try { localStorage.setItem(RECENT_KEY, JSON.stringify(keys.slice(0, MAX_RECENT))); } catch (e) {}
  }

  function remember(item) {
    var keys = readRecent().filter(function (key) { return key !== item.key; });
    keys.unshift(item.key);
    writeRecent(keys);
  }

  function recentItems() {
    var byKey = {};
    ITEMS.forEach(function (item) { byKey[item.key] = item; });
    return readRecent().map(function (key) { return byKey[key]; }).filter(Boolean);
  }

  function mount() {
    if (layer) return;
    layer = document.createElement('div');
    layer.className = 'fs-layer';
    layer.id = 'featureSearchLayer';
    layer.setAttribute('role', 'dialog');
    layer.setAttribute('aria-modal', 'true');
    layer.setAttribute('aria-label', '搜索全部功能');
    layer.setAttribute('aria-hidden', 'true');
    layer.innerHTML =
      '<div class="fs-top"><div class="fs-bar">' +
        '<label class="fs-field"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="m16.5 16.5 4 4"/></svg>' +
          '<input id="featureSearchInput" type="search" inputmode="search" enterkeyhint="search" autocomplete="off" autocorrect="off" autocapitalize="none" spellcheck="false" placeholder="搜索功能、设置或页面" aria-label="搜索全部功能">' +
        '</label>' +
        '<button class="fs-cancel" id="featureSearchCancel" type="button">取消</button>' +
      '</div></div>' +
      '<div class="fs-body"><div class="fs-scroll"><div class="fs-section-head"><span id="featureSearchTitle">最近使用</span><span class="fs-count" id="featureSearchCount"></span></div>' +
        '<div class="fs-list" id="featureSearchList" role="listbox" aria-label="功能搜索结果"></div>' +
        '<div class="fs-kbd"><kbd>↑</kbd><kbd>↓</kbd> 选择 <kbd>Enter</kbd> 打开 <kbd>Esc</kbd> 关闭</div>' +
      '</div></div>';
    document.body.appendChild(layer);
    input = layer.querySelector('#featureSearchInput');
    listEl = layer.querySelector('#featureSearchList');
    titleEl = layer.querySelector('#featureSearchTitle');
    countEl = layer.querySelector('#featureSearchCount');

    layer.querySelector('#featureSearchCancel').addEventListener('click', close);
    input.addEventListener('input', function () { render(input.value); });
    input.addEventListener('keydown', onInputKey);
    layer.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') { e.preventDefault(); close(); }
    });
  }

  function onInputKey(e) {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      select(Math.min(activeIndex + 1, currentResults.length - 1), true);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      select(Math.max(activeIndex - 1, 0), true);
    } else if (e.key === 'Enter') {
      if (!currentResults.length) return;
      e.preventDefault();
      go(currentResults[activeIndex < 0 ? 0 : activeIndex]);
    } else if (e.key === 'Escape') {
      e.preventDefault();
      close();
    }
  }

  function select(index, scroll) {
    var nodes = listEl.querySelectorAll('.fs-item');
    if (!nodes.length) { activeIndex = -1; return; }
    activeIndex = Math.max(0, Math.min(index, nodes.length - 1));
    nodes.forEach(function (node, i) {
      node.classList.toggle('sel', i === activeIndex);
      node.setAttribute('aria-selected', i === activeIndex ? 'true' : 'false');
    });
    if (scroll && nodes[activeIndex]) nodes[activeIndex].scrollIntoView({block: 'nearest'});
  }

  function section(title, countText) {
    titleEl.textContent = title;
    countEl.textContent = countText || '';
  }

  function renderEmpty(title, sub) {
    section('搜索结果', '');
    listEl.innerHTML = '<div class="fs-empty"><span class="fs-empty-ico"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="m16.5 16.5 4 4M8.5 11h5"/></svg></span><b>' + esc(title) + '</b><span>' + esc(sub) + '</span></div>';
    activeIndex = -1;
    currentResults = [];
  }

  function renderList(items, title, countText) {
    section(title, countText);
    listEl.innerHTML = '';
    currentResults = items;
    activeIndex = items.length ? 0 : -1;
    items.forEach(function (item, index) {
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'fs-item' + (index === 0 ? ' sel' : '');
      btn.setAttribute('role', 'option');
      btn.setAttribute('aria-selected', index === 0 ? 'true' : 'false');
      btn.innerHTML =
        '<span class="fs-ico"><svg viewBox="0 0 24 24" aria-hidden="true">' + (ICONS[item.icon] || ICONS.grid) + '</svg></span>' +
        '<span class="fs-copy"><b>' + esc(item.name) + '</b><small>' + esc((item.path || []).join(' › ')) + '</small></span>' +
        (item.locked ? '<span class="fs-lock">需解锁</span>' : '') +
        '<svg class="fs-arrow" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg>';
      btn.addEventListener('click', function () { go(item); });
      btn.addEventListener('mouseenter', function () { select(index, false); });
      listEl.appendChild(btn);
    });
  }

  function render(q) {
    var query = String(q || '').trim();
    if (!query) {
      var recent = recentItems();
      if (!recent.length) {
        section('最近使用', '');
        listEl.innerHTML = '<div class="fs-empty"><span class="fs-empty-ico"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg></span><b>暂无最近使用</b><span>搜过的功能会出现在这里。试试“签到”“观看保号”或“swap”。</span></div>';
        currentResults = [];
        activeIndex = -1;
        return;
      }
      renderList(recent, '最近使用', recent.length + '/' + MAX_RECENT);
      return;
    }

    var results = search(query);
    if (!results.length) {
      renderEmpty('没有找到相关功能', '换个中文、英文或拼音首字母试试，例如 qd、bh、swap。');
      return;
    }
    renderList(results, '搜索结果', results.length + ' 项');
  }

  function open() {
    mount();
    if (isOpen) return;
    lastFocus = document.activeElement;
    isOpen = true;
    document.documentElement.classList.add('fs-open');
    layer.classList.add('on');
    layer.setAttribute('aria-hidden', 'false');
    input.value = '';
    render('');
    setTimeout(function () {
      try { input.focus({preventScroll: true}); } catch (e) { input.focus(); }
    }, 30);
  }

  function close() {
    if (!isOpen) return;
    isOpen = false;
    clearTimeout(hitTimer);
    layer.classList.remove('on');
    layer.setAttribute('aria-hidden', 'true');
    document.documentElement.classList.remove('fs-open');
    if (lastFocus && typeof lastFocus.focus === 'function') {
      setTimeout(function () {
        try { lastFocus.focus({preventScroll: true}); } catch (e) { lastFocus.focus(); }
      }, 20);
    }
  }

  function go(item) {
    if (!item) return;
    remember(item);
    close();
    setTimeout(function () { locate(item); }, 40);
  }

  function findSettingsRow(target) {
    var rows = document.querySelectorAll('#tab-settings [data-mset-target]');
    for (var i = 0; i < rows.length; i++) {
      var list = String(rows[i].getAttribute('data-mset-target') || '').split(',');
      for (var j = 0; j < list.length; j++) {
        if (list[j].trim() === target) return rows[i];
      }
    }
    return null;
  }

  function nodeFor(selector) {
    if (!selector) return null;
    try {
      return /^[A-Za-z_][\w-]*$/.test(selector)
        ? document.getElementById(selector)
        : document.querySelector(selector);
    } catch (e) { return null; }
  }

  function isVisible(el) {
    return !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  }

  function resolveTarget(item) {
    var selector = item.autoTarget || item.target;
    if (!selector) return null;
    // 锁定功能优先落到解锁卡片；解锁后再回到真正的功能位置。
    if (item.locked && item.lockTarget) {
      var lock = nodeFor(item.lockTarget);
      if (isVisible(lock)) return lock;
    }
    var el = nodeFor(selector);
    if (!el && item.settingsGroup) el = document.getElementById(item.settingsGroup);
    return el;
  }

  function openFolds(el) {
    var node = el;
    while (node && node !== document.body) {
      if (node.tagName === 'DETAILS') node.open = true;
      if (node.classList && node.classList.contains('fold') && !node.classList.contains('open')) {
        var head = node.querySelector(':scope > .fold-h');
        if (head) {
          if (typeof window.foldToggle === 'function') window.foldToggle(head);
          else head.click();
        }
      }
      node = node.parentElement;
    }
  }

  function locate(item) {
    if (item.tab && typeof window.goTab === 'function') window.goTab(item.tab);

    requestAnimationFrame(function () {
      requestAnimationFrame(function () {
        if (isMobile()) {
          if (item.settingsGroup) {
            var row = findSettingsRow(item.settingsGroup);
            if (row) row.click();
          }
          if (item.tab === 'autos' && item.mobileAuto !== false) {
            if (item.autoCat && typeof window.mAutoShowSub === 'function') window.mAutoShowSub(item.autoCat);
            if (typeof window.mAutoOpenCard === 'function') {
              window.mAutoOpenCard(item.autoTarget || item.target, item.name, item.autoCat || '');
            }
          }
        }

        if (item.aiTool && typeof window.switchAITool === 'function') window.switchAITool(item.aiTool);
        if (item.open && typeof window[item.open] === 'function') {
          try { window[item.open](item.openArg); } catch (e) {}
        }

        setTimeout(function () {
          var target = resolveTarget(item);
          if (!target) return;
          openFolds(target);
          setTimeout(function () {
            target = resolveTarget(item) || target;
            try {
              var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
              target.scrollIntoView({behavior: reduce ? 'auto' : 'smooth', block: 'center', inline: 'nearest'});
            } catch (e) { target.scrollIntoView(); }
            target.classList.remove('fs-hit');
            void target.offsetWidth;
            target.classList.add('fs-hit');
            clearTimeout(hitTimer);
            hitTimer = setTimeout(function () { target.classList.remove('fs-hit'); }, HIT_MS);
          }, 60);
        }, 90);
      });
    });
  }

  document.addEventListener('keydown', function (e) {
    if ((e.ctrlKey || e.metaKey) && String(e.key || '').toLowerCase() === 'k') {
      e.preventDefault();
      if (isOpen) close(); else open();
    }
  });

  window.openFeatureSearch = open;
  window.FeatureSearch = {
    open: open,
    close: close,
    items: ITEMS,
    search: search,
    recent: readRecent
  };
})();
