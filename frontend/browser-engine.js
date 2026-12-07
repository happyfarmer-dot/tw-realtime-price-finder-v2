/**
 * TW-RealTime-Price-Finder v2 — Browser-Native Price Engine (GitHub Pages Mode)
 * 純瀏覽器端規格解析、多組公開 CORS 代理備援與 7 通路併發即時串流引擎。
 */
(() => {
  'use strict';

  const CORS_PROXIES = [
    (url) => `https://corsproxy.io/?url=${encodeURIComponent(url)}`,
    (url) => `https://api.allorigins.win/raw?url=${encodeURIComponent(url)}`,
    (url) => `https://api.codetabs.com/v1/proxy?quest=${encodeURIComponent(url)}`,
  ];

  const CACHE_KEY_PREFIX = 'tw_pf_browser_cache_v1_';
  const HISTORY_KEY_PREFIX = 'tw_pf_browser_hist_v1_';
  const CACHE_TTL_MS = 15 * 60 * 1000;

  // ---------- Text & Unit Parser (Ported from unit_parser.py) ----------
  function normalizeText(text) {
    if (!text) return '';
    return String(text)
      .normalize('NFKC')
      .replace(/[×✕✖]/g, 'x')
      .replace(/＊/g, '*')
      .replace(/／/g, '/')
      .replace(/（/g, '(')
      .replace(/）/g, ')')
      .replace(/【/g, '[')
      .replace(/】/g, ']')
      .replace(/　/g, ' ')
      .replace(/臺/g, '台')
      .trim();
  }

  function extractPriceNumber(raw) {
    if (raw === null || raw === undefined) return null;
    if (typeof raw === 'number') return raw > 0 ? raw : null;
    const m = String(raw).replace(/,/g, '').match(/(\d+(?:\.\d+)?)/);
    if (!m) return null;
    const val = parseFloat(m[1]);
    return val > 0 ? val : null;
  }

  const IGNORE_CONTEXT_RE = /\d+(?:\.\d+)?\s*(?:%|％|層|H|h|小時|年|月|日|度|W|w|V|v|吋|cm|mm|MB|GB|TB|mg|MG|毫克)/g;
  const TOTAL_COUNT_RE = /(?:共|合計|總共)\s*(\d+)\s*(抽|張|顆|粒|錠|膠囊|包|入|罐|瓶|盒|袋|條|支|杯|碗|片|捲|串)/;
  const CHAIN_SPEC_RE = /(\d+(?:\.\d+)?)\s*(ml|mL|ML|毫升|c\.?c\.?|CC|公升|l|L|kg|KG|公斤|公克|克|g|G|抽|張|顆|粒|錠|膠囊|片|捲|包|入|罐|瓶|盒|條|支|杯|碗)((?:\s*(?:x|\*)\s*\d+\s*(?:抽|張|顆|粒|錠|包|入|罐|瓶|盒|袋|條|支|杯|碗|片|捲|串|箱|組)?)+)/gi;
  const SHEET_RE = /(\d+)\s*(抽|張)/;
  const VOL_RE = /(\d+(?:\.\d+)?)\s*(ml|mL|ML|毫升|c\.?c\.?|CC|公升|l|L)(?![a-zA-Z])/gi;
  const WT_RE = /(?<![a-zA-Z0-9])(\d+(?:\.\d+)?)\s*(kg|KG|公斤|公克|克|g|G)(?![a-zA-Z])/g;
  const COUNT_RE = /(\d+)\s*(顆|粒|錠|膠囊|包|入|罐|瓶|盒|袋|條|支|杯|碗|片|捲|串|箱|組|打)/g;
  const PARENS_MULT_RE = /(?:\(|\[|\/)?\s*(\d+)\s*(入|包|瓶|罐|盒|袋|串|箱|組|支|片|條|捲|顆|粒|錠)\s*(?:\/\s*(?:箱|組|袋|盒|串))?\s*(?:\)|\])?/g;

  function toMl(num, unit) {
    const u = unit.toLowerCase();
    return u === 'l' || u === '公升' ? num * 1000 : num;
  }

  function toG(num, unit) {
    const u = unit.toLowerCase();
    return u === 'kg' || u === '公斤' ? num * 1000 : num;
  }

  function fmtNum(n) {
    return Number.isInteger(n) ? String(n) : String(Number(n.toFixed(2)));
  }

  function buildSpecFromBase(baseNum, baseUnitRaw, mult, multDesc, price) {
    const u = baseUnitRaw.toLowerCase();
    if (['ml', '毫升', 'cc', 'c.c.', 'c.c', 'l', '公升'].includes(u)) {
      const baseMl = toMl(baseNum, baseUnitRaw);
      const totalMl = baseMl * mult;
      if (totalMl <= 0) return null;
      return {
        unit_type: 'volume',
        total_amount: totalMl,
        base_unit: 'ml',
        unit_label: '元/100ml',
        unit_price: Number((price / (totalMl / 100)).toFixed(2)),
        breakdown: `${fmtNum(baseMl)}ml × ${multDesc} = ${fmtNum(totalMl)}ml`,
      };
    }
    if (['g', '克', '公克', 'kg', '公斤'].includes(u)) {
      const baseG = toG(baseNum, baseUnitRaw);
      const totalG = baseG * mult;
      if (totalG <= 0) return null;
      return {
        unit_type: 'weight',
        total_amount: totalG,
        base_unit: 'g',
        unit_label: '元/100g',
        unit_price: Number((price / (totalG / 100)).toFixed(2)),
        breakdown: `${fmtNum(baseG)}g × ${multDesc} = ${fmtNum(totalG)}g`,
      };
    }
    const unit = baseUnitRaw === '膠囊' ? '顆' : baseUnitRaw;
    const totalCnt = Math.round(baseNum) * mult;
    if (totalCnt <= 0) return null;
    const rawUp = price / totalCnt;
    return {
      unit_type: 'count',
      total_amount: totalCnt,
      base_unit: unit,
      unit_label: `元/${unit}`,
      unit_price: Number(rawUp.toFixed(rawUp < 1 ? 4 : 2)),
      breakdown: `${Math.round(baseNum)}${unit} × ${multDesc} = ${totalCnt}${unit}`,
    };
  }

  function findPackMultiplier(cleaned, excludeStart, excludeEnd, totalHintNum) {
    if (totalHintNum && totalHintNum > 1) return totalHintNum;
    const after = cleaned.slice(excludeEnd);
    const direct = after.match(/^\s*(?:x|\*|\/)\s*(\d+)\b/);
    if (direct) {
      const v = parseInt(direct[1], 10);
      if (v > 1 && v <= 500) return v;
    }
    let mult = 1;
    const seen = new Set();
    PARENS_MULT_RE.lastIndex = 0;
    let m;
    while ((m = PARENS_MULT_RE.exec(cleaned)) !== null) {
      const s = m.index;
      const e = s + m[0].length;
      if (s < excludeEnd && e > excludeStart) continue;
      const val = parseInt(m[1], 10);
      const unit = m[2];
      if (val > 1 && val <= 200 && !seen.has(unit)) {
        if (seen.size > 0 && !['串', '箱', '組'].includes(unit)) continue;
        mult *= val;
        seen.add(unit);
        if (seen.size >= 2) break;
      }
    }
    return mult;
  }

  function parseUnitInfo(title, price, extraSpec = '') {
    if (!price || price <= 0) return null;
    return _parseTextSpec(title, price) || (extraSpec ? _parseTextSpec(extraSpec, price) : null);
  }

  function _parseTextSpec(rawText, price) {
    const text = normalizeText(rawText);
    if (!text) return null;
    const cleaned = text.replace(IGNORE_CONTEXT_RE, ' ');
    const hintM = cleaned.match(TOTAL_COUNT_RE);
    const hintNum = hintM ? parseInt(hintM[1], 10) : null;
    const hintUnit = hintM ? hintM[2] : null;

    // 1. Chain spec
    CHAIN_SPEC_RE.lastIndex = 0;
    const cm = CHAIN_SPEC_RE.exec(cleaned);
    if (cm) {
      const baseNum = parseFloat(cm[1]);
      const baseUnit = cm[2];
      const tails = cm[3];
      const mults = [];
      const tailRe = /(?:x|\*)\s*(\d+)\s*(抽|張|顆|粒|錠|包|入|罐|瓶|盒|袋|條|支|杯|碗|片|捲|串|箱|組)?/g;
      let tm;
      while ((tm = tailRe.exec(tails)) !== null) {
        const v = parseInt(tm[1], 10);
        if (v >= 1 && v <= 1000) mults.push([v, tm[2] || '入']);
      }
      if (mults.length && baseNum > 0) {
        let prod = 1;
        const labels = [];
        for (const [v, u] of mults) {
          prod *= v;
          labels.push(`${v}${u}`);
        }
        let effMult = prod;
        let effDesc = labels.join(' × ');
        if (hintNum && hintNum > 0 && (!['抽', '張'].includes(hintUnit) || !['抽', '張'].includes(baseUnit))) {
          if (hintNum !== prod && hintNum >= Math.max(...mults.map((x) => x[0]))) {
            effMult = hintNum;
            effDesc = `${hintNum}${hintUnit || '入'}`;
          }
        }
        const spec = buildSpecFromBase(baseNum, baseUnit, effMult, effDesc, price);
        if (spec) return spec;
      }
    }

    // 2. Sheets
    const sm = cleaned.match(SHEET_RE);
    if (sm) {
      const perPack = parseInt(sm[1], 10);
      const u = sm[2];
      if (perPack > 0) {
        const mult = findPackMultiplier(cleaned, sm.index, sm.index + sm[0].length, ['抽', '張'].includes(hintUnit) ? null : hintNum);
        const total = perPack * mult;
        return {
          unit_type: 'count',
          total_amount: total,
          base_unit: u,
          unit_label: `元/${u}`,
          unit_price: Number((price / total).toFixed(4)),
          breakdown: mult > 1 ? `${perPack}${u} × ${mult}包 = ${total}${u}` : `${total}${u}`,
        };
      }
    }

    // 3. Volume
    VOL_RE.lastIndex = 0;
    const vm = VOL_RE.exec(cleaned);
    if (vm && parseFloat(vm[1]) > 0) {
      const baseMl = toMl(parseFloat(vm[1]), vm[2]);
      const mult = findPackMultiplier(cleaned, vm.index, vm.index + vm[0].length, hintNum);
      const totalMl = baseMl * mult;
      return {
        unit_type: 'volume',
        total_amount: totalMl,
        base_unit: 'ml',
        unit_label: '元/100ml',
        unit_price: Number((price / (totalMl / 100)).toFixed(2)),
        breakdown: mult > 1 ? `${fmtNum(baseMl)}ml × ${mult}入 = ${fmtNum(totalMl)}ml` : `${fmtNum(totalMl)}ml`,
      };
    }

    // 4. Weight
    WT_RE.lastIndex = 0;
    const wm = WT_RE.exec(cleaned);
    if (wm && parseFloat(wm[1]) > 0) {
      const baseG = toG(parseFloat(wm[1]), wm[2]);
      const mult = findPackMultiplier(cleaned, wm.index, wm.index + wm[0].length, hintNum);
      const totalG = baseG * mult;
      return {
        unit_type: 'weight',
        total_amount: totalG,
        base_unit: 'g',
        unit_label: '元/100g',
        unit_price: Number((price / (totalG / 100)).toFixed(2)),
        breakdown: mult > 1 ? `${fmtNum(baseG)}g × ${mult}入 = ${fmtNum(totalG)}g` : `${fmtNum(totalG)}g`,
      };
    }

    // 5. Count
    if (hintNum && hintNum > 0) {
      const u = hintUnit === '膠囊' ? '顆' : (hintUnit || '入');
      return {
        unit_type: 'count',
        total_amount: hintNum,
        base_unit: u,
        unit_label: `元/${u}`,
        unit_price: Number((price / hintNum).toFixed(2)),
        breakdown: `${hintNum}${u}`,
      };
    }

    COUNT_RE.lastIndex = 0;
    const cm2 = COUNT_RE.exec(cleaned);
    if (cm2 && parseInt(cm2[1], 10) > 0) {
      const cnt = parseInt(cm2[1], 10);
      const u = cm2[2] === '膠囊' ? '顆' : cm2[2];
      return {
        unit_type: 'count',
        total_amount: cnt,
        base_unit: u,
        unit_label: `元/${u}`,
        unit_price: Number((price / cnt).toFixed(2)),
        breakdown: `${cnt}${u}`,
      };
    }

    return null;
  }

  function computeRelevanceScore(title, keyword) {
    const t = normalizeText(title).toLowerCase();
    const k = normalizeText(keyword).toLowerCase();
    if (!t || !k) return 0.25;
    const tokens = k.split(/\s+/).filter(Boolean);
    let hits = 0;
    for (const tok of tokens) {
      if (t.includes(tok)) hits++;
    }
    return Number((0.25 + 0.75 * (hits / tokens.length)).toFixed(3));
  }

  // ---------- Multi-Proxy Fetcher ----------
  async function fetchWithTimeout(url, timeoutMs = 5500) {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), timeoutMs);
    try {
      const res = await fetch(url, { signal: ctrl.signal });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return await res.text();
    } finally {
      clearTimeout(timer);
    }
  }

  let activeProxyBase = '';

  async function fetchViaProxy(targetUrl, timeoutMs = 6500) {
    // 1. 若使用者已設定專屬 Cloudflare Worker，優先走 Worker
    if (activeProxyBase) {
      const workerUrl = `${activeProxyBase.replace(/\/+$/, '')}/proxy?url=${encodeURIComponent(targetUrl)}`;
      return await fetchWithTimeout(workerUrl, timeoutMs);
    }

    // 2. 優先嘗試瀏覽器直連（搭配 Firefox CORS Everywhere / Allow CORS 插件即可免後端秒搜）
    try {
      const directText = await fetchWithTimeout(targetUrl, timeoutMs);
      if (directText && directText.length > 50) return directText;
    } catch {
      // 未開啟 CORS 插件時會被瀏覽器擋下，自動降級至公開代理
    }

    // 3. 最後備援：公開 CORS 代理
    let lastErr = null;
    for (const buildProxy of CORS_PROXIES) {
      try {
        const text = await fetchWithTimeout(buildProxy(targetUrl), timeoutMs);
        if (text && text.length > 50) return text;
      } catch (err) {
        lastErr = err;
      }
    }
    throw lastErr || new Error('CORS blocked and proxies unavailable');
  }

  // Shared Feebee & BigGo HTML cache per session (TTL 45s)
  const indexCache = new Map();
  const inflightMap = new Map();

  async function fetchFeebeePage(keyword, page = 1) {
    const key = `fb:${keyword}:${page}`;
    const cached = indexCache.get(key);
    if (cached && Date.now() - cached.ts < 45000) return cached.data;
    if (inflightMap.has(key)) return inflightMap.get(key);

    const p = (async () => {
      try {
        let url = `https://feebee.com.tw/s/${encodeURIComponent(keyword)}/`;
        if (page > 1) url += `?page=${page}`;
        const html = await fetchViaProxy(url, 6000);
        const doc = new DOMParser().parseFromString(html, 'text/html');
        const rows = [];
        doc.querySelectorAll('li.js-item-container').forEach((li) => {
          const title = (li.getAttribute('data-title') || '').trim();
          const price = extractPriceNumber(li.getAttribute('data-price'));
          const provider = (li.getAttribute('data-provider') || '').trim().toLowerCase();
          const store = (li.getAttribute('data-store') || '').trim();
          const rdUrl = (li.getAttribute('data-url') || '').trim();
          const id = (li.getAttribute('data-id') || '').trim() || `fb_${rows.length}`;
          const img = li.querySelector('img');
          let imgUrl = img ? (img.getAttribute('data-src') || img.getAttribute('src')) : null;
          if (imgUrl && imgUrl.startsWith('//')) imgUrl = 'https:' + imgUrl;
          if (title && price && rdUrl) {
            rows.push({ id, title, price, provider, store, url: rdUrl, image_url: imgUrl });
          }
        });
        if (rows.length) indexCache.set(key, { ts: Date.now(), data: rows });
        return rows;
      } catch {
        return [];
      } finally {
        inflightMap.delete(key);
      }
    })();

    inflightMap.set(key, p);
    return p;
  }

  async function fetchBiggoPage(query, page = 1) {
    const key = `bg:${query}:${page}`;
    const cached = indexCache.get(key);
    if (cached && Date.now() - cached.ts < 45000) return cached.data;
    if (inflightMap.has(key)) return inflightMap.get(key);

    const p = (async () => {
      try {
        let url = `https://biggo.com.tw/s/${encodeURIComponent(query)}/`;
        if (page > 1) url += `?p=${page}`;
        const html = await fetchViaProxy(url, 6000);
        const doc = new DOMParser().parseFromString(html, 'text/html');
        const rows = [];
        doc.querySelectorAll('[class*="ProductItemListPC_product-row"]').forEach((row, idx) => {
          const a = row.querySelector('[class*="product-title"] a');
          if (!a) return;
          const title = (a.getAttribute('title') || a.textContent || '').trim();
          const href = a.getAttribute('href') || '';
          let storeCode = '';
          let targetUrl = href.startsWith('/') ? `https://biggo.com.tw${href}` : href;
          try {
            const u = new URL(targetUrl);
            storeCode = u.searchParams.get('i') || '';
            const purl = u.searchParams.get('purl') || '';
            if (purl && /^https?:\/\//.test(purl)) targetUrl = purl;
          } catch {}
          const priceEl = row.querySelector('[class*="product-price"]');
          const price = extractPriceNumber(priceEl ? priceEl.textContent : '');
          const storeEl = row.querySelector('[class*="StoreName_store"]');
          const store = storeEl ? storeEl.textContent.trim() : '';
          const img = row.querySelector('[class*="product-img-wrap"] img');
          let imgUrl = img ? img.getAttribute('src') : null;
          if (imgUrl && imgUrl.startsWith('data:')) imgUrl = null;
          if (title && price && targetUrl) {
            rows.push({ id: `bg_${idx}_${Math.round(price)}`, title, price, store_code: storeCode, store, url: targetUrl, image_url: imgUrl });
          }
        });
        if (rows.length) indexCache.set(key, { ts: Date.now(), data: rows });
        return rows;
      } catch {
        return [];
      } finally {
        inflightMap.delete(key);
      }
    })();

    inflightMap.set(key, p);
    return p;
  }

  // ---------- 7 Store Browser Adapters ----------
  const STORES_META = [
    { id: 'pchome', name: 'PChome 24h', category: 'ecommerce', freeShip: 490 },
    { id: 'carrefour', name: '家樂福線上購物', category: 'hypermarket', freeShip: 800 },
    { id: 'momo', name: 'momo 購物網', category: 'ecommerce', freeShip: 490 },
    { id: 'amart', name: '愛買 / friDay', category: 'hypermarket', freeShip: 788 },
    { id: 'pxmart', name: '全聯 PXGo!', category: 'hypermarket', freeShip: 399 },
    { id: 'shopee', name: '蝦皮購物', category: 'ecommerce', freeShip: 299 },
    { id: 'rtmart', name: '大潤發 / 大全聯', category: 'hypermarket', freeShip: 800 },
  ];

  function shipNote(storeMeta, price) {
    if (price >= storeMeta.freeShip) return `已達 $${storeMeta.freeShip} 免運門檻`;
    return `未滿 $${storeMeta.freeShip} 免運（還差 $${Math.round(storeMeta.freeShip - price)}）`;
  }

  function makeItem(storeMeta, raw, keyword, sourceMode = 'aggregated_fallback') {
    const spec = parseUnitInfo(raw.title, raw.price, raw.extraSpec || '');
    return {
      id: `${storeMeta.id}_${raw.id}`,
      title: raw.title,
      price: raw.price,
      original_price: raw.original_price || null,
      store_id: storeMeta.id,
      store_name: storeMeta.name,
      store_category: storeMeta.category,
      source_mode: sourceMode,
      url: raw.url,
      image_url: raw.image_url || null,
      in_stock: raw.in_stock !== false,
      promo_text: raw.promo_text || (sourceMode === 'aggregated_fallback' ? '聚合索引' : null),
      shipping_note: shipNote(storeMeta, raw.price),
      free_shipping_threshold: storeMeta.freeShip,
      unit_spec: spec,
      unit_price: spec ? spec.unit_price : null,
      unit_label: spec ? spec.unit_label : null,
      relevance_score: computeRelevanceScore(raw.title, keyword),
    };
  }

  async function searchPchome(meta, keyword, emitBatch) {
    const items = [];
    const seen = new Set();
    await Promise.all(
      [1, 2, 3, 4].map(async (page) => {
        const apiUrl = `https://ecshweb.pchome.com.tw/search/v4.3/all/results?q=${encodeURIComponent(keyword)}&page=${page}&sort=sale/dc`;
        try {
          const text = await fetchViaProxy(apiUrl, 5500);
          const data = JSON.parse(text);
          const batch = [];
          for (const p of data.Prods || []) {
            const id = String(p.Id || '').trim();
            const title = String(p.Name || '').trim();
            const price = extractPriceNumber(p.Price);
            if (!id || !title || !price || seen.has(id)) continue;
            seen.add(id);
            const orig = extractPriceNumber(p.OriginPrice);
            const pic = p.PicB || p.PicS || '';
            batch.push(
              makeItem(
                meta,
                {
                  id,
                  title,
                  price,
                  original_price: orig && orig > price ? orig : null,
                  url: `https://24h.pchome.com.tw/prod/${id}`,
                  image_url: pic.startsWith('/') ? `https://cs-a.ecimg.tw${pic}` : (pic || null),
                  promo_text: p.isPChome === 1 ? '24h快速到貨' : null,
                },
                keyword,
                'live_direct'
              )
            );
          }
          if (batch.length) {
            items.push(...batch);
            emitBatch(batch, 'live_direct');
          }
        } catch {}
      })
    );
    return { items, mode: 'live_direct' };
  }

  async function searchViaAggregators(meta, keyword, matchFn, biggoQueries, feebeeQueries, emitBatch) {
    const items = [];
    const seen = new Set();

    const tasks = [];
    for (const [q, page] of feebeeQueries) {
      tasks.push(
        fetchFeebeePage(q, page).then((rows) => {
          const batch = [];
          for (const r of rows) {
            if (!matchFn(r)) continue;
            const k = `${r.title}_${Math.round(r.price)}`;
            if (seen.has(k)) continue;
            seen.add(k);
            batch.push(makeItem(meta, r, keyword, 'aggregated_fallback'));
          }
          if (batch.length) {
            items.push(...batch);
            emitBatch(batch, 'aggregated_fallback');
          }
        })
      );
    }
    for (const [q, page] of biggoQueries) {
      tasks.push(
        fetchBiggoPage(q, page).then((rows) => {
          const batch = [];
          for (const r of rows) {
            if (!matchFn(r)) continue;
            const k = `${r.title}_${Math.round(r.price)}`;
            if (seen.has(k)) continue;
            seen.add(k);
            batch.push(makeItem(meta, r, keyword, 'aggregated_fallback'));
          }
          if (batch.length) {
            items.push(...batch);
            emitBatch(batch, 'aggregated_fallback');
          }
        })
      );
    }

    await Promise.all(tasks);
    return { items, mode: 'aggregated_fallback' };
  }

  // ---------- Main Browser Search Entry ----------
  async function search(keyword, { forceRefresh = false, onStoreStatus, onItemsBatch } = {}) {
    const cleanKw = normalizeText(keyword);
    const started = performance.now();

    // 1. Check 15-min localStorage cache
    if (!forceRefresh) {
      try {
        const raw = localStorage.getItem(CACHE_KEY_PREFIX + cleanKw.toLowerCase());
        if (raw) {
          const parsed = JSON.parse(raw);
          if (Date.now() - parsed.ts < CACHE_TTL_MS && Array.isArray(parsed.data?.items)) {
            const resp = { ...parsed.data, cached: true, elapsed_ms: Math.round(performance.now() - started) };
            for (const st of resp.stores || []) onStoreStatus?.(st);
            return resp;
          }
        }
      } catch {}
    }

    // 2. Emit pending statuses
    for (const m of STORES_META) {
      onStoreStatus?.({
        store_id: m.id,
        store_name: m.name,
        store_category: m.category,
        status: 'pending',
        source_mode: 'live_direct',
        source_label: '查詢中',
        count: 0,
        elapsed_ms: 0,
        message: '瀏覽器直連比價中...',
      });
    }

    const allItems = [];
    const storeStatuses = [];

    const runners = STORES_META.map(async (meta) => {
      const t0 = performance.now();
      let liveCount = 0;
      const emitBatch = (batch, mode) => {
        liveCount += batch.length;
        onItemsBatch?.(meta.id, batch);
        onStoreStatus?.({
          store_id: meta.id,
          store_name: meta.name,
          store_category: meta.category,
          status: 'pending',
          source_mode: mode,
          source_label: '抓取中',
          count: liveCount,
          elapsed_ms: Math.round(performance.now() - t0),
          message: `已即時載入 ${liveCount} 件商品`,
        });
      };

      let res = { items: [], mode: 'aggregated_fallback' };
      if (meta.id === 'pchome') {
        res = await searchPchome(meta, cleanKw, emitBatch);
      } else if (meta.id === 'carrefour') {
        res = await searchViaAggregators(
          meta,
          cleanKw,
          (r) => r.provider === 'cec' || r.store.includes('家樂福') || r.store.includes('萬家福'),
          [[`家樂福 ${cleanKw}`, 1], [`家樂福 ${cleanKw}`, 2]],
          [[cleanKw, 1], [cleanKw, 2]],
          emitBatch
        );
      } else if (meta.id === 'momo') {
        res = await searchViaAggregators(
          meta,
          cleanKw,
          (r) => r.provider === 'momoshop' || r.store.toLowerCase().includes('momo'),
          [[`momo ${cleanKw}`, 1], [`momo ${cleanKw}`, 2]],
          [[cleanKw, 1], [cleanKw, 2]],
          emitBatch
        );
      } else if (meta.id === 'amart') {
        res = await searchViaAggregators(
          meta,
          cleanKw,
          (r) => r.provider === 'friday' || r.store.includes('friDay') || r.store.includes('愛買'),
          [[`愛買 ${cleanKw}`, 1]],
          [[cleanKw, 1], [cleanKw, 2]],
          emitBatch
        );
      } else if (meta.id === 'pxmart') {
        res = await searchViaAggregators(
          meta,
          cleanKw,
          (r) => r.store_code === 'tw_ec_pxmart' || r.provider === 'pxmart' || r.store.includes('全聯') || r.store.toLowerCase().includes('px go'),
          [[`全聯 ${cleanKw}`, 1], [`全聯 ${cleanKw}`, 2]],
          [[cleanKw, 1], [`全聯 ${cleanKw}`, 1]],
          emitBatch
        );
      } else if (meta.id === 'shopee') {
        res = await searchViaAggregators(
          meta,
          cleanKw,
          (r) => ['spstore', 'spstorevip', 'shopee'].includes(r.provider) || ['tw_bid_shopee', 'tw_mall_shopeemall'].includes(r.store_code) || r.store.includes('蝦皮'),
          [[`蝦皮購物 ${cleanKw}`, 1], [`蝦皮購物 ${cleanKw}`, 2]],
          [[cleanKw, 1], [cleanKw, 2]],
          emitBatch
        );
      } else if (meta.id === 'rtmart') {
        res = await searchViaAggregators(
          meta,
          cleanKw,
          (r) => r.store.includes('大潤發') || r.store.includes('大全聯') || r.title.includes('大潤發') || r.title.includes('大全聯'),
          [[`大全聯 ${cleanKw}`, 1], [`大潤發 ${cleanKw}`, 1]],
          [],
          emitBatch
        );
      }

      const elapsed = Math.round(performance.now() - t0);
      const ok = res.items.length > 0;
      const st = {
        store_id: meta.id,
        store_name: meta.name,
        store_category: meta.category,
        status: ok ? (res.mode === 'live_direct' ? 'success' : 'fallback') : 'blocked',
        source_mode: ok ? res.mode : 'rate_limited',
        source_label: ok ? (res.mode === 'live_direct' ? '直連即時' : '聚合索引') : '查無或受限',
        count: res.items.length,
        elapsed_ms: elapsed,
        message: ok ? `已取得 ${res.items.length} 件商品` : '目前代理暫時無回傳',
      };
      allItems.push(...res.items);
      storeStatuses.push(st);
      onStoreStatus?.(st);
    });

    await Promise.all(runners);

    const response = {
      query: cleanKw,
      cached: false,
      elapsed_ms: Math.round(performance.now() - started),
      total_items: allItems.length,
      stores: storeStatuses,
      items: allItems,
    };

    if (allItems.length > 0) {
      try {
        localStorage.setItem(CACHE_KEY_PREFIX + cleanKw.toLowerCase(), JSON.stringify({ ts: Date.now(), data: response }));
        saveLocalHistory(cleanKw, allItems);
      } catch {}
    }

    return response;
  }

  function saveLocalHistory(kw, items) {
    const key = HISTORY_KEY_PREFIX + kw.toLowerCase();
    let list = [];
    try {
      list = JSON.parse(localStorage.getItem(key) || '[]');
    } catch {}
    const withUnit = items.filter((it) => it.unit_price != null);
    const bestUnit = withUnit.length ? withUnit.reduce((a, b) => (b.unit_price < a.unit_price ? b : a)) : null;
    const bestTotal = items.reduce((a, b) => (b.price < a.price ? b : a));
    const chosen = bestUnit || bestTotal;
    list.push({
      recorded_at: new Date().toISOString().slice(0, 16).replace('T', ' '),
      min_price: bestTotal.price,
      min_unit_price: bestUnit ? bestUnit.unit_price : null,
      unit_label: bestUnit ? bestUnit.unit_label : null,
      store_name: chosen.store_name,
      product_title: chosen.title,
    });
    localStorage.setItem(key, JSON.stringify(list.slice(-20)));
  }

  function getLocalHistory(kw) {
    try {
      return JSON.parse(localStorage.getItem(HISTORY_KEY_PREFIX + normalizeText(kw).toLowerCase()) || '[]');
    } catch {
      return [];
    }
  }

  window.BrowserPriceEngine = { search, getLocalHistory };
})();
