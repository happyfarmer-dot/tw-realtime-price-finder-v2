from __future__ import annotations

from urllib.parse import quote

from bs4 import BeautifulSoup

from app.adapters.base import (
    BaseStoreAdapter,
    aggregator_index,
    create_http_client,
    extract_price_number,
    playwright_pool,
)
from app.engine.unit_parser import parse_unit_info
from app.models import ProductItem, SourceMode, StoreCategory


class CarrefourAdapter(BaseStoreAdapter):
    store_id = "carrefour"
    store_name = "家樂福線上購物"
    store_category = StoreCategory.HYPERMARKET
    timeout_seconds = 5.8
    free_shipping_threshold = 800
    default_shipping_note = "家樂福常溫滿 $800 / 快速配滿 $499 免運"

    BASE_URL = "https://online.carrefour.com.tw"
    FALLBACK_HOST = "https://online.uni-prosperity.com.tw"

    async def search(self, keyword: str) -> list[ProductItem]:
        search_url = f"{self.BASE_URL}/zh/search/?q={quote(keyword)}"
        html = ""
        used_playwright = False

        # 1. 優先直連 httpx
        try:
            async with create_http_client(timeout=3.8) as client:
                resp = await client.get(search_url)
                if resp.status_code == 200 and "gtm-product-alink" in resp.text:
                    html = resp.text
        except Exception:
            html = ""

        # 2. 若遇 Cloudflare / WAF 阻擋或未渲染，自動降級切換至 Playwright 無頭瀏覽器
        if not html:
            try:
                used_playwright = True
                html = await playwright_pool.fetch_html(
                    search_url,
                    wait_selector="a.gtm-product-alink",
                    timeout_ms=4200,
                    wait_extra_ms=300,
                )
            except Exception:
                html = ""

        items = self._parse_carrefour_html(html) if html else []
        if items:
            note = "Playwright 無頭擷取" if used_playwright else f"取得 {len(items)} 筆直連商品"
            self._set_run_meta(SourceMode.LIVE_DIRECT, note)
            return items

        # 3. 最後防線：若仍受 WAF 阻擋，改由飛比聚合索引過濾萬家福（家樂福線上購物）
        fb_rows = await aggregator_index.fetch_feebee(keyword, timeout=3.0)
        fallback_items: list[ProductItem] = []
        for row in fb_rows:
            if row["provider"] == "cec" or "家樂福" in row["store"] or "萬家福" in row["store"]:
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
            self._set_run_meta(SourceMode.AGGREGATED_FALLBACK, "直連受限，改採聚合索引")
            return fallback_items

        self._set_run_meta(SourceMode.RATE_LIMITED, "家樂福防護阻擋或查無符合商品")
        return []

    def _parse_carrefour_html(self, html: str) -> list[ProductItem]:
        soup = BeautifulSoup(html, "lxml")
        anchors = soup.select("a.gtm-product-alink")
        items: list[ProductItem] = []
        seen_pids: set[str] = set()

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
            if len(items) >= 25:
                break

        return items

    def _shipping_hint(self, price: float) -> str:
        if price >= 800:
            return "已達常溫 $800 免運門檻"
        if price >= 499:
            return "已達快速配 $499 免運門檻（常溫宅配需滿 $800）"
        return f"未滿快速配 $499 免運（還差 ${int(499 - price)}）"
