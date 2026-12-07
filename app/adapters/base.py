from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import random
import re
import ssl
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional
from urllib.parse import parse_qs, quote, unquote, urlparse

import httpx
from bs4 import BeautifulSoup

from app.models import ProductItem, SourceMode, StoreCategory, StoreStatus

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_SECONDS = 10.0

BatchCallback = Callable[[list[ProductItem]], Awaitable[None]]

USER_AGENTS: tuple[str, ...] = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
)

VIEWPORTS: tuple[dict[str, int], ...] = (
    {"width": 1366, "height": 768},
    {"width": 1440, "height": 900},
    {"width": 1536, "height": 864},
    {"width": 1920, "height": 1080},
)

SOURCE_LABELS: dict[SourceMode, str] = {
    SourceMode.LIVE_DIRECT: "直連即時",
    SourceMode.AGGREGATED_FALLBACK: "聚合索引",
    SourceMode.RATE_LIMITED: "通路暫時受限",
    SourceMode.TIMEOUT: "查詢逾時",
    SourceMode.ERROR: "通路暫時受限",
}


def stable_id(prefix: str, value: str) -> str:
    digest = hashlib.md5(value.encode("utf-8")).hexdigest()[:12]
    return f"{prefix}_{digest}"


def random_headers(extra: Optional[dict[str, str]] = None) -> dict[str, str]:
    headers = {
        "User-Agent": random.choice(USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
        "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
    }
    if extra:
        headers.update(extra)
    return headers


def _build_ssl_and_proxy() -> tuple[Optional[str], bool | ssl.SSLContext]:
    proxy = (
        os.environ.get("HTTPS_PROXY")
        or os.environ.get("https_proxy")
        or os.environ.get("HTTP_PROXY")
        or os.environ.get("http_proxy")
    )
    cafile = os.environ.get("SSL_CERT_FILE") or os.environ.get("REQUESTS_CA_BUNDLE")
    verify: bool | ssl.SSLContext = True
    if cafile and os.path.exists(cafile):
        verify = ssl.create_default_context(cafile=cafile)
    return (proxy or None), verify


class SharedHttpPool:
    """全域共享的 httpx.AsyncClient 連線池，複用 TCP/TLS 連線大幅降低延遲。"""

    def __init__(self) -> None:
        self._client: Optional[httpx.AsyncClient] = None
        self._lock = asyncio.Lock()

    async def get_client(self) -> httpx.AsyncClient:
        if self._client is not None and not self._client.is_closed:
            return self._client
        async with self._lock:
            if self._client is not None and not self._client.is_closed:
                return self._client
            proxy, verify = _build_ssl_and_proxy()
            self._client = httpx.AsyncClient(
                headers=random_headers(),
                follow_redirects=True,
                timeout=httpx.Timeout(6.0, connect=2.5),
                limits=httpx.Limits(max_connections=80, max_keepalive_connections=30),
                http2=True,
                proxy=proxy,
                trust_env=False,
                verify=verify,
            )
            return self._client

    async def close(self) -> None:
        async with self._lock:
            if self._client is not None and not self._client.is_closed:
                try:
                    await self._client.aclose()
                except Exception:
                    pass
            self._client = None


http_pool = SharedHttpPool()


def create_http_client(
    timeout: float = 4.5,
    http2: bool = True,
    extra_headers: Optional[dict[str, str]] = None,
) -> httpx.AsyncClient:
    """建立獨立的 httpx.AsyncClient（相容舊呼叫端）。"""
    proxy, verify = _build_ssl_and_proxy()
    return httpx.AsyncClient(
        headers=random_headers(extra_headers),
        follow_redirects=True,
        timeout=httpx.Timeout(timeout, connect=min(2.5, timeout)),
        http2=http2,
        proxy=proxy,
        trust_env=False,
        verify=verify,
    )


class PlaywrightPool:
    """全域共享的 Playwright Chromium 瀏覽器管理池，支援隱匿模式與隨機指紋。"""

    def __init__(self) -> None:
        self._playwright = None
        self._browser = None
        self._lock = asyncio.Lock()

    async def _ensure_browser(self):
        if self._browser is not None:
            return self._browser
        async with self._lock:
            if self._browser is not None:
                return self._browser
            from playwright.async_api import async_playwright

            self._playwright = await async_playwright().start()
            self._browser = await self._playwright.chromium.launch(
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-blink-features=AutomationControlled",
                ],
            )
            return self._browser

    async def fetch_html(
        self,
        url: str,
        wait_selector: Optional[str] = None,
        timeout_ms: int = 4800,
        wait_extra_ms: int = 350,
        mobile: bool = False,
    ) -> str:
        browser = await self._ensure_browser()
        has_proxy = bool(os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY"))
        if mobile:
            ua = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
            viewport = {"width": 390, "height": 844}
        else:
            ua = random.choice(USER_AGENTS)
            viewport = random.choice(VIEWPORTS)

        context = await browser.new_context(
            user_agent=ua,
            viewport=viewport,
            locale="zh-TW",
            timezone_id="Asia/Taipei",
            ignore_https_errors=has_proxy,
        )
        await context.add_init_script(
            """
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
            Object.defineProperty(navigator, 'languages', { get: () => ['zh-TW', 'zh', 'en-US', 'en'] });
            """
        )
        try:
            page = await context.new_page()
            await page.route(
                "**/*",
                lambda route: route.abort()
                if route.request.resource_type in ("font", "media", "image")
                else route.continue_(),
            )
            await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            if wait_selector:
                try:
                    await page.wait_for_selector(wait_selector, timeout=max(1200, timeout_ms - 1000))
                except Exception:
                    pass
            if wait_extra_ms > 0:
                await page.wait_for_timeout(wait_extra_ms)
            return await page.content()
        finally:
            await context.close()

    async def close(self) -> None:
        async with self._lock:
            if self._browser is not None:
                try:
                    await self._browser.close()
                except Exception:
                    pass
                self._browser = None
            if self._playwright is not None:
                try:
                    await self._playwright.stop()
                except Exception:
                    pass
                self._playwright = None


playwright_pool = PlaywrightPool()


@dataclass
class AdapterResult:
    store_id: str
    store_name: str
    store_category: StoreCategory
    items: list[ProductItem] = field(default_factory=list)
    source_mode: SourceMode = SourceMode.LIVE_DIRECT
    status: str = "success"  # success | fallback | blocked | timeout | error
    elapsed_ms: int = 0
    message: Optional[str] = None

    def to_store_status(self) -> StoreStatus:
        return StoreStatus(
            store_id=self.store_id,
            store_name=self.store_name,
            store_category=self.store_category,
            status=self.status,
            source_mode=self.source_mode,
            source_label=SOURCE_LABELS.get(self.source_mode, "直連即時"),
            count=len(self.items),
            elapsed_ms=self.elapsed_ms,
            message=self.message,
        )


class BaseStoreAdapter(ABC):
    """台灣即時比價通路適配器抽象基底類別。"""

    store_id: str
    store_name: str
    store_category: StoreCategory
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    free_shipping_threshold: Optional[int] = None
    default_shipping_note: Optional[str] = None

    def __init__(self) -> None:
        self._last_source_mode: SourceMode = SourceMode.LIVE_DIRECT
        self._last_message: Optional[str] = None

    def _set_run_meta(self, mode: SourceMode, message: Optional[str] = None) -> None:
        self._last_source_mode = mode
        self._last_message = message

    @abstractmethod
    async def search(
        self,
        keyword: str,
        on_batch: Optional[BatchCallback] = None,
    ) -> list[ProductItem]:
        """搜尋指定關鍵字並回傳商品清單，支援透過 on_batch 分批即時推播。"""
        raise NotImplementedError

    async def safe_search(
        self,
        keyword: str,
        on_batch: Optional[BatchCallback] = None,
    ) -> AdapterResult:
        """
        執行單一通路搜尋並套用超時保護。
        若在逾時前已透過 on_batch 收到部分商品，則保留已抓到的商品而非丟棄。
        """
        self._last_source_mode = SourceMode.LIVE_DIRECT
        self._last_message = None
        started = time.perf_counter()
        collected: list[ProductItem] = []

        async def _wrapped_batch(batch: list[ProductItem]) -> None:
            if not batch:
                return
            collected.extend(batch)
            if on_batch is not None:
                await on_batch(batch)

        try:
            items = await asyncio.wait_for(
                self.search(keyword, on_batch=_wrapped_batch),
                timeout=self.timeout_seconds,
            )
            elapsed_ms = int((time.perf_counter() - started) * 1000)

            mode = self._last_source_mode
            if mode == SourceMode.RATE_LIMITED and not items:
                status = "blocked"
            elif mode == SourceMode.AGGREGATED_FALLBACK:
                status = "fallback" if items else "blocked"
                if not items:
                    mode = SourceMode.RATE_LIMITED
            elif not items and self._last_message and ("受限" in self._last_message or "403" in self._last_message):
                status = "blocked"
                mode = SourceMode.RATE_LIMITED
            else:
                status = "success"

            return AdapterResult(
                store_id=self.store_id,
                store_name=self.store_name,
                store_category=self.store_category,
                items=items,
                source_mode=mode,
                status=status,
                elapsed_ms=elapsed_ms,
                message=self._last_message,
            )
        except asyncio.TimeoutError:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            logger.warning("[%s] 搜尋超時 (>%.1fs): %s (已收集 %d 筆)", self.store_id, self.timeout_seconds, keyword, len(collected))
            if collected:
                mode = self._last_source_mode
                status = "fallback" if mode == SourceMode.AGGREGATED_FALLBACK else "success"
                return AdapterResult(
                    store_id=self.store_id,
                    store_name=self.store_name,
                    store_category=self.store_category,
                    items=collected,
                    source_mode=mode,
                    status=status,
                    elapsed_ms=elapsed_ms,
                    message=f"部分頁數逾時，已保留 {len(collected)} 筆商品",
                )
            return AdapterResult(
                store_id=self.store_id,
                store_name=self.store_name,
                store_category=self.store_category,
                items=[],
                source_mode=SourceMode.TIMEOUT,
                status="timeout",
                elapsed_ms=elapsed_ms,
                message=f"連線逾時（>{int(self.timeout_seconds)}秒）",
            )
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            logger.warning("[%s] 搜尋發生例外 (%s): %s", self.store_id, type(exc).__name__, exc)
            if collected:
                return AdapterResult(
                    store_id=self.store_id,
                    store_name=self.store_name,
                    store_category=self.store_category,
                    items=collected,
                    source_mode=self._last_source_mode,
                    status="success",
                    elapsed_ms=elapsed_ms,
                    message=f"已取得 {len(collected)} 筆商品",
                )
            return AdapterResult(
                store_id=self.store_id,
                store_name=self.store_name,
                store_category=self.store_category,
                items=[],
                source_mode=SourceMode.RATE_LIMITED,
                status="error",
                elapsed_ms=elapsed_ms,
                message=f"通路暫時受限（{type(exc).__name__}）",
            )


def extract_price_number(raw: object) -> Optional[float]:
    """從 '$1,020' 或 '201 ~ 846' 提取數值價格（取最低或主價格）。"""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if val > 0 else None
    text = str(raw).replace(",", "")
    m = re.search(r"(\d+(?:\.\d+)?)", text)
    if not m:
        return None
    val = float(m.group(1))
    return val if val > 0 else None


class AggregatorIndexCache:
    """
    對台灣公開比價索引（Feebee 飛比 / BigGo）進行多頁併發抓取、請求合併與短暫快取（TTL 45 秒），
    避免同一輪多通路同時重複抓取相同頁面。
    """

    def __init__(self) -> None:
        self._inflight: dict[str, asyncio.Task[list[dict]]] = {}
        self._cache: dict[str, tuple[float, list[dict]]] = {}
        self._feebee_sem = asyncio.Semaphore(2)
        self._biggo_sem = asyncio.Semaphore(2)

    async def fetch_feebee_page(self, keyword: str, page: int = 1, timeout: float = 4.2) -> list[dict]:
        key = f"feebee:{keyword}:p{page}"
        now = time.monotonic()
        cached = self._cache.get(key)
        if cached and (now - cached[0]) < 45.0:
            return cached[1]

        task = self._inflight.get(key)
        if task is None:
            task = asyncio.create_task(self._do_fetch_feebee(keyword, page, timeout))
            self._inflight[key] = task

        try:
            data = await task
            if data:
                self._cache[key] = (time.monotonic(), data)
            return data
        finally:
            if self._inflight.get(key) is task:
                self._inflight.pop(key, None)

    async def fetch_feebee(self, keyword: str, timeout: float = 4.2, pages: int = 1) -> list[dict]:
        if pages <= 1:
            return await self.fetch_feebee_page(keyword, page=1, timeout=timeout)
        results = await asyncio.gather(
            *[self.fetch_feebee_page(keyword, page=p, timeout=timeout) for p in range(1, pages + 1)]
        )
        return [row for batch in results for row in batch]

    async def _do_fetch_feebee(self, keyword: str, page: int, timeout: float) -> list[dict]:
        url = f"https://feebee.com.tw/s/{quote(keyword)}/"
        if page > 1:
            url += f"?page={page}"
        try:
            client = await http_pool.get_client()
            resp = await client.get(url, headers=random_headers(), timeout=timeout)
            if resp.status_code != 200:
                return []
            soup = BeautifulSoup(resp.text, "lxml")
            results: list[dict] = []
            for li in soup.select("li.js-item-container"):
                title = (li.get("data-title") or "").strip()
                price = extract_price_number(li.get("data-price"))
                provider = (li.get("data-provider") or "").strip().lower()
                store = (li.get("data-store") or "").strip()
                rd_url = (li.get("data-url") or "").strip()
                item_id = (li.get("data-id") or "").strip()

                img = li.select_one("img")
                img_url = None
                if img:
                    img_url = img.get("data-src") or img.get("src")
                    if img_url and img_url.startswith("//"):
                        img_url = "https:" + img_url

                if title and price and rd_url:
                    results.append(
                        {
                            "id": item_id or stable_id("fb", rd_url),
                            "title": title,
                            "price": price,
                            "provider": provider,
                            "store": store,
                            "url": rd_url,
                            "image_url": img_url,
                        }
                    )
            return results
        except Exception as exc:
            logger.debug("Feebee fetch failed for %s p%d: %s", keyword, page, exc)
            return []

    async def fetch_biggo_page(self, query: str, page: int = 1, timeout: float = 4.2) -> list[dict]:
        key = f"biggo:{query}:p{page}"
        now = time.monotonic()
        cached = self._cache.get(key)
        if cached and (now - cached[0]) < 45.0:
            return cached[1]

        task = self._inflight.get(key)
        if task is None:
            task = asyncio.create_task(self._do_fetch_biggo(query, page, timeout))
            self._inflight[key] = task

        try:
            data = await task
            if data:
                self._cache[key] = (time.monotonic(), data)
            return data
        finally:
            if self._inflight.get(key) is task:
                self._inflight.pop(key, None)

    async def fetch_biggo(self, query: str, timeout: float = 4.2, pages: int = 1) -> list[dict]:
        if pages <= 1:
            return await self.fetch_biggo_page(query, page=1, timeout=timeout)
        results = await asyncio.gather(
            *[self.fetch_biggo_page(query, page=p, timeout=timeout) for p in range(1, pages + 1)]
        )
        return [row for batch in results for row in batch]

    async def _do_fetch_biggo(self, query: str, page: int, timeout: float) -> list[dict]:
        url = f"https://biggo.com.tw/s/{quote(query)}/"
        if page > 1:
            url += f"?p={page}"
        try:
            client = await http_pool.get_client()
            resp = await client.get(url, headers=random_headers(), timeout=timeout)
            if resp.status_code != 200:
                return []
            soup = BeautifulSoup(resp.text, "lxml")
            results: list[dict] = []
            for row in soup.select('[class*="ProductItemListPC_product-row"]'):
                title_a = row.select_one('[class*="product-title"] a')
                if not title_a:
                    continue
                title = (title_a.get("title") or title_a.get_text(strip=True)).strip()
                href = title_a.get("href") or ""

                store_code = ""
                target_url = f"https://biggo.com.tw{href}" if href.startswith("/") else href
                if href:
                    parsed = urlparse(href)
                    qs = parse_qs(parsed.query)
                    store_code = (qs.get("i") or [""])[0]
                    purl = (qs.get("purl") or [""])[0]
                    if purl and purl.startswith(("http://", "https://")):
                        target_url = unquote(purl)

                price_el = row.select_one('[class*="product-price"]')
                price = extract_price_number(price_el.get_text(" ", strip=True) if price_el else "")

                store_el = row.select_one('[class*="StoreName_store"]')
                store_name = store_el.get_text(" ", strip=True) if store_el else ""
                if not store_code and store_el and store_el.get("href"):
                    qs2 = parse_qs(urlparse(store_el["href"]).query)
                    store_code = (qs2.get("i") or [""])[0]

                img = row.select_one('[class*="product-img-wrap"] img')
                img_url = img.get("src") if img else None
                if img_url and img_url.startswith("data:"):
                    img_url = None

                if title and price and target_url:
                    results.append(
                        {
                            "id": stable_id(f"bg_{store_code or 'tw'}", target_url),
                            "title": title,
                            "price": price,
                            "store_code": store_code,
                            "store": store_name,
                            "url": target_url,
                            "image_url": img_url,
                        }
                    )
            return results
        except Exception as exc:
            logger.debug("BigGo fetch failed for %s p%d: %s", query, page, exc)
            return []


aggregator_index = AggregatorIndexCache()
