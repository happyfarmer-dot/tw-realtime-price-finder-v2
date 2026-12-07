(() => {
  'use strict';

  const DEFAULT_PINS = ['無糖豆漿', '衛生紙', '雞胸肉', '魚油', '鮮奶', '氣泡水'];
  const STORAGE_PINS = 'tw_price_finder_pins_v2';
  const STORAGE_RECENT = 'tw_price_finder_recent_v2';
  const STORAGE_THEME = 'tw_price_finder_theme_v2';
  const STORAGE_API_BASE = 'tw_price_finder_api_base_v1';

  const PAGE_SIZE = 48;

  const state = {
    query: '',
    loading: false,
    hasSearched: false,
    cached: false,
    elapsedMs: null,
    sortMode: 'unit', // unit | total | relevance
    channelType: 'all', // all | hypermarket | ecommerce
    onlyInStock: false,
    onlyParsed: false,
    selectedStores: new Set(), // empty = all stores
    includeText: '',
    excludeText: '',
    minPrice: '',
    maxPrice: '',
    visibleLimit: PAGE_SIZE,

    stores: [],
    allItems: [],
    seenKeys: new Set(),
    historyPoints: [],
    pinnedKeywords: [],
    recentKeywords: [],
    activeEventSource: null,
    renderTimer: null,
    apiBase: '',
    isStaticHost: window.location.protocol === 'file:' || window.location.hostname.endsWith('.github.io'),
  };

  // DOM helpers
  const $ = (id) => document.getElementById(id);
  const esc = (s) =>
    String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');

  const formatMoney = (v) =>
    v === null || v === undefined ? '—' : Number(v).toLocaleString('zh-TW', { maximumFractionDigits: 0 });

  const formatUnitPrice = (v) => {
    if (v === null || v === undefined) return '—';
    const num = Number(v);
    if (num < 1) return num.toFixed(3).replace(/0+$/, '').replace(/\.$/, '');
    return num.toFixed(2);
  };

  const apiUrl = (path) => (state.apiBase ? state.apiBase.replace(/\/+$/, '') : '') + path;

  // ---------- Initialization ----------
  function init() {
    // Theme
    const savedTheme = localStorage.getItem(STORAGE_THEME);
    const preferDark = savedTheme === 'dark' || (!savedTheme && window.matchMedia('(prefers-color-scheme: dark)').matches);
    applyTheme(preferDark ? 'dark' : 'light');

    const DEFAULT_STATIC_API = 'https://tw-realtime-price-finder-fi2n.onrender.com';
    // API Base
    const urlParams = new URLSearchParams(window.location.search);
    const paramApi = (urlParams.get('api') || '').trim().replace(/\/+$/, '');
    if (paramApi) {
      state.apiBase = /^https?:\/\//i.test(paramApi) ? paramApi : `https://${paramApi}`;
      localStorage.setItem(STORAGE_API_BASE, state.apiBase);
    } else {
      const saved = (localStorage.getItem(STORAGE_API_BASE) || '').trim().replace(/\/+$/, '');
      state.apiBase = saved || (state.isStaticHost ? DEFAULT_STATIC_API : '');
    }
    state.apiMode =
      localStorage.getItem('tw_price_finder_api_mode_v1') ||
      (/\.workers\.dev$/i.test(state.apiBase) ? 'proxy' : 'backend');
    $('inputApiBase').value = state.apiBase;

    // Pinned & Recent
    try {
      const pins = JSON.parse(localStorage.getItem(STORAGE_PINS) || 'null');
      state.pinnedKeywords = Array.isArray(pins) && pins.length ? pins : DEFAULT_PINS.slice();
    } catch {
      state.pinnedKeywords = DEFAULT_PINS.slice();
    }
    try {
      const rec = JSON.parse(localStorage.getItem(STORAGE_RECENT) || '[]');
      state.recentKeywords = Array.isArray(rec) ? rec : [];
    } catch {
      state.recentKeywords = [];
    }

    bindEvents();
    renderWelcomeTags();
    renderPopover();
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute('data-theme', theme);
    $('iconMoon').classList.toggle('hidden', theme === 'dark');
    $('iconSun').classList.toggle('hidden', theme !== 'dark');
    localStorage.setItem(STORAGE_THEME, theme);
  }

  // ---------- Event Binding ----------
  function bindEvents() {
    $('btnTheme').addEventListener('click', () => {
      const cur = document.documentElement.getAttribute('data-theme');
      applyTheme(cur === 'dark' ? 'light' : 'dark');
    });

    const input = $('searchInput');
    const popover = $('searchPopover');

    input.addEventListener('focus', () => {
      renderPopover();
      popover.classList.remove('hidden');
    });

    input.addEventListener('input', () => {
      state.query = input.value;
      $('btnClear').classList.toggle('hidden', !state.query.length);
      renderPopover();
    });

    document.addEventListener('click', (e) => {
      if (!e.target.closest('.search-section')) {
        popover.classList.add('hidden');
      }
    });

    $('btnClear').addEventListener('click', () => {
      input.value = '';
      state.query = '';
      $('btnClear').classList.add('hidden');
      input.focus();
    });

    $('searchForm').addEventListener('submit', (e) => {
      e.preventDefault();
      popover.classList.add('hidden');
      runSearch(false);
    });

    $('btnRefresh').addEventListener('click', () => {
      popover.classList.add('hidden');
      runSearch(true);
    });

    $('btnCloseError').addEventListener('click', () => {
      $('errorBanner').classList.add('hidden');
    });

    // Channel type toggle (全部 / 實體賣場 / 線上通路)
    document.querySelectorAll('.channel-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.channelType = btn.dataset.channel;
        state.selectedStores.clear();
        document.querySelectorAll('.channel-btn').forEach((b) => b.classList.toggle('active', b === btn));
        state.visibleLimit = PAGE_SIZE;
        renderStoreStrip();
        renderResults();
      });
    });

    // Sort buttons
    document.querySelectorAll('.segment-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.sortMode = btn.dataset.sort;
        document.querySelectorAll('.segment-btn').forEach((b) => b.classList.toggle('active', b === btn));
        state.visibleLimit = PAGE_SIZE;
        renderResults();
      });
    });

    $('chkInStock').addEventListener('change', (e) => {
      state.onlyInStock = e.target.checked;
      state.visibleLimit = PAGE_SIZE;
      renderResults();
    });

    $('chkOnlyParsed').addEventListener('change', (e) => {
      state.onlyParsed = e.target.checked;
      state.visibleLimit = PAGE_SIZE;
      renderResults();
    });

    // Drawers
    $('btnAdvFilter').addEventListener('click', () => openDrawer('filterDrawer'));
    $('btnHistory').addEventListener('click', () => {
      renderHistoryDrawer();
      openDrawer('historyDrawer');
    });
    $('btnSettings').addEventListener('click', () => openDrawer('settingsDrawer'));

    document.querySelectorAll('[data-close-drawer]').forEach((btn) => {
      btn.addEventListener('click', () => closeDrawer(btn.dataset.closeDrawer));
    });
    document.querySelectorAll('.drawer-backdrop').forEach((bd) => {
      bd.addEventListener('click', (e) => {
        if (e.target === bd) closeDrawer(bd.id);
      });
    });

    $('btnApplyAdv').addEventListener('click', () => {
      state.includeText = $('inputInclude').value.trim();
      state.excludeText = $('inputExclude').value.trim();
      state.minPrice = $('inputMinPrice').value.trim();
      state.maxPrice = $('inputMaxPrice').value.trim();
      state.visibleLimit = PAGE_SIZE;
      updateAdvFilterBadge();
      closeDrawer('filterDrawer');
      renderResults();
    });

    $('btnResetAdv').addEventListener('click', () => {
      resetAdvFilters();
      closeDrawer('filterDrawer');
      renderResults();
    });

    $('btnResetAllFilters').addEventListener('click', () => {
      state.selectedStores.clear();
      state.onlyInStock = false;
      state.onlyParsed = false;
      $('chkInStock').checked = false;
      $('chkOnlyParsed').checked = false;
      resetAdvFilters();
      renderStoreStrip();
      renderResults();
    });

    $('btnLoadMore').addEventListener('click', () => {
      state.visibleLimit += PAGE_SIZE;
      renderResults();
    });

    // API Settings
    $('btnSaveApi').addEventListener('click', testAndSaveApiBase);
    $('btnClearApi').addEventListener('click', () => {
      state.apiBase = '';
      $('inputApiBase').value = '';
      localStorage.removeItem(STORAGE_API_BASE);
      $('apiStatusMsg').textContent = '已恢復使用同網域後端位址';
    });
  }

  function openDrawer(id) {
    $(id).classList.remove('hidden');
  }

  function closeDrawer(id) {
    $(id).classList.add('hidden');
  }

  function resetAdvFilters() {
    state.includeText = '';
    state.excludeText = '';
    state.minPrice = '';
    state.maxPrice = '';
    $('inputInclude').value = '';
    $('inputExclude').value = '';
    $('inputMinPrice').value = '';
    $('inputMaxPrice').value = '';
    updateAdvFilterBadge();
  }

  function updateAdvFilterBadge() {
    let count = 0;
    if (state.includeText) count++;
    if (state.excludeText) count++;
    if (state.minPrice || state.maxPrice) count++;
    $('btnAdvFilter').classList.toggle('has-badge', count > 0);
    $('advFilterLabel').textContent = count > 0 ? `進階篩選 (${count})` : '進階篩選';
  }

  async function testAndSaveApiBase() {
    let candidate = $('inputApiBase').value.trim().replace(/\/+$/, '');
    if (!candidate) {
      state.apiBase = '';
      localStorage.removeItem(STORAGE_API_BASE);
      $('apiStatusMsg').textContent = '已恢復同網域連線';
      return;
    }
    if (!/^https?:\/\//i.test(candidate)) candidate = `https://${candidate}`;
    $('apiStatusMsg').textContent = '測試連線中...';
    try {
      const res = await fetch(`${candidate}/api/health`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const info = await res.json().catch(() => ({}));
      state.apiBase = candidate;
      state.apiMode = info.mode === 'proxy' || /\.workers\.dev$/i.test(candidate) ? 'proxy' : 'backend';
      $('inputApiBase').value = candidate;
      localStorage.setItem(STORAGE_API_BASE, candidate);
      localStorage.setItem('tw_price_finder_api_mode_v1', state.apiMode);
      $('apiStatusMsg').textContent = state.apiMode === 'proxy'
        ? 'Cloudflare Worker 代理連線成功，已儲存！'
        : '後端服務連線成功，已儲存！';
      setTimeout(() => closeDrawer('settingsDrawer'), 600);
    } catch {
      $('apiStatusMsg').textContent = `無法連線至 ${candidate}/api/health，請確認服務已啟動。`;
    }
  }

  // ---------- Popover & Quick Tags ----------
  function renderWelcomeTags() {
    const wrap = $('welcomeQuickTags');
    wrap.innerHTML = state.pinnedKeywords
      .map((kw) => `<button type="button" class="chip" data-quick="${esc(kw)}">${esc(kw)}</button>`)
      .join('');
    wrap.querySelectorAll('[data-quick]').forEach((btn) => {
      btn.addEventListener('click', () => quickSearch(btn.dataset.quick));
    });
  }

  function renderPopover() {
    const pinnedEl = $('pinnedList');
    const q = $('searchInput').value.trim();

    let html = state.pinnedKeywords
      .map(
        (kw) => `
        <span class="chip">
          <span data-quick="${esc(kw)}">${esc(kw)}</span>
          <button type="button" class="chip-remove" data-unpin="${esc(kw)}" aria-label="移除">×</button>
        </span>`
      )
      .join('');

    if (q && !state.pinnedKeywords.includes(q)) {
      html += `<button type="button" class="chip chip-add" data-pin="${esc(q)}">+ 加入「${esc(q)}」</button>`;
    }
    pinnedEl.innerHTML = html;

    pinnedEl.querySelectorAll('[data-quick]').forEach((el) => {
      el.addEventListener('click', () => quickSearch(el.dataset.quick));
    });
    pinnedEl.querySelectorAll('[data-unpin]').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        state.pinnedKeywords = state.pinnedKeywords.filter((k) => k !== btn.dataset.unpin);
        localStorage.setItem(STORAGE_PINS, JSON.stringify(state.pinnedKeywords));
        renderPopover();
        renderWelcomeTags();
      });
    });
    pinnedEl.querySelectorAll('[data-pin]').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        state.pinnedKeywords.unshift(btn.dataset.pin);
        state.pinnedKeywords = state.pinnedKeywords.slice(0, 12);
        localStorage.setItem(STORAGE_PINS, JSON.stringify(state.pinnedKeywords));
        renderPopover();
        renderWelcomeTags();
      });
    });

    const recentGroup = $('recentGroup');
    const recentEl = $('recentList');
    if (state.recentKeywords.length > 0) {
      recentGroup.classList.remove('hidden');
      recentEl.innerHTML = state.recentKeywords
        .slice(0, 8)
        .map((kw) => `<button type="button" class="chip" data-quick="${esc(kw)}">${esc(kw)}</button>`)
        .join('');
      recentEl.querySelectorAll('[data-quick]').forEach((btn) => {
        btn.addEventListener('click', () => quickSearch(btn.dataset.quick));
      });
    } else {
      recentGroup.classList.add('hidden');
    }
  }

  function saveRecent(kw) {
    state.recentKeywords = [kw, ...state.recentKeywords.filter((k) => k !== kw)].slice(0, 10);
    localStorage.setItem(STORAGE_RECENT, JSON.stringify(state.recentKeywords));
  }

  function quickSearch(kw) {
    $('searchInput').value = kw;
    state.query = kw;
    $('btnClear').classList.remove('hidden');
    $('searchPopover').classList.add('hidden');
    runSearch(false);
  }

  // ---------- Live Streaming Search ----------
  function showError(msg) {
    $('errorText').textContent = msg;
    $('errorBanner').classList.remove('hidden');
  }

  function setLoadingUI(isLoading) {
    state.loading = isLoading;
    $('btnSearch').disabled = isLoading;
    $('btnRefresh').disabled = isLoading;
    $('searchSpinner').classList.toggle('hidden', !isLoading);
    $('searchBtnText').textContent = isLoading ? '比價中' : '比價';
    $('btnRefresh').classList.toggle('hidden', !state.hasSearched);
  }

  function scheduleRender() {
    if (state.renderTimer) return;
    state.renderTimer = setTimeout(() => {
      state.renderTimer = null;
      renderStoreStrip();
      renderResults();
    }, 100);
  }

  function mergeItems(batch) {
    let added = 0;
    for (const it of batch) {
      const key = `${it.store_id}:${it.id}:${Math.round(it.price)}`;
      if (state.seenKeys.has(key)) continue;
      state.seenKeys.add(key);
      state.allItems.push(it);
      added++;
    }
    return added;
  }

  function runSearch(forceRefresh = false) {
    const q = $('searchInput').value.trim();
    if (!q) return;

    $('errorBanner').classList.add('hidden');
    saveRecent(q);

    if (state.activeEventSource) {
      state.activeEventSource.close();
      state.activeEventSource = null;
    }

    state.hasSearched = true;
    state.cached = false;
    state.elapsedMs = null;
    state.stores = [];
    state.allItems = [];
    state.seenKeys = new Set();
    state.selectedStores.clear();
    state.visibleLimit = PAGE_SIZE;

    setLoadingUI(true);
    $('welcomeState').classList.add('hidden');
    $('storeStripWrap').classList.remove('hidden');
    $('toolbar').classList.remove('hidden');
    $('bestBanner').classList.add('hidden');
    $('noResultsState').classList.add('hidden');
    $('productGrid').classList.remove('hidden');
    $('productGrid').innerHTML = '';
    $('loadMoreWrap').classList.add('hidden');
    $('headerStatusPill').classList.add('hidden');

    // Pure GitHub Pages or Cloudflare Worker Proxy Mode -> use browser-native engine
    const useBrowserEngine =
      window.BrowserPriceEngine &&
      ((state.isStaticHost && !state.apiBase) || (state.apiBase && state.apiMode === 'proxy'));
    if (useBrowserEngine) {
      window.BrowserPriceEngine.search(q, {
        forceRefresh,
        proxyBase: state.apiMode === 'proxy' ? state.apiBase : '',
        onStoreStatus: (st) => {
          const idx = state.stores.findIndex((s) => s.store_id === st.store_id);
          if (idx >= 0) state.stores[idx] = st;
          else state.stores.push(st);
          scheduleRender();
        },
        onItemsBatch: (_storeId, batch) => {
          if (mergeItems(batch) > 0) scheduleRender();
        },
      })
        .then((data) => {
          state.allItems = data.items || [];
          state.seenKeys = new Set(state.allItems.map((it) => `${it.store_id}:${it.id}:${Math.round(it.price)}`));
          if (Array.isArray(data.stores) && data.stores.length) state.stores = data.stores;
          state.cached = !!data.cached;
          state.elapsedMs = data.elapsed_ms;
          state.historyPoints = window.BrowserPriceEngine.getLocalHistory(q);
          updateHeaderStatus();
          renderStoreStrip();
          renderResults();
        })
        .catch(() => {
          showError('瀏覽器端比價代理暫時忙碌，請稍後重試或於右上角設定自訂後端位址。');
        })
        .finally(() => {
          setLoadingUI(false);
        });
      return;
    }

    const params = new URLSearchParams({
      q,
      sort: state.sortMode,
      category: 'all',
      refresh: forceRefresh ? 'true' : 'false',
    });

    const es = new EventSource(apiUrl(`/api/search/stream?${params.toString()}`));
    state.activeEventSource = es;

    es.addEventListener('store_status', (evt) => {
      try {
        const st = JSON.parse(evt.data);
        const idx = state.stores.findIndex((s) => s.store_id === st.store_id);
        if (idx >= 0) state.stores[idx] = st;
        else state.stores.push(st);
        scheduleRender();
      } catch {}
    });

    es.addEventListener('items_batch', (evt) => {
      try {
        const payload = JSON.parse(evt.data);
        if (Array.isArray(payload.items) && payload.items.length) {
          if (mergeItems(payload.items) > 0) {
            scheduleRender();
          }
        }
      } catch {}
    });

    es.addEventListener('result', (evt) => {
      try {
        const data = JSON.parse(evt.data);
        if (Array.isArray(data.items)) {
          state.allItems = data.items;
          state.seenKeys = new Set(data.items.map((it) => `${it.store_id}:${it.id}:${Math.round(it.price)}`));
        }
        if (Array.isArray(data.stores) && data.stores.length) {
          state.stores = data.stores;
        }
        state.cached = !!data.cached;
        state.elapsedMs = data.elapsed_ms;
        updateHeaderStatus();
        renderStoreStrip();
        renderResults();
        fetchHistory(q);
      } catch {}
    });

    es.addEventListener('done', () => {
      setLoadingUI(false);
      es.close();
      state.activeEventSource = null;
      renderStoreStrip();
      renderResults();
    });

    es.onerror = async () => {
      es.close();
      state.activeEventSource = null;
      if (state.allItems.length === 0) {
        await fallbackRestSearch(q, forceRefresh);
      }
      setLoadingUI(false);
    };
  }

  async function fallbackRestSearch(q, forceRefresh) {
    try {
      const params = new URLSearchParams({
        q,
        sort: state.sortMode,
        category: 'all',
        refresh: forceRefresh ? 'true' : 'false',
      });
      const res = await fetch(apiUrl(`/api/search?${params.toString()}`));
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      state.allItems = data.items || [];
      state.stores = data.stores || [];
      state.cached = !!data.cached;
      state.elapsedMs = data.elapsed_ms;
      updateHeaderStatus();
      renderStoreStrip();
      renderResults();
      fetchHistory(q);
    } catch {
      showError('無法連線至比價後端服務，請確認服務是否已啟動。');
    }
  }

  function updateHeaderStatus() {
    const pill = $('headerStatusPill');
    if (state.elapsedMs === null) {
      pill.classList.add('hidden');
      return;
    }
    pill.textContent = `${state.cached ? '快取命中' : '即時串流'} · ${(state.elapsedMs / 1000).toFixed(2)}s`;
    pill.classList.remove('hidden');
  }

  // ---------- Filtering & Sorting ----------
  function dominantUnitSignature(items) {
    const counts = {};
    for (const it of items) {
      if (!it.unit_spec) continue;
      const key = it.unit_spec.unit_type === 'count' ? `count:${it.unit_spec.base_unit}` : it.unit_spec.unit_type;
      counts[key] = (counts[key] || 0) + 1;
    }
    let best = null;
    let max = 0;
    for (const [k, c] of Object.entries(counts)) {
      if (c > max) {
        max = c;
        best = k;
      }
    }
    return best;
  }

  function unitTier(it, domKey) {
    if (!it.unit_spec || it.unit_price === null || it.unit_price === undefined) return 2;
    const key = it.unit_spec.unit_type === 'count' ? `count:${it.unit_spec.base_unit}` : it.unit_spec.unit_type;
    return !domKey || key === domKey ? 0 : 1;
  }

  function getFilteredAndSortedItems() {
    let list = state.allItems.slice();

    if (state.channelType !== 'all') {
      list = list.filter((it) => it.store_category === state.channelType);
    }
    if (state.selectedStores.size > 0) {
      list = list.filter((it) => state.selectedStores.has(it.store_id));
    }
    if (state.onlyInStock) {
      list = list.filter((it) => it.in_stock);
    }
    if (state.onlyParsed) {
      list = list.filter((it) => it.unit_price !== null && it.unit_price !== undefined);
    }
    if (state.includeText) {
      const tokens = state.includeText.toLowerCase().split(/\s+/).filter(Boolean);
      list = list.filter((it) => {
        const t = it.title.toLowerCase();
        return tokens.every((tok) => t.includes(tok));
      });
    }
    if (state.excludeText) {
      const tokens = state.excludeText.toLowerCase().split(/\s+/).filter(Boolean);
      list = list.filter((it) => {
        const t = it.title.toLowerCase();
        return tokens.every((tok) => !t.includes(tok));
      });
    }
    const minP = state.minPrice !== '' ? Number(state.minPrice) : null;
    const maxP = state.maxPrice !== '' ? Number(state.maxPrice) : null;
    if (minP !== null && !Number.isNaN(minP)) {
      list = list.filter((it) => it.price >= minP);
    }
    if (maxP !== null && !Number.isNaN(maxP)) {
      list = list.filter((it) => it.price <= maxP);
    }

    if (state.sortMode === 'total') {
      list.sort((a, b) => {
        if (a.in_stock !== b.in_stock) return a.in_stock ? -1 : 1;
        if (a.price !== b.price) return a.price - b.price;
        return (a.unit_price ?? Infinity) - (b.unit_price ?? Infinity);
      });
    } else if (state.sortMode === 'relevance') {
      list.sort((a, b) => {
        if (a.in_stock !== b.in_stock) return a.in_stock ? -1 : 1;
        if ((b.relevance_score ?? 0) !== (a.relevance_score ?? 0)) {
          return (b.relevance_score ?? 0) - (a.relevance_score ?? 0);
        }
        return (a.unit_price ?? Infinity) - (b.unit_price ?? Infinity);
      });
    } else {
      const domKey = dominantUnitSignature(list);
      list.sort((a, b) => {
        if (a.in_stock !== b.in_stock) return a.in_stock ? -1 : 1;
        const ta = unitTier(a, domKey);
        const tb = unitTier(b, domKey);
        if (ta !== tb) return ta - tb;
        const ua = a.unit_price ?? Infinity;
        const ub = b.unit_price ?? Infinity;
        if (ua !== ub) return ua - ub;
        return a.price - b.price;
      });
    }

    return list;
  }

  // ---------- Rendering ----------
  function renderStoreStrip() {
    const strip = $('storeStrip');
    const visibleStores =
      state.channelType === 'all'
        ? state.stores
        : state.stores.filter((s) => s.store_category === state.channelType);

    const catItemsCount =
      state.channelType === 'all'
        ? state.allItems.length
        : state.allItems.filter((it) => it.store_category === state.channelType).length;

    const hintEl = $('channelHint');
    if (hintEl) {
      const labelMap = { all: '全台實體＋線上', hypermarket: '僅顯示實體賣場', ecommerce: '僅顯示線上電商' };
      hintEl.textContent = `${labelMap[state.channelType] || ''}（${visibleStores.length} 通路）`;
    }

    const allActive = state.selectedStores.size === 0;
    const allLabel = state.channelType === 'hypermarket' ? '全部實體' : state.channelType === 'ecommerce' ? '全部線上' : '全部';
    let html = `
      <button type="button" class="store-pill ${allActive ? 'active' : ''}" data-store="all">
        <span>${allLabel}</span>
        <span class="store-count tabular-nums">${catItemsCount}</span>
      </button>
    `;

    for (const st of visibleStores) {
      const active = state.selectedStores.has(st.store_id);
      let dotClass = 'blocked';
      if (st.status === 'pending') dotClass = 'pending';
      else if (st.status === 'success' && st.count > 0) dotClass = 'success';
      else if (st.status === 'fallback' && st.count > 0) dotClass = 'fallback';

      html += `
        <button type="button" class="store-pill ${active ? 'active' : ''}" data-store="${esc(st.store_id)}" title="${esc(st.message || st.source_label)}">
          <span class="store-dot ${dotClass}"></span>
          <span>${esc(st.store_name)}</span>
          <span class="store-count tabular-nums">${st.count}</span>
        </button>
      `;
    }

    strip.innerHTML = html;
    strip.querySelectorAll('.store-pill').forEach((btn) => {
      btn.addEventListener('click', () => {
        const sid = btn.dataset.store;
        if (sid === 'all') {
          state.selectedStores.clear();
        } else {
          if (state.selectedStores.has(sid)) state.selectedStores.delete(sid);
          else state.selectedStores.add(sid);
        }
        state.visibleLimit = PAGE_SIZE;
        renderStoreStrip();
        renderResults();
      });
    });
  }

  function renderResults() {
    const items = getFilteredAndSortedItems();
    const total = items.length;
    const doneStores = state.stores.filter((s) => s.status !== 'pending').length;

    $('resultMeta').textContent = state.loading
      ? `已載入 ${total} 件（${doneStores}/${state.stores.length || 7} 通路完成）`
      : `共 ${total} 件商品`;

    if (total === 0) {
      $('bestBanner').classList.add('hidden');
      $('productGrid').classList.add('hidden');
      $('loadMoreWrap').classList.add('hidden');
      $('noResultsState').classList.toggle('hidden', state.loading);
      return;
    }

    $('noResultsState').classList.add('hidden');
    $('productGrid').classList.remove('hidden');

    // Best unit deal
    const domKey = dominantUnitSignature(items);
    const best = items.find(
      (it) => it.in_stock && it.unit_price !== null && it.unit_price !== undefined && unitTier(it, domKey) === 0
    );

    const bestBanner = $('bestBanner');
    if (best) {
      const unitSuffix = (best.unit_label || '').replace('元', '');
      bestBanner.innerHTML = `
        <div class="best-banner-left">
          <span class="best-tag">此刻單位單價最划算</span>
          <h3 class="best-title">${esc(best.title)}</h3>
          <p class="best-sub">${esc(best.store_name)} · ${esc(best.unit_spec?.breakdown || '')} · ${esc(best.shipping_note || '')}</p>
        </div>
        <div class="best-banner-right">
          <div class="best-price-box tabular-nums">
            <div class="best-unit-price">$${formatUnitPrice(best.unit_price)}<span style="font-size:13px;font-weight:600;">${esc(unitSuffix)}</span></div>
            <div class="best-total-price">總售價 $${formatMoney(best.price)}</div>
          </div>
          <a href="${esc(best.url)}" target="_blank" rel="noopener noreferrer" class="btn-primary">前往賣場 ↗</a>
        </div>
      `;
      bestBanner.classList.remove('hidden');
    } else {
      bestBanner.classList.add('hidden');
    }

    // Progressive slice
    const slice = items.slice(0, state.visibleLimit);
    const grid = $('productGrid');
    grid.innerHTML = slice.map((it) => renderCard(it, best)).join('');

    // Load more
    const loadMoreWrap = $('loadMoreWrap');
    if (total > state.visibleLimit) {
      const remain = total - state.visibleLimit;
      $('btnLoadMore').textContent = `載入更多商品（還有 ${remain} 件）`;
      loadMoreWrap.classList.remove('hidden');
    } else {
      loadMoreWrap.classList.add('hidden');
    }
  }

  function renderCard(it, best) {
    const isBest = best && best.id === it.id && best.store_id === it.store_id && best.price === it.price;
    const isDirect = it.source_mode === 'live_direct';
    const hasUnit = it.unit_price !== null && it.unit_price !== undefined;
    const unitSuffix = (it.unit_label || '').replace('元', '');
    const isFreeShip = (it.shipping_note || '').includes('已達');

    const imgHtml = it.image_url
      ? `<img src="${esc(it.image_url)}" alt="${esc(it.title)}" loading="lazy" onerror="this.style.display='none'" />`
      : `<svg class="card-media-placeholder" width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.3">
           <path d="M21 16V8a2 2 0 00-1-1.73l-7-4a2 2 0 00-2 0l-7 4A2 2 0 003 8v8a2 2 0 001 1.73l7 4a2 2 0 002 0l7-4A2 2 0 0021 16z"/>
         </svg>`;

    return `
      <article class="product-card ${isBest ? 'is-best' : ''}">
        <div class="card-media">
          ${imgHtml}
          <div class="card-badges-top">
            <div class="badge-group">
              <span class="store-badge">${esc(it.store_name)}</span>
              <span class="source-tag ${isDirect ? 'direct' : 'agg'}">${isDirect ? '直連即時' : '聚合索引'}</span>
            </div>
            ${isBest ? '<span class="best-pill">最低單價</span>' : ''}
            ${!it.in_stock ? '<span class="oos-pill">暫無庫存</span>' : ''}
          </div>
        </div>

        <div class="card-body">
          <h3 class="card-title" title="${esc(it.title)}">${esc(it.title)}</h3>
          ${it.promo_text ? `<p class="card-promo">${esc(it.promo_text)}</p>` : ''}

          <div class="card-pricing tabular-nums">
            <div>
              <div class="price-total-label">總售價</div>
              <div class="price-total-row">
                <span class="price-total">$${formatMoney(it.price)}</span>
                ${it.original_price && it.original_price > it.price ? `<span class="price-orig">$${formatMoney(it.original_price)}</span>` : ''}
              </div>
            </div>
            <div class="price-unit-box">
              ${
                hasUnit
                  ? `<div class="price-unit-label">單位單價</div>
                     <div class="price-unit-val">$${formatUnitPrice(it.unit_price)}<span style="font-size:11px;font-weight:600;">${esc(unitSuffix)}</span></div>`
                  : `<div class="price-unit-none">未標註容量/入數</div>`
              }
            </div>
          </div>

          <div class="card-meta">
            ${it.unit_spec ? `<div class="meta-row"><span>規格：${esc(it.unit_spec.breakdown)}</span></div>` : ''}
            <div class="meta-row">
              <span class="meta-dot ${isFreeShip ? 'free' : ''}"></span>
              <span>${esc(it.shipping_note || '依各通路結帳運費為準')}</span>
            </div>
          </div>

          <a href="${esc(it.url)}" target="_blank" rel="noopener noreferrer" class="card-cta">
            <span>前往購買</span>
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2">
              <path d="M18 13v6a2 2 0 01-2 2H5a2 2 0 01-2-2V8a2 2 0 012-2h6" />
              <polyline points="15 3 21 3 21 9" />
              <line x1="10" y1="14" x2="21" y2="3" />
            </svg>
          </a>
        </div>
      </article>
    `;
  }

  // ---------- History Drawer ----------
  async function fetchHistory(q) {
    try {
      const res = await fetch(apiUrl(`/api/history?q=${encodeURIComponent(q)}&limit=20`));
      if (res.ok) {
        state.historyPoints = await res.json();
      }
    } catch {
      state.historyPoints = [];
    }
  }

  function renderHistoryDrawer() {
    const body = $('historyBody');
    const pts = state.historyPoints;
    if (!pts.length) {
      body.innerHTML = '<p style="font-size:13px;color:var(--text-secondary);">目前尚無歷史紀錄，請先搜尋商品。</p>';
      return;
    }

    let svgHtml = '';
    if (pts.length >= 2) {
      const vals = pts.map((p) => p.min_unit_price ?? p.min_price);
      const minV = Math.min(...vals);
      const maxV = Math.max(...vals);
      const span = maxV - minV || 1;
      const coords = pts.map((p, i) => {
        const v = p.min_unit_price ?? p.min_price;
        const x = (10 + (i / (pts.length - 1)) * 280).toFixed(1);
        const y = (76 - ((v - minV) / span) * 60).toFixed(1);
        return { x, y, p, v };
      });
      const poly = coords.map((c) => `${c.x},${c.y}`).join(' ');
      const circles = coords
        .map((c) => `<circle cx="${c.x}" cy="${c.y}" r="3.5" fill="var(--accent)"><title>${esc(c.p.recorded_at)} | ${esc(c.p.store_name)} | $${c.v}</title></circle>`)
        .join('');
      svgHtml = `
        <div style="padding:14px;border-radius:12px;background:var(--bg-subtle);border:1px solid var(--border);">
          <svg viewBox="0 0 300 90" style="width:100%;height:96px;overflow:visible;">
            <polyline fill="none" stroke="var(--accent)" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" points="${poly}" />
            ${circles}
          </svg>
        </div>
      `;
    }

    const listHtml = pts
      .slice()
      .reverse()
      .map((p) => {
        const unitStr = p.min_unit_price != null ? `$${formatUnitPrice(p.min_unit_price)}${(p.unit_label || '').replace('元', '')}` : '';
        return `
          <div style="padding:10px 0;border-bottom:1px solid var(--border);font-size:12.5px;">
            <div style="display:flex;justify-content:space-between;font-weight:600;">
              <span>${esc(p.store_name)}</span>
              <span class="tabular-nums" style="color:var(--accent);">${unitStr || '$' + formatMoney(p.min_price)}</span>
            </div>
            <div style="color:var(--text-secondary);margin-top:2px;">${esc(p.product_title)}</div>
            <div style="color:var(--text-muted);font-size:11px;margin-top:2px;">${esc(p.recorded_at)} · 總價 $${formatMoney(p.min_price)}</div>
          </div>
        `;
      })
      .join('');

    body.innerHTML = `${svgHtml}<div>${listHtml}</div>`;
  }

  init();
})();
