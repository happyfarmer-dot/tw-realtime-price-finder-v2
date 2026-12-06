from __future__ import annotations

import asyncio
from typing import Optional

from app.adapters.base import BaseStoreAdapter, BatchCallback, aggregator_index
from app.engine.unit_parser import parse_unit_info
from app.models import ProductItem, SourceMode, StoreCategory


class PxmartAdapter(BaseStoreAdapter):
    """
    全聯福利中心（PXGo! / 小時達）適配器：
    直接透過 BigGo 與飛比（Feebee）多頁併發聚合索引過濾全聯標籤，
    免除必受 App 簽章阻擋的無效直連探測，兼顧速度與百筆級覆蓋率。
    """

    store_id = "pxmart"
    store_name = "全聯 PXGo!"
    store_category = StoreCategory.HYPERMARKET
    timeout_seconds = 9.0
    free_shipping_threshold = 399
    default_shipping_note = "全聯小時達滿 $399 免運（未滿收 $50 外送費）"

    async def search(
        self,
        keyword: str,
        on_batch: Optional[BatchCallback] = None,
    ) -> list[ProductItem]:
        all_items: list[ProductItem] = []
        seen_keys: set[str] = set()

        async def _run_biggo(query: str, page: int) -> None:
            rows = await aggregator_index.fetch_biggo_page(query, page=page, timeout=4.2)
            batch: list[ProductItem] = []
            for row in rows:
                code = row.get("store_code", "")
                store = row.get("store", "")
                if code == "tw_ec_pxmart" or "全聯" in store:
                    dedup_key = f"{row['title']}_{int(row['price'])}"
                    if dedup_key in seen_keys:
                        continue
                    seen_keys.add(dedup_key)
                    price = row["price"]
                    spec = parse_unit_info(row["title"], price)
                    batch.append(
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
            if batch:
                all_items.extend(batch)
                if on_batch is not None:
                    await on_batch(batch)

        async def _run_feebee(query: str, page: int) -> None:
            rows = await aggregator_index.fetch_feebee_page(query, page=page, timeout=4.2)
            batch: list[ProductItem] = []
            for row in rows:
                if row["provider"] == "pxmart" or "全聯" in row["store"] or "px go" in row["store"].lower():
                    dedup_key = f"{row['title']}_{int(row['price'])}"
                    if dedup_key in seen_keys:
                        continue
                    seen_keys.add(dedup_key)
                    price = row["price"]
                    spec = parse_unit_info(row["title"], price)
                    batch.append(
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
            if batch:
                all_items.extend(batch)
                if on_batch is not None:
                    await on_batch(batch)

        tasks = [
            _run_biggo(f"全聯 {keyword}", 1),
            _run_biggo(f"全聯 {keyword}", 2),
            _run_biggo(f"全聯 {keyword}", 3),
            _run_feebee(keyword, 1),
            _run_feebee(keyword, 2),
            _run_feebee(f"全聯 {keyword}", 1),
        ]
        await asyncio.gather(*tasks)

        if all_items:
            self._set_run_meta(
                SourceMode.AGGREGATED_FALLBACK,
                f"聚合索引取得 {len(all_items)} 筆全聯商品",
            )
            return all_items

        self._set_run_meta(SourceMode.RATE_LIMITED, "聚合索引暫無全聯商品")
        return []

    def _shipping_hint(self, price: float) -> str:
        if price >= 399:
            return "已達小時達 $399 免運門檻"
        return f"未滿小時達 $399 免運（還差 ${int(399 - price)}）"


class ShopeeAdapter(BaseStoreAdapter):
    """
    蝦皮購物 / 蝦皮商城適配器：
    直接透過飛比（Feebee）與 BigGo 多頁併發聚合索引過濾蝦皮標籤，
    免除必觸發 403 / 驗證碼的無效直連探測，加速且大幅提升涵蓋筆數。
    """

    store_id = "shopee"
    store_name = "蝦皮購物"
    store_category = StoreCategory.ECOMMERCE
    timeout_seconds = 9.0
    free_shipping_threshold = 299
    default_shipping_note = "蝦皮店到店 / 蝦皮直營常有滿 $199~$299 免運券"

    async def search(
        self,
        keyword: str,
        on_batch: Optional[BatchCallback] = None,
    ) -> list[ProductItem]:
        all_items: list[ProductItem] = []
        seen_keys: set[str] = set()

        async def _run_feebee(query: str, page: int) -> None:
            rows = await aggregator_index.fetch_feebee_page(query, page=page, timeout=4.2)
            batch: list[ProductItem] = []
            for row in rows:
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
                    batch.append(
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
            if batch:
                all_items.extend(batch)
                if on_batch is not None:
                    await on_batch(batch)

        async def _run_biggo(query: str, page: int) -> None:
            rows = await aggregator_index.fetch_biggo_page(query, page=page, timeout=4.2)
            batch: list[ProductItem] = []
            for row in rows:
                code = row.get("store_code", "")
                store = row.get("store", "")
                if code in ("tw_bid_shopee", "tw_mall_shopeemall") or "蝦皮" in store:
                    dedup_key = f"{row['title']}_{int(row['price'])}"
                    if dedup_key in seen_keys:
                        continue
                    seen_keys.add(dedup_key)
                    price = row["price"]
                    spec = parse_unit_info(row["title"], price)
                    batch.append(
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
            if batch:
                all_items.extend(batch)
                if on_batch is not None:
                    await on_batch(batch)

        tasks = [
            _run_feebee(keyword, 1),
            _run_feebee(keyword, 2),
            _run_feebee(keyword, 3),
            _run_biggo(f"蝦皮購物 {keyword}", 1),
            _run_biggo(f"蝦皮購物 {keyword}", 2),
            _run_biggo(f"蝦皮商城 {keyword}", 1),
        ]
        await asyncio.gather(*tasks)

        if all_items:
            self._set_run_meta(
                SourceMode.AGGREGATED_FALLBACK,
                f"聚合索引取得 {len(all_items)} 筆蝦皮商品",
            )
            return all_items

        self._set_run_meta(SourceMode.RATE_LIMITED, "聚合索引暫無蝦皮商品")
        return []

    def _shipping_hint(self, price: float) -> str:
        if price >= 299:
            return "多數賣場可領滿 $299 免運券"
        if price >= 199:
            return "蝦皮店到店常可搭配滿 $199 免運券"
        return "需注意賣場運費（未滿免運門檻）"
