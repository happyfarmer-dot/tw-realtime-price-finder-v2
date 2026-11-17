from __future__ import annotations

import asyncio
import time
from collections import Counter
from typing import Awaitable, Callable, Optional

from app.adapters import get_all_adapters
from app.adapters.base import AdapterResult, BaseStoreAdapter
from app.db.cache import price_db
from app.engine.unit_parser import compute_relevance, normalize_text
from app.models import (
    ProductItem,
    SearchResponse,
    SourceMode,
    StoreCategory,
    StoreStatus,
    UnitType,
)

ProgressCallback = Callable[[StoreStatus], Awaitable[None]]


def _dominant_unit_signature(items: list[ProductItem]) -> Optional[tuple[UnitType, str]]:
    """
    找出商品集合中最具代表性的單位類型，避免例如「元/100ml」與偶發的「元/罐」混排失真。
    """
    counts: Counter[tuple[UnitType, str]] = Counter()
    for it in items:
        if it.unit_spec is not None:
            # 液體與重量以 unit_type 為基準；計數型以 base_unit（如 抽、顆）區分
            sig_unit = (
                it.unit_spec.base_unit
                if it.unit_spec.unit_type == UnitType.COUNT
                else it.unit_spec.unit_type.value
            )
            counts[(it.unit_spec.unit_type, sig_unit)] += 1
    if not counts:
        return None
    return counts.most_common(1)[0][0]


def sort_products(items: list[ProductItem], sort_mode: str = "unit") -> list[ProductItem]:
    """
    雙模式智慧排序：
    - unit（預設）：單位成本最低優先（同物理維度優先比較，無法解析單位者排於後方）
    - total：總價最低優先
    """
    if sort_mode == "total":
        return sorted(
            items,
            key=lambda it: (
                0 if it.in_stock else 1,
                it.price,
                it.unit_price if it.unit_price is not None else float("inf"),
                -it.relevance_score,
            ),
        )

    dom_sig = _dominant_unit_signature(items)

    def unit_sort_key(it: ProductItem) -> tuple:
        stock_rank = 0 if it.in_stock else 1
        if it.unit_spec is None or it.unit_price is None:
            # 無法解析數量／容量之商品排於可計算單位成本者之後
            return (stock_rank, 2, float("inf"), it.price, -it.relevance_score)

        sig_unit = (
            it.unit_spec.base_unit
            if it.unit_spec.unit_type == UnitType.COUNT
            else it.unit_spec.unit_type.value
        )
        cur_sig = (it.unit_spec.unit_type, sig_unit)
        tier = 0 if (dom_sig is None or cur_sig == dom_sig) else 1
        return (stock_rank, tier, it.unit_price, it.price, -it.relevance_score)

    return sorted(items, key=unit_sort_key)


def filter_and_dedup_items(
    raw_items: list[ProductItem],
    keyword: str,
    category: Optional[str] = None,
) -> list[ProductItem]:
    """套用干擾字詞過濾、關鍵字相關性檢查、通路分類篩選與單通路去重。"""
    seen: set[str] = set()
    filtered: list[ProductItem] = []

    for it in raw_items:
        if category and category != "all":
            if category == StoreCategory.HYPERMARKET.value and it.store_category != StoreCategory.HYPERMARKET:
                continue
            if category == StoreCategory.ECOMMERCE.value and it.store_category != StoreCategory.ECOMMERCE:
                continue

        ok, rel_score = compute_relevance(it.title, keyword)
        if not ok:
            continue

        norm_title = normalize_text(it.title).lower()
        dedup_key = f"{it.store_id}:{norm_title}:{int(it.price)}"
        if dedup_key in seen:
            continue
        seen.add(dedup_key)

        it.relevance_score = rel_score
        filtered.append(it)

    return filtered


class PriceAggregator:
    """高併發跨通路比價調度器（含快取、單路 6s 超時保護、進度推播與智慧排序）。"""

    def __init__(self, adapters: Optional[list[BaseStoreAdapter]] = None) -> None:
        self._adapters = adapters

    def _get_adapters(self) -> list[BaseStoreAdapter]:
        return self._adapters if self._adapters is not None else get_all_adapters()

    async def search(
        self,
        keyword: str,
        sort_mode: str = "unit",
        category: str = "all",
        force_refresh: bool = False,
        on_progress: Optional[ProgressCallback] = None,
    ) -> SearchResponse:
        clean_kw = normalize_text(keyword).strip()
        if not clean_kw:
            return SearchResponse(
                query=keyword,
                elapsed_ms=0,
                total_items=0,
                stores=[],
                items=[],
            )

        # 1. 檢查 15 分鐘 SQLite 快取（除非使用者強制重新整理）
        if not force_refresh:
            cached_resp = await price_db.get_cached_search(clean_kw)
            if cached_resp is not None:
                if on_progress:
                    for st in cached_resp.stores:
                        await on_progress(st)
                filtered_items = filter_and_dedup_items(cached_resp.items, clean_kw, category=category)
                sorted_items = sort_products(filtered_items, sort_mode=sort_mode)
                return cached_resp.model_copy(
                    update={
                        "total_items": len(sorted_items),
                        "items": sorted_items,
                    }
                )

        # 2. 併發派發各通路適配器
        started = time.perf_counter()
        adapters = self._get_adapters()

        # 先發送所有通路的 pending 燈號
        if on_progress:
            for adp in adapters:
                await on_progress(
                    StoreStatus(
                        store_id=adp.store_id,
                        store_name=adp.store_name,
                        store_category=adp.store_category,
                        status="pending",
                        source_mode=SourceMode.LIVE_DIRECT,
                        source_label="查詢中",
                        count=0,
                        elapsed_ms=0,
                        message="正在即時抓取價格...",
                    )
                )

        async def _run_one(adp: BaseStoreAdapter) -> AdapterResult:
            res = await adp.safe_search(clean_kw)
            if on_progress:
                # 在推播進度前先計算該通路通過相關性過濾後的筆數，讓 UI 燈號數字與實際結果一致
                rel_count = len(filter_and_dedup_items(res.items, clean_kw))
                st = res.to_store_status()
                st.count = rel_count
                await on_progress(st)
            return res

        results: list[AdapterResult] = await asyncio.gather(*[_run_one(a) for a in adapters])
        elapsed_ms = int((time.perf_counter() - started) * 1000)

        all_raw_items: list[ProductItem] = []
        store_statuses: list[StoreStatus] = []
        for res in results:
            valid_store_items = filter_and_dedup_items(res.items, clean_kw)
            all_raw_items.extend(valid_store_items)
            st = res.to_store_status()
            st.count = len(valid_store_items)
            store_statuses.append(st)

        # 全通路完整結果先寫入 15 分鐘快取與歷史最低價表
        all_sorted = sort_products(all_raw_items, sort_mode="unit")
        full_response = SearchResponse(
            query=clean_kw,
            cached=False,
            cache_age_seconds=0,
            elapsed_ms=elapsed_ms,
            total_items=len(all_sorted),
            stores=store_statuses,
            items=all_sorted,
        )
        if all_sorted:
            await price_db.save_search_result(clean_kw, full_response)

        # 回傳依使用者請求篩選與排序後的視圖
        view_items = filter_and_dedup_items(all_raw_items, clean_kw, category=category)
        view_sorted = sort_products(view_items, sort_mode=sort_mode)

        return full_response.model_copy(
            update={
                "total_items": len(view_sorted),
                "items": view_sorted,
            }
        )


aggregator = PriceAggregator()
