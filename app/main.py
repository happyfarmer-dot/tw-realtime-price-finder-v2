from __future__ import annotations

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app.adapters import get_all_adapters
from app.adapters.base import http_pool, playwright_pool
from app.db.cache import price_db
from app.engine.aggregator import aggregator
from app.models import PriceHistoryPoint, ProductItem, SearchResponse, StoreStatus

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("tw_price_finder")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND_DIR = os.path.join(BASE_DIR, "frontend")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await price_db.init_db()
    logger.info("TW-RealTime-Price-Finder initialized (SQLite cache & HTTP pool ready)")
    try:
        yield
    finally:
        await http_pool.close()
        await playwright_pool.close()
        logger.info("HTTP pool and Playwright pool closed cleanly")


app = FastAPI(
    title="TW-RealTime-Price-Finder 台灣即時商品比價系統",
    description="高併發即時比價與單位成本自動換算引擎",
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

if os.path.isdir(FRONTEND_DIR):
    app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")


@app.get("/", include_in_schema=False)
async def serve_index():
    return FileResponse(os.path.join(FRONTEND_DIR, "index.html"))


@app.get("/styles.css", include_in_schema=False)
async def serve_styles():
    return FileResponse(os.path.join(FRONTEND_DIR, "styles.css"))


@app.get("/app.js", include_in_schema=False)
async def serve_app_js():
    return FileResponse(os.path.join(FRONTEND_DIR, "app.js"))


@app.get("/browser-engine.js", include_in_schema=False)
async def serve_browser_engine_js():
    return FileResponse(os.path.join(FRONTEND_DIR, "browser-engine.js"))


@app.get("/api/health")
async def health_check() -> dict:
    return {"status": "ok", "service": "TW-RealTime-Price-Finder", "version": "2.0.0"}


@app.get("/api/stores")
async def list_stores() -> list[dict]:
    return [
        {
            "store_id": a.store_id,
            "store_name": a.store_name,
            "store_category": a.store_category.value,
            "free_shipping_threshold": a.free_shipping_threshold,
            "default_shipping_note": a.default_shipping_note,
        }
        for a in get_all_adapters()
    ]


@app.get("/api/search", response_model=SearchResponse)
async def api_search(
    q: str = Query(..., min_length=1, max_length=80, description="商品搜尋關鍵字"),
    sort: str = Query("unit", pattern="^(unit|total|relevance)$", description="排序模式：unit=單位單價最低，total=總價最低，relevance=綜合相關度"),
    category: str = Query("all", pattern="^(all|hypermarket|ecommerce)$", description="通路分類篩選"),
    refresh: bool = Query(False, description="是否略過 15 分鐘快取強制即時抓取"),
) -> SearchResponse:
    return await aggregator.search(
        keyword=q,
        sort_mode=sort,
        category=category,
        force_refresh=refresh,
    )


@app.get("/api/search/stream")
async def api_search_stream(
    q: str = Query(..., min_length=1, max_length=80),
    sort: str = Query("unit", pattern="^(unit|total|relevance)$"),
    category: str = Query("all", pattern="^(all|hypermarket|ecommerce)$"),
    refresh: bool = Query(False),
) -> StreamingResponse:
    """SSE 即時串流推播：各通路狀態、每批商品即時合入（items_batch）與最終完整結果。"""

    async def event_generator() -> AsyncGenerator[str, None]:
        queue: asyncio.Queue[tuple[str, str]] = asyncio.Queue()

        async def on_progress(status: StoreStatus) -> None:
            await queue.put(("store_status", status.model_dump_json()))

        async def on_items(store_id: str, batch: list[ProductItem]) -> None:
            payload = json.dumps(
                {
                    "store_id": store_id,
                    "items": [it.model_dump() for it in batch],
                },
                ensure_ascii=False,
            )
            await queue.put(("items_batch", payload))

        async def run_job() -> None:
            try:
                resp = await aggregator.search(
                    keyword=q,
                    sort_mode=sort,
                    category=category,
                    force_refresh=refresh,
                    on_progress=on_progress,
                    on_items=on_items,
                )
                await queue.put(("result", resp.model_dump_json()))
            except Exception as exc:
                await queue.put(("error", json.dumps({"detail": str(exc)}, ensure_ascii=False)))
            finally:
                await queue.put(("done", "{}"))

        task = asyncio.create_task(run_job())
        try:
            while True:
                event_name, payload = await queue.get()
                yield f"event: {event_name}\ndata: {payload}\n\n"
                if event_name == "done":
                    break
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.websocket("/ws/search")
async def ws_search(websocket: WebSocket) -> None:
    """WebSocket 雙向即時串流比價端點。"""
    await websocket.accept()
    try:
        while True:
            raw_msg = await websocket.receive_text()
            try:
                req = json.loads(raw_msg)
            except json.JSONDecodeError:
                req = {"q": raw_msg}

            q = str(req.get("q") or "").strip()
            if not q:
                await websocket.send_json({"type": "error", "detail": "請輸入商品關鍵字"})
                continue

            sort_mode = req.get("sort", "unit")
            category = req.get("category", "all")
            refresh = bool(req.get("refresh", False))

            async def on_progress(status: StoreStatus) -> None:
                await websocket.send_json({"type": "store_status", "data": status.model_dump()})

            async def on_items(store_id: str, batch: list[ProductItem]) -> None:
                await websocket.send_json(
                    {
                        "type": "items_batch",
                        "data": {"store_id": store_id, "items": [it.model_dump() for it in batch]},
                    }
                )

            resp = await aggregator.search(
                keyword=q,
                sort_mode=sort_mode,
                category=category,
                force_refresh=refresh,
                on_progress=on_progress,
                on_items=on_items,
            )
            await websocket.send_json({"type": "result", "data": resp.model_dump()})
    except WebSocketDisconnect:
        return


@app.get("/api/history", response_model=list[PriceHistoryPoint])
async def api_history(
    q: str = Query(..., min_length=1, max_length=80),
    limit: int = Query(30, ge=1, le=100),
) -> list[PriceHistoryPoint]:
    return await price_db.get_price_history(q, limit=limit)
