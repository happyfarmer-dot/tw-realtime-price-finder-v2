from __future__ import annotations

import asyncio
from typing import Optional
from urllib.parse import quote

from bs4 import BeautifulSoup

from app.adapters.base import (
    BaseStoreAdapter,
    BatchCallback,
    aggregator_index,
    extract_price_number,
    http_pool,
    playwright_pool,
    random_headers,
)
from app.engine.unit_parser import parse_unit_info
from app.models import ProductItem, SourceMode, StoreCategory


class CarrefourAdapter(BaseStoreAdapter):
    store_id = "carrefour"
    store_name = "家樂福線上購物"
    store_category = StoreCategory.HYPERMARKET
    timeout_seconds = 9.5
    free_shipping_threshold = 800
    default_shipping_note = "家樂福常溫滿 $800 / 快速配滿 $499 免運"

    BASE_URL = "https://online.carrefour.com.tw"
    FALLBACK_HOST = "https://online.uni-prosperity.com.tw"
    PAGE_STARTS = (0, 24, 48, 72)  # 4 頁併發，約 96~100 筆

    async def search(
        self,
        keyword: str,
        on_batch: Optional[BatchCallback] = None,
    ) -> list[ProductItem]:
        client = await http_pool.get_client()
        seen_pids: set[str] = set()
        all_items: list[ProductItem] = []

        async def _fetch_offset(start: int) -> list[ProductItem]:
            url = f"{self.BASE_URL}/zh/search/?q={quote(keyword)}"
            if start > 0:
                url += f"&start={start}&sz=24"
            try:
                resp = await client.get(url, headers=random_headers(), timeout=4.0)
                if resp.status_code != 200 or "gtm-product-alink" not in resp.text:
                    return []
                batch = self._parse_carrefour_html(resp.text, seen_pids)
                if batch:
                    all_items.extend(batch)
                    if on_batch is not None:
                        await on_batch(batch)
                return batch
            except Exception:
                return []

        # 1. 多頁併發直連 httpx
        await asyncio.gather(*[_fetch_offset(st) for st in self.PAGE_STARTS])
        if all_items:
            self._set_run_meta(SourceMode.LIVE_DIRECT, f"取得 {len(all_items)} 筆直連商品")
            return all_items

        # 2. 若直連受 WAF 阻擋，先快速查飛比聚合索引（多頁）即時回傳
        fb_rows = await aggregator_index.fetch_feebee(keyword, timeout=3.5, pages=3)
        fallback_items: list[ProductItem] = []
        seen_fb: set[str] = set()
        for row in fb_rows:
            if row["provider"] == "cec" or "家樂福" in row["store"] or "萬家福" in row["store"]:
                if row["id"] in seen_fb:
                    continue
                seen_fb.add(row["id"])
                price = row["price"]
                spec = parse_unit_info(row["title"], price)
                fallback_items.append(
                    ProductItem(
                        id=f"carrefour_{row['id']}",
                        title=row["title"],
                        price=price,
                        store_id=self.store_id,
                        store_name=self.store_name,
                        store_category=self.store_category,
                        source_mode=SourceMode.AGGREGATED_FALLBACK,
                        url=row["url"],
                        image_url=row.get("image_url"),
                        in_stock=True,
                        promo_text="聚合索引備援",
                        shipping_note=self._shipping_hint(price),
                        free_shipping_threshold=self.free_shipping_threshold,
                        unit_spec=spec,
                        unit_price=spec.unit_price if spec else None,
                        unit_label=spec.unit_label if spec else None,
                    )
                )
        if fallback_items:
            if on_batch is not None:
                await on_batch(fallback_items)
            self._set_run_meta(SourceMode.AGGREGATED_FALLBACK, "直連受限，改採聚合索引")
            return fallback_items

        # 3. 最後防線：Playwright 無頭瀏覽器
        try:
            search_url = f"{self.BASE_URL}/zh/search/?q={quote(keyword)}"
            html = await playwright_pool.fetch_html(
                search_url,
                wait_selector="a.gtm-product-alink",
                timeout_ms=4200,
                wait_extra_ms=300,
            )
            pw_items = self._parse_carrefour_html(html, seen_pids)
            if pw_items:
                if on_batch is not None:
                    await on_batch(pw_items)
                self._set_run_meta(SourceMode.LIVE_DIRECT, "Playwright 無頭擷取")
                return pw_items
        except Exception:
            pass

        self._set_run_meta(SourceMode.RATE_LIMITED, "家樂福防護阻擋或查無符合商品")
        return []

    def _parse_carrefour_html(self, html: str, seen_pids: set[str]) -> list[ProductItem]:
        soup = BeautifulSoup(html, "lxml")
        anchors = soup.select("a.gtm-product-alink")
        items: list[ProductItem] = []

        for a in anchors:
            pid = (a.get("data-pid") or "").strip()
            title = (a.get("data-name") or "").strip()
            price = extract_price_number(a.get("data-price"))
            base_price = extract_price_number(a.get("data-baseprice"))
            if not pid or pid in seen_pids or not title or not price:
                continue
            seen_pids.add(pid)

            if base_price and base_price <= price:
                base_price = None

            href = (a.get("href") or "").strip()
            if href.startswith("/"):
                prod_url = f"{self.FALLBACK_HOST}{href}"
            elif href.startswith("http"):
                prod_url = href
            else:
                prod_url = f"{self.FALLBACK_HOST}/zh/search/?q={quote(title)}"

            img = a.select_one("img")
            img_url = None
            if img:
                candidate = img.get("data-src") or img.get("src") or ""
                if candidate and "skeleton-loading" not in candidate:
                    img_url = (
                        f"{self.FALLBACK_HOST}{candidate}" if candidate.startswith("/") else candidate
                    )

            variant = (a.get("data-variant") or "").strip()
            available_raw = (a.get("data-ifavailable") or "true").strip().lower()
            in_stock = available_raw != "false"

            spec = parse_unit_info(title, price, extra_spec=variant)
            promo = None
            if base_price and base_price > price:
                promo = f"原價 ${int(base_price)} 特惠"

            items.append(
                ProductItem(
                    id=f"carrefour_{pid}",
                    title=title,
                    price=price,
                    original_price=base_price,
                    store_id=self.store_id,
                    store_name=self.store_name,
                    store_category=self.store_category,
                    source_mode=SourceMode.LIVE_DIRECT,
                    url=prod_url,
                    image_url=img_url,
                    in_stock=in_stock,
                    promo_text=promo,
                    shipping_note=self._shipping_hint(price),
                    free_shipping_threshold=self.free_shipping_threshold,
                    unit_spec=spec,
                    unit_price=spec.unit_price if spec else None,
                    unit_label=spec.unit_label if spec else None,
                )
            )

        return items

    def _shipping_hint(self, price: float) -> str:
        if price >= 800:
            return "已達常溫 $800 免運門檻"
        if price >= 499:
            return "已達快速配 $499 免運門檻（常溫宅配需滿 $800）"
        return f"未滿快速配 $499 免運（還差 ${int(499 - price)}）"
