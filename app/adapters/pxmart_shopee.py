from __future__ import annotations

import asyncio
from urllib.parse import quote

from app.adapters.base import BaseStoreAdapter, aggregator_index, create_http_client
from app.engine.unit_parser import parse_unit_info
from app.models import ProductItem, SourceMode, StoreCategory


class PxmartAdapter(BaseStoreAdapter):
    """
    全聯福利中心（PXGo! / 小時達）雙重策略適配器：
    1. 優先探測公開網頁端（shop.pxgo.com.tw / shop.pxmart.com.tw）。
    2. 若遭遇 403 / App 簽章保護，自動切換 BigGo 與飛比（Feebee）聚合索引過濾全聯標籤。
    """

    store_id = "pxmart"
    store_name = "全聯 PXGo!"
    store_category = StoreCategory.HYPERMARKET
    timeout_seconds = 5.8
    free_shipping_threshold = 399
    default_shipping_note = "全聯小時達滿 $399 免運（未滿收 $50 外送費）"

    async def search(self, keyword: str) -> list[ProductItem]:
        # 1. 探測公開端點（快速 1.8 秒超時，確認是否回傳 403 / 驗證牆）
        direct_blocked_reason = await self._probe_direct(keyword)

        # 2. 自動切換台灣公開比價聚合索引（並行查詢 BigGo 全聯專區 + Feebee）
        bg_task = asyncio.create_task(aggregator_index.fetch_biggo(f"全聯 {keyword}", timeout=3.6))
        fb_task = asyncio.create_task(aggregator_index.fetch_feebee(keyword, timeout=3.6))
        bg_rows, fb_rows = await asyncio.gather(bg_task, fb_task)

        items: list[ProductItem] = []
        seen_keys: set[str] = set()

        for row in bg_rows:
            code = row.get("store_code", "")
            store = row.get("store", "")
            if code == "tw_ec_pxmart" or "全聯" in store:
                dedup_key = f"{row['title']}_{int(row['price'])}"
                if dedup_key in seen_keys:
                    continue
                seen_keys.add(dedup_key)

                price = row["price"]
                spec = parse_unit_info(row["title"], price)
                items.append(
                    ProductItem(
                        id=f"pxmart_{row['id']}",
                        title=row["title"],
                        price=price,
                        store_id=self.store_id,
                        store_name=self.store_name,
                        store_category=self.store_category,
                        source_mode=SourceMode.AGGREGATED_FALLBACK,
                        url=row["url"],
                        image_url=row.get("image_url"),
                        in_stock=True,
                        promo_text="小時達 / 全聯線上購（聚合索引）",
                        shipping_note=self._shipping_hint(price),
                        free_shipping_threshold=self.free_shipping_threshold,
                        unit_spec=spec,
                        unit_price=spec.unit_price if spec else None,
                        unit_label=spec.unit_label if spec else None,
                    )
                )

        for row in fb_rows:
            if row["provider"] == "pxmart" or "全聯" in row["store"] or "px go" in row["store"].lower():
                dedup_key = f"{row['title']}_{int(row['price'])}"
                if dedup_key in seen_keys:
                    continue
                seen_keys.add(dedup_key)

                price = row["price"]
                spec = parse_unit_info(row["title"], price)
                items.append(
                    ProductItem(
                        id=f"pxmart_{row['id']}",
                        title=row["title"],
                        price=price,
                        store_id=self.store_id,
                        store_name=self.store_name,
                        store_category=self.store_category,
                        source_mode=SourceMode.AGGREGATED_FALLBACK,
                        url=row["url"],
                        image_url=row.get("image_url"),
                        in_stock=True,
                        promo_text="PX Go! 全聯線上購（聚合索引）",
                        shipping_note=self._shipping_hint(price),
                        free_shipping_threshold=self.free_shipping_threshold,
                        unit_spec=spec,
                        unit_price=spec.unit_price if spec else None,
                        unit_label=spec.unit_label if spec else None,
                    )
                )

        if items:
            self._set_run_meta(
                SourceMode.AGGREGATED_FALLBACK,
                f"{direct_blocked_reason}，已切換聚合索引（{len(items)} 筆）",
            )
            return items[:25]

        self._set_run_meta(SourceMode.RATE_LIMITED, f"{direct_blocked_reason}，且聚合索引暫無商品")
        return []

    async def _probe_direct(self, keyword: str) -> str:
        probe_url = f"https://shop.pxmart.com.tw/search?keyword={quote(keyword)}"
        try:
            async with create_http_client(timeout=1.6) as client:
                resp = await client.get(probe_url)
                if resp.status_code in (401, 403, 429):
                    return f"直連受限（HTTP {resp.status_code}）"
                return "全聯需 App 簽章驗證"
        except Exception:
            return "直連逾時或需 App 簽章"

    def _shipping_hint(self, price: float) -> str:
        if price >= 399:
            return "已達小時達 $399 免運門檻"
        return f"未滿小時達 $399 免運（還差 ${int(399 - price)}）"


