from __future__ import annotations

from app.adapters.amart import AmartFridayAdapter
from app.adapters.base import BaseStoreAdapter
from app.adapters.carrefour import CarrefourAdapter
from app.adapters.momo import MomoAdapter
from app.adapters.pchome import PchomeAdapter
from app.adapters.pxmart_shopee import PxmartAdapter, ShopeeAdapter
from app.adapters.rtmart import RtmartAdapter


def get_all_adapters() -> list[BaseStoreAdapter]:
    return [
        PchomeAdapter(),
        CarrefourAdapter(),
        MomoAdapter(),
        AmartFridayAdapter(),
        PxmartAdapter(),
        ShopeeAdapter(),
        RtmartAdapter(),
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
    "get_all_adapters",
]
