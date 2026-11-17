from __future__ import annotations

from urllib.parse import quote

from bs4 import BeautifulSoup

from app.adapters.base import (
    BaseStoreAdapter,
    aggregator_index,
    create_http_client,
    extract_price_number,
)
from app.engine.unit_parser import parse_unit_info
from app.models import ProductItem, SourceMode, StoreCategory


class RtmartAdapter(BaseStoreAdapter):
    """
    大潤發（現已整合更名為「大全聯」）適配器：
    先嘗試直連大潤發公開站點；若網域下線或無回應，自動透過台灣比價索引查詢大潤發／大全聯通路商品。
    """

    store_id = "rtmart"
    store_name = "大潤發 / 大全聯"
    store_category = StoreCategory.HYPERMARKET
    timeout_seconds = 5.5
    free_shipping_threshold = 800
    default_shipping_note = "大潤發 / 大全聯線上採買滿 $800 免運（依門市配送為準）"

    DIRECT_SEARCH_URL = "https://online.rt-mart.com.tw/search?keyword={kw}"

    async def search(self, keyword: str) -> list[ProductItem]:
        # 1. 快速直連探測（1.5 秒內確認大潤發站點是否恢復上線）
        direct_items = await self._try_direct(keyword)
        if direct_items:
            self._set_run_meta(SourceMode.LIVE_DIRECT, f"取得 {len(direct_items)} 筆直連商品")
            return direct_items

        # 2. 備援：透過 BigGo 查詢「大全聯」與「大潤發」商品索引
        items: list[ProductItem] = []
        seen_urls: set[str] = set()

        for query_prefix in (f"大全聯 {keyword}", f"大潤發 {keyword}"):
            rows = await aggregator_index.fetch_biggo(query_prefix, timeout=3.2)
            for row in rows:
                store_text = row.get("store", "")
                code = row.get("store_code", "")
                # 僅採納屬於大潤發 / 大全聯或官方直營量販索引項目
                if not (
                    "大潤發" in store_text
                    or "大全聯" in store_text
                    or "大潤發" in row["title"]
                    or "大全聯" in row["title"]
                    or (query_prefix.startswith("大全聯") and code == "tw_ec_pxmart")
                ):
                    continue
                if row["url"] in seen_urls:
                    continue
                seen_urls.add(row["url"])

                price = row["price"]
                spec = parse_unit_info(row["title"], price)
                items.append(
                    ProductItem(
                        id=f"rtmart_{row['id']}",
                        title=row["title"],
                        price=price,
                        store_id=self.store_id,
                        store_name=self.store_name,
                        store_category=self.store_category,
                        source_mode=SourceMode.AGGREGATED_FALLBACK,
                        url=row["url"],
                        image_url=row.get("image_url"),
                        in_stock=True,
                        promo_text="大潤發已整合為大全聯（聚合索引）",
                        shipping_note=self.default_shipping_note,
                        free_shipping_threshold=self.free_shipping_threshold,
                        unit_spec=spec,
                        unit_price=spec.unit_price if spec else None,
                        unit_label=spec.unit_label if spec else None,
                    )
                )
                if len(items) >= 15:
                    break
            if items:
                break

        if items:
            self._set_run_meta(SourceMode.AGGREGATED_FALLBACK, "已整合至大全聯，改採聚合索引")
            return items

        self._set_run_meta(SourceMode.RATE_LIMITED, "大潤發獨立站已下線整合，聚合索引無此商品")
        return []

    async def _try_direct(self, keyword: str) -> list[ProductItem]:
        url = self.DIRECT_SEARCH_URL.format(kw=quote(keyword))
        try:
            async with create_http_client(timeout=1.6) as client:
                resp = await client.get(url)
                if resp.status_code != 200:
                    return []
                soup = BeautifulSoup(resp.text, "lxml")
                items: list[ProductItem] = []
                for idx, card in enumerate(soup.select(".classify_prolistBox, .product-item, .for_product")[:20]):
                    title_el = card.select_one("h5, .for_proname, .product-name, a")
                    price_el = card.select_one(".for_pricebox, .price, .product-price")
                    link_el = card.select_one("a[href]")
                    if not title_el or not price_el or not link_el:
                        continue
                    title = title_el.get_text(" ", strip=True)
                    price = extract_price_number(price_el.get_text(" ", strip=True))
                    if not title or not price:
                        continue
                    href = link_el.get("href") or ""
                    prod_url = f"https://online.rt-mart.com.tw{href}" if href.startswith("/") else href
                    img = card.select_one("img")
                    img_url = img.get("src") if img else None
                    spec = parse_unit_info(title, price)
                    items.append(
                        ProductItem(
                            id=f"rtmart_direct_{idx}",
                            title=title,
                            price=price,
                            store_id=self.store_id,
                            store_name=self.store_name,
                            store_category=self.store_category,
                            source_mode=SourceMode.LIVE_DIRECT,
                            url=prod_url,
                            image_url=img_url,
                            in_stock=True,
                            shipping_note=self.default_shipping_note,
                            free_shipping_threshold=self.free_shipping_threshold,
                            unit_spec=spec,
                            unit_price=spec.unit_price if spec else None,
                            unit_label=spec.unit_label if spec else None,
                        )
                    )
                return items
        except Exception:
            return []