class ShopeeAdapter(BaseStoreAdapter):
    """
    蝦皮購物 / 蝦皮商城雙重策略適配器：
    1. 優先嘗試公開搜尋端點。
    2. 若遭遇 403 / 驗證碼防護，自動切換飛比（Feebee）與 BigGo 過濾蝦皮標籤作為即時備援來源。
    """

    store_id = "shopee"
    store_name = "蝦皮購物"
    store_category = StoreCategory.ECOMMERCE
    timeout_seconds = 5.8
    free_shipping_threshold = 299
    default_shipping_note = "蝦皮店到店 / 蝦皮直營常有滿 $199~$299 免運券"

    SHOPEE_PROBE_API = (
        "https://shopee.tw/api/v4/search/search_items"
        "?by=relevancy&keyword={kw}&limit=20&newest=0&order=desc&page_type=search"
    )

    async def search(self, keyword: str) -> list[ProductItem]:
        # 1. 先嘗試直連公開搜尋端點（快速 1.6 秒探測）
        direct_items, block_reason = await self._try_direct(keyword)
        if direct_items:
            self._set_run_meta(SourceMode.LIVE_DIRECT, f"取得 {len(direct_items)} 筆直連商品")
            return direct_items

        # 2. 自動降級至台灣公開比價聚合索引（Feebee + BigGo）並過濾蝦皮門市/商城標籤
        fb_task = asyncio.create_task(aggregator_index.fetch_feebee(keyword, timeout=3.6))
        bg_task = asyncio.create_task(aggregator_index.fetch_biggo(f"蝦皮購物 {keyword}", timeout=3.6))
        fb_rows, bg_rows = await asyncio.gather(fb_task, bg_task)

        items: list[ProductItem] = []
        seen_keys: set[str] = set()

        for row in fb_rows:
            prov = row.get("provider", "")
            store = row.get("store", "")
            if prov in ("spstore", "spstorevip", "shopee") or "蝦皮" in store:
                dedup_key = f"{row['title']}_{int(row['price'])}"
                if dedup_key in seen_keys:
                    continue
                seen_keys.add(dedup_key)

                price = row["price"]
                spec = parse_unit_info(row["title"], price)
                sub_label = "蝦皮商城" if "商城" in store or prov == "spstore" else "蝦皮購物"
                items.append(
                    ProductItem(
                        id=f"shopee_{row['id']}",
                        title=row["title"],
                        price=price,
                        store_id=self.store_id,
                        store_name=self.store_name,
                        store_category=self.store_category,
                        source_mode=SourceMode.AGGREGATED_FALLBACK,
                        url=row["url"],
                        image_url=row.get("image_url"),
                        in_stock=True,
                        promo_text=f"{sub_label}（聚合索引）",
                        shipping_note=self._shipping_hint(price),
                        free_shipping_threshold=self.free_shipping_threshold,
                        unit_spec=spec,
                        unit_price=spec.unit_price if spec else None,
                        unit_label=spec.unit_label if spec else None,
                    )
                )

        for row in bg_rows:
            code = row.get("store_code", "")
            store = row.get("store", "")
            if code in ("tw_bid_shopee", "tw_mall_shopeemall") or "蝦皮" in store:
                dedup_key = f"{row['title']}_{int(row['price'])}"
                if dedup_key in seen_keys:
                    continue
                seen_keys.add(dedup_key)

                price = row["price"]
                spec = parse_unit_info(row["title"], price)
                items.append(
                    ProductItem(
                        id=f"shopee_{row['id']}",
                        title=row["title"],
                        price=price,
                        store_id=self.store_id,
                        store_name=self.store_name,
                        store_category=self.store_category,
                        source_mode=SourceMode.AGGREGATED_FALLBACK,
                        url=row["url"],
                        image_url=row.get("image_url"),
                        in_stock=True,
                        promo_text="蝦皮賣場（聚合索引）",
                        shipping_note=self._shipping_hint(price),
                        free_shipping_threshold=self.free_shipping_threshold,
                        unit_spec=spec,
                        unit_price=spec.unit_price if spec else None,
                        unit_label=spec.unit_label if spec else None,
                    )
                )

        if items:
            self._set_run_meta(
                SourceMode.AGGREGATED_FALLBACK,
                f"{block_reason}，已切換聚合索引（{len(items)} 筆）",
            )
            return items[:25]

        self._set_run_meta(SourceMode.RATE_LIMITED, f"{block_reason}，且聚合索引暫無商品")
        return []

    async def _try_direct(self, keyword: str) -> tuple[list[ProductItem], str]:
        url = self.SHOPEE_PROBE_API.format(kw=quote(keyword))
        headers = {
            "Referer": f"https://shopee.tw/search?keyword={quote(keyword)}",
            "Accept": "application/json",
            "X-API-SOURCE": "pc",
        }
        try:
            async with create_http_client(timeout=1.6, extra_headers=headers) as client:
                resp = await client.get(url)
                if resp.status_code in (401, 403, 418, 429):
                    return [], f"反爬蟲阻擋（HTTP {resp.status_code}）"
                if resp.status_code != 200:
                    return [], f"HTTP {resp.status_code}"
                data = resp.json()
                raw_items = data.get("items") or []
                if not raw_items:
                    return [], "蝦皮要求驗證碼登入"
                parsed: list[ProductItem] = []
                for entry in raw_items[:20]:
                    basic = entry.get("item_basic") or {}
                    title = str(basic.get("name") or "").strip()
                    raw_price = basic.get("price") or 0
                    price = round(raw_price / 100000, 0) if raw_price > 10000 else float(raw_price)
                    shopid = basic.get("shopid")
                    itemid = basic.get("itemid")
                    if not title or price <= 0 or not shopid or not itemid:
                        continue
                    img_hash = basic.get("image")
                    img_url = f"https://down-tw.img.susercontent.com/file/{img_hash}" if img_hash else None
                    spec = parse_unit_info(title, price)
                    parsed.append(
                        ProductItem(
                            id=f"shopee_{shopid}_{itemid}",
                            title=title,
                            price=price,
                            store_id=self.store_id,
                            store_name=self.store_name,
                            store_category=self.store_category,
                            source_mode=SourceMode.LIVE_DIRECT,
                            url=f"https://shopee.tw/product/{shopid}/{itemid}",
                            image_url=img_url,
                            in_stock=(basic.get("stock") or 1) > 0,
                            shipping_note=self._shipping_hint(price),
                            free_shipping_threshold=self.free_shipping_threshold,
                            unit_spec=spec,
                            unit_price=spec.unit_price if spec else None,
                            unit_label=spec.unit_label if spec else None,
                        )
                    )
                return parsed, ""
        except Exception as exc:
            return [], f"直連受限（{type(exc).__name__}）"

    def _shipping_hint(self, price: float) -> str:
        if price >= 299:
            return "多數賣場可領滿 $299 免運券"
        if price >= 199:
            return "蝦皮店到店常可搭配滿 $199 免運券"
        return "需注意賣場運費（未滿免運門檻）"
