from __future__ import annotations

from app.adapters.amart import AmartFridayAdapter
from app.adapters.base import BaseStoreAdapter
from app.adapters.carrefour import CarrefourAdapter
from app.adapters.momo import MomoAdapter
from app.adapters.pchome import PchomeAdapter
from app.adapters.pxmart_shopee import PxmartAdapter, ShopeeAdapter
from app.adapters.rtmart import RtmartAdapter
from app.adapters.tw_physical import (
    CommunityRetailAdapter,
    ConvenienceStoreAdapter,
    CosmedAdapter,
    CostcoAdapter,
    PoyaAdapter,
    WatsonsAdapter,
)


def get_all_adapters() -> list[BaseStoreAdapter]:
    return [
        # 線上電商通路
        PchomeAdapter(),
        MomoAdapter(),
        ShopeeAdapter(),
        # 全台實體賣場 / 量販超市 / 藥妝 / 超商
        CarrefourAdapter(),
        PxmartAdapter(),
        AmartFridayAdapter(),
        RtmartAdapter(),
        CostcoAdapter(),
        PoyaAdapter(),
        WatsonsAdapter(),
        CosmedAdapter(),
        CommunityRetailAdapter(),
        ConvenienceStoreAdapter(),
    ]


__all__ = [
    "BaseStoreAdapter",
    "PchomeAdapter",
    "CarrefourAdapter",
    "MomoAdapter",
    "AmartFridayAdapter",
    "PxmartAdapter",
    "ShopeeAdapter",
    "RtmartAdapter",
    "CostcoAdapter",
    "PoyaAdapter",
    "WatsonsAdapter",
    "CosmedAdapter",
    "CommunityRetailAdapter",
    "ConvenienceStoreAdapter",
    "get_all_adapters",
]
