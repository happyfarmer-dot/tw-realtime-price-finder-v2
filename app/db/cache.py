from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone, timedelta
from typing import Optional

import aiosqlite

from app.engine.unit_parser import normalize_text
from app.models import PriceHistoryPoint, SearchResponse

DEFAULT_DB_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "data",
    "price_finder.db",
)

CACHE_TTL_SECONDS = 15 * 60  # 15 分鐘即時查詢快取
TW_TZ = timezone(timedelta(hours=8))


class PriceCacheDB:
    def __init__(self, db_path: str = DEFAULT_DB_PATH) -> None:
        self.db_path = db_path
        self._initialized = False

    def _normalize_key(self, query: str) -> str:
        return " ".join(normalize_text(query).lower().split())

    async def init_db(self) -> None:
        if self._initialized:
            return
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS search_cache (
                    query_key TEXT PRIMARY KEY,
                    raw_query TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS price_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    query_key TEXT NOT NULL,
                    store_id TEXT NOT NULL,
                    store_name TEXT NOT NULL,
                    product_title TEXT NOT NULL,
                    min_price REAL NOT NULL,
                    min_unit_price REAL,
                    unit_label TEXT,
                    recorded_at TEXT NOT NULL
                )
                """
            )
            await db.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_history_query_time
                ON price_history (query_key, recorded_at)
                """
            )
            await db.commit()
        self._initialized = True

    async def get_cached_search(self, query: str) -> Optional[SearchResponse]:
        await self.init_db()
        key = self._normalize_key(query)
        now = time.time()
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT payload_json, created_at FROM search_cache WHERE query_key = ?",
                (key,),
            ) as cursor:
                row = await cursor.fetchone()
                if not row:
                    return None
                payload_json, created_at = row
                age = now - created_at
                if age > CACHE_TTL_SECONDS:
                    return None
                data = json.loads(payload_json)
                resp = SearchResponse.model_validate(data)
                resp.cached = True
                resp.cache_age_seconds = int(age)
                return resp

    async def save_search_result(self, query: str, response: SearchResponse) -> None:
        await self.init_db()
        key = self._normalize_key(query)
        now = time.time()
        payload = response.model_copy(update={"cached": False, "cache_age_seconds": 0})
        payload_json = payload.model_dump_json()

        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO search_cache (query_key, raw_query, payload_json, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(query_key) DO UPDATE SET
                    raw_query = excluded.raw_query,
                    payload_json = excluded.payload_json,
                    created_at = excluded.created_at
                """,
                (key, query, payload_json, now),
            )

            # 記錄本次查詢的歷史最低價點（同時紀錄最低總價或最低單位價商品）
            if response.items:
                in_stock_items = [it for it in response.items if it.in_stock] or response.items
                unit_items = [it for it in in_stock_items if it.unit_price is not None]
                best_unit = min(unit_items, key=lambda x: x.unit_price) if unit_items else None
                best_total = min(in_stock_items, key=lambda x: x.price)
                chosen = best_unit or best_total

                recorded_at = datetime.now(TW_TZ).strftime("%Y-%m-%d %H:%M:%S")
                await db.execute(
                    """
                    INSERT INTO price_history (
                        query_key, store_id, store_name, product_title,
                        min_price, min_unit_price, unit_label, recorded_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        key,
                        chosen.store_id,
                        chosen.store_name,
                        chosen.title,
                        best_total.price,
                        best_unit.unit_price if best_unit else None,
                        best_unit.unit_label if best_unit else None,
                        recorded_at,
                    ),
                )
            await db.commit()

    async def get_price_history(self, query: str, limit: int = 30) -> list[PriceHistoryPoint]:
        await self.init_db()
        key = self._normalize_key(query)
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                """
                SELECT recorded_at, min_price, min_unit_price, unit_label, store_name, product_title
                FROM price_history
                WHERE query_key = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (key, limit),
            ) as cursor:
                rows = await cursor.fetchall()
        points = [
            PriceHistoryPoint(
                recorded_at=r[0],
                min_price=r[1],
                min_unit_price=r[2],
                unit_label=r[3],
                store_name=r[4],
                product_title=r[5],
            )
            for r in reversed(rows)
        ]
        return points


price_db = PriceCacheDB()
