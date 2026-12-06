from __future__ import annotations

import asyncio
import base64
from typing import Optional
from urllib.parse import quote

from bs4 import BeautifulSoup

from app.adapters.base import (
    BaseStoreAdapter,
    BatchCallback,
    aggregator_index,
    extract_price_number,
    http_pool,
    playwright_pool,
    random_headers,
)
from app.engine.unit_parser import parse_unit_info
from app.models import ProductItem, SourceMode, StoreCategory


class AmartFridayAdapter(BaseStoreAdapter):
    store_id = "amart"
    store_name = "愛買 / friDay"
    store_category = StoreCategory.HYPERMARKET
    timeout_seconds = 9.5
    free_shipping_threshold = 788
    default_shipping_note = "愛買 / friDay 常溫滿 $788 免運（部分商品滿 $490 免運）"

    AISEARCH_API = "https://aisearch-web.shopping.friday.tw/aisearch"
    PRODUCTINFO_API = "https://frontend-gateway.shopping.friday.tw/frontendapi/product/v3/productinfo"
    MAX_PAGES = 3  # 每頁 36 筆，3 頁約 108 筆

    async def search(
        self,
        keyword: str,
        on_batch: Optional[BatchCallback] = None,
    ) -> list[ProductItem]:
        # 1. 多頁併發直連 friDay / 愛買即時搜尋與商品價格 API
        items = await self._search_via_direct_api(keyword, on_batch=on_batch)
        if items:
            self._set_run_meta(SourceMode.LIVE_DIRECT, f"取得 {len(items)} 筆直連商品")
            return items

        # 2. 快速聚合索引備援（Feebee 多頁過濾 friDay購物 / 愛買）
        fb_rows = await aggregator_index.fetch_feebee(keyword, timeout=3.2, pages=3)
        fallback_items: list[ProductItem] = []
        seen_ids: set[str] = set()
        for row in fb_rows:
            if row["provider"] == "friday" or "friDay" in row["store"] or "愛買" in row["store"]:
                if row["id"] in seen_ids:
                    continue
                seen_ids.add(row["id"])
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
            if on_batch is not None:
                await on_batch(fallback_items)
            self._set_run_meta(SourceMode.AGGREGATED_FALLBACK, "直連閘道忙碌，改採聚合索引")
            return fallback_items

        # 3. 最後防線：Playwright 瀏覽器渲染擷取
        try:
            url = f"https://ec-w.shopping.friday.tw/aisearch?keyword={quote(keyword)}"
            html = await playwright_pool.fetch_html(
                url,
                wait_selector="a[href*='/product/'], .product-item",
                timeout_ms=3200,
                wait_extra_ms=300,
            )
            pw_items = self._parse_friday_dom(html)
            if pw_items:
                if on_batch is not None:
                    await on_batch(pw_items)
                self._set_run_meta(SourceMode.LIVE_DIRECT, "Playwright 渲染擷取")
                return pw_items
        except Exception:
            pass

        self._set_run_meta(SourceMode.RATE_LIMITED, "愛買 / friDay 暫無可解析商品")
        return []

    async def _fetch_product_batch(self, client, headers: dict[str, str], pids: list) -> list[dict]:
        for attempt in range(2):
            try:
                resp = await client.post(
                    self.PRODUCTINFO_API,
                    json={"param": {"productIdList": pids, "type": 2, "isPrimary": True}},
                    headers=headers,
                    timeout=2.8,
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

    def _convert_products(self, prod_list: list[dict], seen_pids: set[str]) -> list[ProductItem]:
        items: list[ProductItem] = []
        for p in prod_list:
            if p.get("isNotSingleSale"):
                continue
            pid = str(p.get("pageId") or p.get("nPid") or "").strip()
            if not pid or pid in seen_pids:
                continue
            title = str(p.get("name") or "").strip()
            best_price = extract_price_number(p.get("bestDiscountPrice"))
            member_price = extract_price_number(p.get("memberPrice"))
            price = best_price or member_price
            if not title or not price:
                continue
            seen_pids.add(pid)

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

    async def _search_via_direct_api(
        self,
        keyword: str,
        on_batch: Optional[BatchCallback] = None,
    ) -> list[ProductItem]:
        client = await http_pool.get_client()
        kws64 = base64.b64encode(keyword.encode("utf-8")).decode("ascii")
        headers = random_headers(
            {
                "Origin": "https://ec-w.shopping.friday.tw",
                "Referer": "https://ec-w.shopping.friday.tw/",
                "Accept": "application/json",
            }
        )
        seen_pids: set[str] = set()
        all_items: list[ProductItem] = []

        async def _fetch_page(page: int) -> None:
            payload = {
                "target_value": "0",
                "kws": keyword,
                "kws64": kws64,
                "page": page,
                "size": 36,
                "limit_cnts": 36,
                "q1_x": 0.5,
                "supplier_y": 0.7,
                "list_num": 99,
                "type": 3,
                "ui_cnt": "aiSearch",
            }
            try:
                r1 = await client.post(self.AISEARCH_API, json=payload, headers=headers, timeout=3.2)
                if r1.status_code != 200:
                    return
                body = r1.json()
                first = body[0] if isinstance(body, list) and body else body
                raw_results = (first or {}).get("results") or []
                pids = [item.get("pid") for item in raw_results if item.get("pid")]
                if not pids:
                    return

                # 以 12 筆為一批併發查價，每批完成立即推播
                chunks = [pids[i : i + 12] for i in range(0, len(pids), 12)]

                async def _run_chunk(ch: list) -> None:
                    prod_list = await self._fetch_product_batch(client, headers, ch)
                    batch = self._convert_products(prod_list, seen_pids)
                    if batch:
                        all_items.extend(batch)
                        if on_batch is not None:
                            await on_batch(batch)

                await asyncio.gather(*[_run_chunk(ch) for ch in chunks])
            except Exception:
                return

        await asyncio.gather(*[_fetch_page(p) for p in range(1, self.MAX_PAGES + 1)])
        return all_items

    def _parse_friday_dom(self, html: str) -> list[ProductItem]:
        if not html:
            return []
        soup = BeautifulSoup(html, "lxml")
        items: list[ProductItem] = []
        for idx, a in enumerate(soup.select("a[href*='/product/']")[:40]):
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
