from __future__ import annotations

import asyncio
import base64
from urllib.parse import quote

from bs4 import BeautifulSoup

from app.adapters.base import (
    BaseStoreAdapter,
    aggregator_index,
    create_http_client,
    extract_price_number,
    playwright_pool,
)
from app.engine.unit_parser import parse_unit_info
from app.models import ProductItem, SourceMode, StoreCategory


class AmartFridayAdapter(BaseStoreAdapter):
    store_id = "amart"
    store_name = "愛買 / friDay"
    store_category = StoreCategory.HYPERMARKET
    timeout_seconds = 5.8
    free_shipping_threshold = 788
    default_shipping_note = "愛買 / friDay 常溫滿 $788 免運（部分商品滿 $490 免運）"

    AISEARCH_API = "https://aisearch-web.shopping.friday.tw/aisearch"
    PRODUCTINFO_API = "https://frontend-gateway.shopping.friday.tw/frontendapi/product/v3/productinfo"

    async def search(self, keyword: str) -> list[ProductItem]:
        # 1. 直連 friDay / 愛買即時搜尋與商品價格 API（分批與快速重試）
        items = await self._search_via_direct_api(keyword)
        if items:
            self._set_run_meta(SourceMode.LIVE_DIRECT, f"取得 {len(items)} 筆直連商品")
            return items

        # 2. 快速聚合索引備援（Feebee 過濾 friDay購物 / 愛買）
        fb_rows = await aggregator_index.fetch_feebee(keyword, timeout=2.5)
        fallback_items: list[ProductItem] = []
        for row in fb_rows:
            if row["provider"] == "friday" or "friDay" in row["store"] or "愛買" in row["store"]:
                price = row["price"]
                spec = parse_unit_info(row["title"], price)
                fallback_items.append(
                    ProductItem(
                        id=f"amart_{row['id']}",
                        title=row["title"],
                        price=price,
                        store_id=self.store_id,
                        store_name=self.store_name,
                        store_category=self.store_category,
                        source_mode=SourceMode.AGGREGATED_FALLBACK,
                        url=row["url"],
                        image_url=row.get("image_url"),
                        in_stock=True,
                        promo_text="聚合索引備援",
                        shipping_note=self._shipping_hint(price),
                        free_shipping_threshold=self.free_shipping_threshold,
                        unit_spec=spec,
                        unit_price=spec.unit_price if spec else None,
                        unit_label=spec.unit_label if spec else None,
                    )
                )
        if fallback_items:
            self._set_run_meta(SourceMode.AGGREGATED_FALLBACK, "直連閘道忙碌，改採聚合索引")
            return fallback_items

        # 3. 最後防線：Playwright 瀏覽器渲染擷取
        try:
            url = f"https://ec-w.shopping.friday.tw/aisearch?keyword={quote(keyword)}"
            html = await playwright_pool.fetch_html(
                url,
                wait_selector="a[href*='/product/'], .product-item",
                timeout_ms=2600,
                wait_extra_ms=300,
            )
            pw_items = self._parse_friday_dom(html)
            if pw_items:
                self._set_run_meta(SourceMode.LIVE_DIRECT, "Playwright 渲染擷取")
                return pw_items
        except Exception:
            pass

        self._set_run_meta(SourceMode.RATE_LIMITED, "愛買 / friDay 暫無可解析商品")
        return []

    async def _fetch_product_batch(
        self, client, pids: list
    ) -> list[dict]:
        for attempt in range(2):
            try:
                resp = await client.post(
                    self.PRODUCTINFO_API,
                    json={"param": {"productIdList": pids, "type": 2, "isPrimary": True}},
                    timeout=2.2,
                )
                if resp.status_code == 200:
                    info_json = resp.json()
                    if info_json.get("resultCode") == 0:
                        return info_json.get("resultData") or []
            except Exception:
                pass
            if attempt == 0:
                await asyncio.sleep(0.15)
        return []

    async def _search_via_direct_api(self, keyword: str) -> list[ProductItem]:
        kws64 = base64.b64encode(keyword.encode("utf-8")).decode("ascii")
        headers = {
            "Origin": "https://ec-w.shopping.friday.tw",
            "Referer": "https://ec-w.shopping.friday.tw/",
            "Accept": "application/json",
        }
        payload = {
            "target_value": "0",
            "kws": keyword,
            "kws64": kws64,
            "page": 1,
            "size": 18,
            "limit_cnts": 18,
            "q1_x": 0.5,
            "supplier_y": 0.7,
            "list_num": 99,
            "type": 3,
            "ui_cnt": "aiSearch",
        }
        try:
            async with create_http_client(timeout=2.8, extra_headers=headers) as client:
                r1 = await client.post(self.AISEARCH_API, json=payload)
                if r1.status_code != 200:
                    return []
                body = r1.json()
                first = body[0] if isinstance(body, list) and body else body
                raw_results = (first or {}).get("results") or []
                pids = [item.get("pid") for item in raw_results if item.get("pid")][:18]
                if not pids:
                    return []

                # 以 9 筆為一批併發請求，避免單次請求過大造成 gateway 逾時
                chunks = [pids[i : i + 9] for i in range(0, len(pids), 9)]
                batches = await asyncio.gather(*[self._fetch_product_batch(client, ch) for ch in chunks])
                prod_list = [p for batch in batches for p in batch]
        except Exception:
            return []

        items: list[ProductItem] = []
        for p in prod_list:
            if p.get("isNotSingleSale"):
                continue
            pid = p.get("pageId") or p.get("nPid")
            title = str(p.get("name") or "").strip()
            best_price = extract_price_number(p.get("bestDiscountPrice"))
            member_price = extract_price_number(p.get("memberPrice"))
            price = best_price or member_price
            if not pid or not title or not price:
                continue

            orig_price = member_price if (best_price and member_price and member_price > best_price) else None
            promo = "最佳折後價" if best_price and orig_price else None
            in_stock = bool(p.get("qtyava", True))
            img_url = p.get("images") or None
            prod_url = f"https://ec-w.shopping.friday.tw/product/{pid}"

            spec = parse_unit_info(title, price)
            items.append(
                ProductItem(
                    id=f"amart_{pid}",
                    title=title,
                    price=price,
                    original_price=orig_price,
                    store_id=self.store_id,
                    store_name=self.store_name,
                    store_category=self.store_category,
                    source_mode=SourceMode.LIVE_DIRECT,
                    url=prod_url,
                    image_url=img_url,
                    in_stock=in_stock,
                    promo_text=promo,
                    shipping_note=self._shipping_hint(price),
                    free_shipping_threshold=self.free_shipping_threshold,
                    unit_spec=spec,
                    unit_price=spec.unit_price if spec else None,
                    unit_label=spec.unit_label if spec else None,
                )
            )
        return items

    def _parse_friday_dom(self, html: str) -> list[ProductItem]:
        if not html:
            return []
        soup = BeautifulSoup(html, "lxml")
        items: list[ProductItem] = []
        for idx, a in enumerate(soup.select("a[href*='/product/']")[:20]):
            title = a.get("title") or a.get_text(" ", strip=True)
            href = a.get("href") or ""
            parent = a.parent or a
            price = extract_price_number(parent.get_text(" ", strip=True))
            if not title or not price:
                continue
            prod_url = f"https://ec-w.shopping.friday.tw{href}" if href.startswith("/") else href
            img = parent.select_one("img")
            img_url = (img.get("src") or img.get("data-src")) if img else None
            spec = parse_unit_info(title, price)
            items.append(
                ProductItem(
                    id=f"amart_dom_{idx}",
                    title=title,
                    price=price,
                    store_id=self.store_id,
                    store_name=self.store_name,
                    store_category=self.store_category,
                    source_mode=SourceMode.LIVE_DIRECT,
                    url=prod_url,
                    image_url=img_url,
                    in_stock=True,
                    shipping_note=self._shipping_hint(price),
                    free_shipping_threshold=self.free_shipping_threshold,
                    unit_spec=spec,
                    unit_price=spec.unit_price if spec else None,
                    unit_label=spec.unit_label if spec else None,
                )
            )
        return items

    def _shipping_hint(self, price: float) -> str:
        if price >= 788:
            return "已達常溫 $788 免運門檻"
        return f"未滿 $788 免運門檻（還差 ${int(788 - price)}）"
