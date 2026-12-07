from __future__ import annotations

import asyncio
from typing import Optional

from app.adapters.base import BaseStoreAdapter, BatchCallback, aggregator_index
from app.engine.unit_parser import parse_unit_info
from app.models import ProductItem, SourceMode, StoreCategory


class _PhysicalIndexAdapter(BaseStoreAdapter):
    """台灣各大實體賣場／藥妝／社區超市共用多頁併發索引基底。"""

    store_category = StoreCategory.HYPERMARKET
    timeout_seconds = 8.5
    feebee_providers: tuple[str, ...] = ()
    store_keywords: tuple[str, ...] = ()
    biggo_prefixes: tuple[str, ...] = ()
    feebee_prefixes: tuple[str, ...] = ()
    promo_label: str = "實體賣場（聚合索引）"

    def _matches(self, row: dict) -> bool:
        prov = (row.get("provider") or "").lower()
        store = (row.get("store") or "").lower()
        title = (row.get("title") or "").lower()
        if prov and prov in self.feebee_providers:
            return True
        for kw in self.store_keywords:
            k = kw.lower()
            if k in store or k in title:
                return True
        return False

    async def search(
        self,
        keyword: str,
        on_batch: Optional[BatchCallback] = None,
    ) -> list[ProductItem]:
        all_items: list[ProductItem] = []
        seen_keys: set[str] = set()

        async def _run_feebee(q: str, page: int) -> None:
            rows = await aggregator_index.fetch_feebee_page(q, page=page, timeout=4.0)
            batch: list[ProductItem] = []
            for row in rows:
                if not self._matches(row):
                    continue
                dkey = f"{row['title']}_{int(row['price'])}"
                if dkey in seen_keys:
                    continue
                seen_keys.add(dkey)
                price = row["price"]
                spec = parse_unit_info(row["title"], price)
                batch.append(
                    ProductItem(
                        id=f"{self.store_id}_{row['id']}",
                        title=row["title"],
                        price=price,
                        store_id=self.store_id,
                        store_name=self.store_name,
                        store_category=self.store_category,
                        source_mode=SourceMode.AGGREGATED_FALLBACK,
                        url=row["url"],
                        image_url=row.get("image_url"),
                        in_stock=True,
                        promo_text=self.promo_label,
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

        async def _run_biggo(q: str, page: int) -> None:
            rows = await aggregator_index.fetch_biggo_page(q, page=page, timeout=4.0)
            batch: list[ProductItem] = []
            for row in rows:
                if not self._matches(row):
                    continue
                dkey = f"{row['title']}_{int(row['price'])}"
                if dkey in seen_keys:
                    continue
                seen_keys.add(dkey)
                price = row["price"]
                spec = parse_unit_info(row["title"], price)
                batch.append(
                    ProductItem(
                        id=f"{self.store_id}_{row['id']}",
                        title=row["title"],
                        price=price,
                        store_id=self.store_id,
                        store_name=self.store_name,
                        store_category=self.store_category,
                        source_mode=SourceMode.AGGREGATED_FALLBACK,
                        url=row["url"],
                        image_url=row.get("image_url"),
                        in_stock=True,
                        promo_text=self.promo_label,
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
            _run_feebee(keyword, 1),
            _run_feebee(keyword, 2),
        ]
        for pref in self.feebee_prefixes:
            tasks.append(_run_feebee(f"{pref} {keyword}", 1))
        for pref in self.biggo_prefixes:
            tasks.append(_run_biggo(f"{pref} {keyword}", 1))
            tasks.append(_run_biggo(f"{pref} {keyword}", 2))

        await asyncio.gather(*tasks)

        if all_items:
            self._set_run_meta(SourceMode.AGGREGATED_FALLBACK, f"取得 {len(all_items)} 筆實體賣場商品")
            return all_items

        self._set_run_meta(SourceMode.RATE_LIMITED, "目前查無此實體賣場商品")
        return []


class CostcoAdapter(_PhysicalIndexAdapter):
    store_id = "costco"
    store_name = "好市多 Costco"
    free_shipping_threshold = None
    default_shipping_note = "好市多線上價格多含運費（實體賣場通常更便宜）"
    feebee_providers = ("costco",)
    store_keywords = ("好市多", "costco")
    biggo_prefixes = ("好市多",)
    feebee_prefixes = ("好市多",)
    promo_label = "好市多賣場 / 線上（聚合索引）"


class PoyaAdapter(_PhysicalIndexAdapter):
    store_id = "poya"
    store_name = "寶雅 POYA"
    free_shipping_threshold = 490
    default_shipping_note = "寶雅線上買滿 $490 免運（支援門市取貨）"
    feebee_providers = ("poya",)
    store_keywords = ("寶雅", "poya")
    biggo_prefixes = ("寶雅",)
    feebee_prefixes = ("寶雅",)
    promo_label = "寶雅生活百貨（聚合索引）"


class WatsonsAdapter(_PhysicalIndexAdapter):
    store_id = "watsons"
    store_name = "屈臣氏"
    free_shipping_threshold = 450
    default_shipping_note = "屈臣氏網購滿 $450 免運（門市快速取貨免運）"
    feebee_providers = ("watsons",)
    store_keywords = ("屈臣氏", "watsons")
    biggo_prefixes = ("屈臣氏",)
    feebee_prefixes = ("屈臣氏",)
    promo_label = "屈臣氏藥妝（聚合索引）"


class CosmedAdapter(_PhysicalIndexAdapter):
    store_id = "cosmed"
    store_name = "康是美"
    free_shipping_threshold = 499
    default_shipping_note = "康是美網購滿 $499 免運（支援 7-11 取貨）"
    feebee_providers = ("cosmed",)
    store_keywords = ("康是美", "cosmed")
    biggo_prefixes = ("康是美",)
    feebee_prefixes = ("康是美",)
    promo_label = "康是美藥妝（聚合索引）"


class CommunityRetailAdapter(_PhysicalIndexAdapter):
    store_id = "community"
    store_name = "美廉社 / 小北"
    free_shipping_threshold = 499
    default_shipping_note = "社區超市與五金百貨（依門市或外送平台為準）"
    feebee_providers = ("simplemart", "showba")
    store_keywords = ("美廉社", "小北百貨", "小北", "佳瑪", "光南", "寶家")
    biggo_prefixes = ("美廉社", "小北百貨")
    feebee_prefixes = ("美廉社",)
    promo_label = "社區賣場 / 百貨（聚合索引）"


class ConvenienceStoreAdapter(_PhysicalIndexAdapter):
    store_id = "cvs"
    store_name = "7-11 / 全家"
    free_shipping_threshold = 399
    default_shipping_note = "超商 i預購 / 全家行動購（多享門市取貨免運）"
    feebee_providers = ("7net", "ishopping", "familymart", "fami")
    store_keywords = ("7-11", "7-eleven", "i預購", "全家行動購", "全家", "萊爾富")
    biggo_prefixes = ("i預購", "全家行動購")
    feebee_prefixes = ("全家",)
    promo_label = "超商實體通路（聚合索引）"
