from __future__ import annotations

import asyncio
from typing import Optional

from app.adapters.base import BaseStoreAdapter, BatchCallback, aggregator_index
from app.engine.unit_parser import parse_unit_info
from app.models import ProductItem, SourceMode, StoreCategory


from app.adapters.tw_physical import is_c2c_or_reseller


class RtmartAdapter(BaseStoreAdapter):
    """
    大潤發（現已整合更名為「大全聯」）適配器：
    直接透過 BigGo 多頁併發查詢「大全聯」與「大潤發」官方商品索引，
    並嚴格排除蝦皮／拍賣等私人代購賣場。
    """

    store_id = "rtmart"
    store_name = "大潤發 / 大全聯"
    store_category = StoreCategory.HYPERMARKET
    timeout_seconds = 8.5
    free_shipping_threshold = 800
    default_shipping_note = "大潤發 / 大全聯線上採買滿 $800 免運（依門市配送為準）"

    async def search(
        self,
        keyword: str,
        on_batch: Optional[BatchCallback] = None,
    ) -> list[ProductItem]:
        all_items: list[ProductItem] = []
        seen_urls: set[str] = set()

        async def _run_biggo(query_prefix: str, page: int) -> None:
            rows = await aggregator_index.fetch_biggo_page(query_prefix, page=page, timeout=4.0)
            batch: list[ProductItem] = []
            for row in rows:
                if is_c2c_or_reseller(row):
                    continue
                store_text = row.get("store", "")
                code = row.get("store_code", "")
                if not (
                    "大潤發" in store_text
                    or "大全聯" in store_text
                    or (query_prefix.startswith("大全聯") and code == "tw_ec_pxmart")
                ):
                    continue
                if row["url"] in seen_urls:
                    continue
                seen_urls.add(row["url"])

                price = row["price"]
                spec = parse_unit_info(row["title"], price)
                batch.append(
                    ProductItem(
                        id=f"rtmart_{row['id']}",
                        title=row["title"],
                        price=price,
                        store_id=self.store_id,
                        store_name=self.store_name,
                        store_category=self.store_category,
                        source_mode=SourceMode.AGGREGATED_FALLBACK,
                        url=row["url"],
                        image_url=row.get("image_url"),
                        in_stock=True,
                        promo_text="大潤發已整合為大全聯（聚合索引）",
                        shipping_note=self.default_shipping_note,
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
            _run_biggo(f"大全聯 {keyword}", 1),
            _run_biggo(f"大全聯 {keyword}", 2),
            _run_biggo(f"大潤發 {keyword}", 1),
            _run_biggo(f"大潤發 {keyword}", 2),
        ]
        await asyncio.gather(*tasks)

        if all_items:
            self._set_run_meta(SourceMode.AGGREGATED_FALLBACK, f"聚合索引取得 {len(all_items)} 筆商品")
            return all_items

        self._set_run_meta(SourceMode.RATE_LIMITED, "大潤發獨立站已下線整合，聚合索引無此商品")
        return []
