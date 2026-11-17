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


class MomoAdapter(BaseStoreAdapter):
    store_id = "momo"
    store_name = "momo 購物網"
    store_category = StoreCategory.ECOMMERCE
    timeout_seconds = 5.8
    free_shipping_threshold = 490
    default_shipping_note = "momo 多數商品滿 $490 免運（部分箱購享單件免運）"

    SEARCH_API = "https://apisearch.momoshop.com.tw/momoSearchCloud/moec/textSearch"

    async def search(self, keyword: str) -> list[ProductItem]:
        # 1. 優先呼叫 momo 搜尋雲行動/網頁端 API（高速低延遲，並含折後價與庫存欄位）
        items = await self._search_via_api(keyword)
        if items:
            self._set_run_meta(SourceMode.LIVE_DIRECT, f"取得 {len(items)} 筆即時特惠價")
            return items

        # 2. 若 API 受限，切換 Playwright 隱匿行動瀏覽器模式（隨機 UA 與 Viewport）
        try:
            mobile_url = f"https://m.momoshop.com.tw/search.momo?searchKeyword={quote(keyword)}"
            html = await playwright_pool.fetch_html(
                mobile_url,
                wait_selector="li.goodsItemLi, a[href*='goods.momo']",
                timeout_ms=4200,
                wait_extra_ms=400,
                mobile=True,
            )
            pw_items = self._parse_mobile_html(html)
            if pw_items:
                self._set_run_meta(SourceMode.LIVE_DIRECT, "Playwright 隱匿模式擷取")
                return pw_items
        except Exception:
            pass

        # 3. 最後防線：由飛比聚合索引擷取 momo購物網 資料
        fb_rows = await aggregator_index.fetch_feebee(keyword, timeout=3.0)
        fallback_items: list[ProductItem] = []
        for row in fb_rows:
            if row["provider"] == "momoshop" or "momo" in row["store"].lower():
                price = row["price"]
                spec = parse_unit_info(row["title"], price)
                fallback_items.append(
                    ProductItem(
                        id=f"momo_{row['id']}",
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
            self._set_run_meta(SourceMode.AGGREGATED_FALLBACK, "Akamai WAF 觸發，改採聚合索引")
            return fallback_items

        self._set_run_meta(SourceMode.RATE_LIMITED, "momo 暫時受 WAF 阻擋")
        return []

    async def _search_via_api(self, keyword: str) -> list[ProductItem]:
        headers = {
            "Origin": "https://www.momoshop.com.tw",
            "Referer": "https://www.momoshop.com.tw/",
            "Accept": "application/json, text/plain, */*",
        }
        payload = {
            "host": "momoshop",
            "flag": "searchEngine",
            "data": {
                "searchValue": keyword,
                "curPage": "1",
                "priceS": "0",
                "priceE": "9999999",
                "searchType": "1",
            },
        }
        try:
            async with create_http_client(timeout=3.8, extra_headers=headers) as client:
                resp = await client.post(self.SEARCH_API, json=payload)
                if resp.status_code != 200:
                    return []
                data = resp.json()
        except Exception:
            return []

        goods = ((data.get("rtnSearchData") or {}).get("goodsInfoList")) or []
        items: list[ProductItem] = []
        for g in goods[:25]:
            code = str(g.get("goodsCode") or "").strip()
            title = str(g.get("goodsName") or "").strip()
            price = extract_price_number(g.get("SALE_PRICE") or g.get("goodsPrice"))
            if not code or not title or not price:
                continue

            orig_price = extract_price_number(g.get("goodsPriceOri"))
            if orig_price and orig_price <= price:
                orig_price = None

            promo_parts: list[str] = []
            if orig_price and orig_price > price:
                promo_parts.append(f"省 ${int(orig_price - price)}")
            if g.get("useCounpon"):
                promo_parts.append("可用折價券")
            if str(g.get("isSpeedArrive")).lower() == "true":
                promo_parts.append("速達")
            if g.get("onSaleDescription"):
                promo_parts.append(str(g["onSaleDescription"]).strip())

            in_stock = str(g.get("goodsStock", "1")) != "0"
            prod_url = g.get("goodsUrl") or f"https://www.momoshop.com.tw/goods/GoodsDetail.jsp?i_code={code}"
            img_url = g.get("imgUrl") or None
            if not img_url and isinstance(g.get("imgUrlArray"), list) and g["imgUrlArray"]:
                img_url = g["imgUrlArray"][0]

            spec = parse_unit_info(title, price)
            items.append(
                ProductItem(
                    id=f"momo_{code}",
                    title=title,
                    price=price,
                    original_price=orig_price,
                    store_id=self.store_id,
                    store_name=self.store_name,
                    store_category=self.store_category,
                    source_mode=SourceMode.LIVE_DIRECT,
                    url=prod_url,
                    image_url=img_url,
                    in_stock=in_stock,
                    promo_text=" · ".join(promo_parts) if promo_parts else None,
                    shipping_note=self._shipping_hint(price),
                    free_shipping_threshold=self.free_shipping_threshold,
                    unit_spec=spec,
                    unit_price=spec.unit_price if spec else None,
                    unit_label=spec.unit_label if spec else None,
                )
            )
        return items

    def _parse_mobile_html(self, html: str) -> list[ProductItem]:
        if not html or "Access Denied" in html:
            return []
        soup = BeautifulSoup(html, "lxml")
        items: list[ProductItem] = []
        for idx, li in enumerate(soup.select("li.goodsItemLi, .prdListArea li")[:24]):
            title_el = li.select_one(".prdName, .goodsName")
            price_el = li.select_one(".price b, .price")
            link_el = li.select_one("a[href]")
            if not title_el or not price_el or not link_el:
                continue
            title = title_el.get_text(" ", strip=True)
            price = extract_price_number(price_el.get_text(" ", strip=True))
            if not title or not price:
                continue
            href = link_el.get("href") or ""
            prod_url = f"https://m.momoshop.com.tw{href}" if href.startswith("/") else href
            img = li.select_one("img")
            img_url = (img.get("data-original") or img.get("src")) if img else None
            spec = parse_unit_info(title, price)
            items.append(
                ProductItem(
                    id=f"momo_pw_{idx}",
                    title=title,
                    price=price,
                    store_id=self.store_id,
                    store_name=self.store_name,
                    store_category=self.store_category,
                    source_mode=SourceMode.LIVE_DIRECT,
                    url=prod_url,
                    image_url=img_url,
                    in_stock=True,
                    promo_text="行動版即時特惠",
                    shipping_note=self._shipping_hint(price),
                    free_shipping_threshold=self.free_shipping_threshold,
                    unit_spec=spec,
                    unit_price=spec.unit_price if spec else None,
                    unit_label=spec.unit_label if spec else None,
                )
            )
        return items

    def _shipping_hint(self, price: float) -> str:
        if price >= 490:
            return "已達 $490 免運參考門檻"
        return f"未滿 $490 參考門檻（還差 ${int(490 - price)}）"
