from __future__ import annotations

from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field


class StoreCategory(str, Enum):
    HYPERMARKET = "hypermarket"  # 量販超市：家樂福、全聯、大潤發、愛買
    ECOMMERCE = "ecommerce"      # 電商平台：PChome、momo、蝦皮


class SourceMode(str, Enum):
    LIVE_DIRECT = "live_direct"              # 直連即時
    AGGREGATED_FALLBACK = "aggregated_fallback"  # 聚合索引
    RATE_LIMITED = "rate_limited"            # 通路暫時受限
    TIMEOUT = "timeout"                      # 查詢超時
    ERROR = "error"                          # 發生錯誤


class UnitType(str, Enum):
    VOLUME = "volume"  # 液體 (基準: 100ml)
    WEIGHT = "weight"  # 固體 (基準: 100g)
    COUNT = "count"    # 計數 (基準: 1單位, e.g. 抽/顆/入)


class UnitSpec(BaseModel):
    unit_type: UnitType
    total_amount: float = Field(..., description="總基礎數量（ml、g 或 計數）")
    base_unit: str = Field(..., description="正規化基礎單位：ml / g / 抽 / 顆 / 入 等")
    unit_label: str = Field(..., description="單價顯示單位：元/100ml、元/100g、元/抽 等")
    unit_price: float = Field(..., description="換算後單位單價")
    breakdown: str = Field(..., description="解析明細，例如 '1000ml × 6入 = 6000ml'")


class ProductItem(BaseModel):
    id: str
    title: str
    price: float
    original_price: Optional[float] = None
    store_id: str
    store_name: str
    store_category: StoreCategory
    source_mode: SourceMode = SourceMode.LIVE_DIRECT
    url: str
    image_url: Optional[str] = None
    in_stock: bool = True
    promo_text: Optional[str] = None
    shipping_note: Optional[str] = None
    free_shipping_threshold: Optional[int] = None
    unit_spec: Optional[UnitSpec] = None
    unit_price: Optional[float] = None
    unit_label: Optional[str] = None
    relevance_score: float = 1.0


class StoreStatus(BaseModel):
    store_id: str
    store_name: str
    store_category: StoreCategory
    status: str  # "pending" | "success" | "fallback" | "blocked" | "timeout" | "error"
    source_mode: SourceMode
    source_label: str  # "直連即時" | "聚合索引" | "通路暫時受限"
    count: int = 0
    elapsed_ms: int = 0
    message: Optional[str] = None


class SearchResponse(BaseModel):
    query: str
    cached: bool = False
    cache_age_seconds: Optional[int] = None
    elapsed_ms: int
    total_items: int
    stores: list[StoreStatus]
    items: list[ProductItem]


class PriceHistoryPoint(BaseModel):
    recorded_at: str
    min_price: float
    min_unit_price: Optional[float] = None
    unit_label: Optional[str] = None
    store_name: str
    product_title: str
