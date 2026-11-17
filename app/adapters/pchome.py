from __future__ import annotations

from urllib.parse import quote

from app.adapters.base import BaseStoreAdapter, create_http_client, extract_price_number
from app.engine.unit_parser import parse_unit_info
from app.models import ProductItem, SourceMode, StoreCategory


class PchomeAdapter(BaseStoreAdapter):
    store_id = "pchome"
    store_name = "PChome 24h"
    store_category = StoreCategory.ECOMMERCE
    timeout_seconds = 5.5
    free_shipping_threshold = 490
    default_shipping_note = "PChome 24h 滿 $490 免運（未滿收 $80~$100）"

    API_URL = "https://ecshweb.pchome.com.tw/search/v4.3/all/results"

    async def search(self, keyword: str) -> list[ProductItem]:
        params = {
            "q": keyword,
            "page": 1,
            "sort": "sale/dc",
        }
        headers = {
            "Referer": f"https://24h.pchome.com.tw/search/?q={quote(keyword)}",
            "Accept": "application/json",
        }
        async with create_http_client(timeout=4.5, extra_headers=headers) as client:
            resp = await client.get(self.API_URL, params=params)
            if resp.status_code in (403, 429, 503):
                self._set_run_meta(SourceMode.RATE_LIMITED, f"PChome HTTP {resp.status_code}")
                return []
            resp.raise_for_status()
            data = resp.json()

        prods = data.get("Prods") or []
        items: list[ProductItem] = []
        for p in prods[:25]:
            prod_id = str(p.get("Id") or "").strip()
            title = str(p.get("Name") or "").strip()
            price = extract_price_number(p.get("Price"))
            if not prod_id or not title or not price:
                continue

            origin_price = extract_price_number(p.get("OriginPrice"))
            if origin_price and origin_price <= price:
                origin_price = None

            pic = p.get("PicB") or p.get("PicS") or ""
            image_url = f"https://cs-a.ecimg.tw{pic}" if pic.startswith("/") else (pic or None)
            prod_url = f"https://24h.pchome.com.tw/prod/{prod_id}"

            promo_parts: list[str] = []
            if origin_price and origin_price > price:
                pct = int(round((1 - price / origin_price) * 100))
                if pct > 0:
                    promo_parts.append(f"省 ${int(origin_price - price)}（約 {100 - pct} 折）")
            if p.get("isPChome") == 1:
                promo_parts.append("24h快速到貨")

            spec = parse_unit_info(title, price)
            shipping_note = (
                "已達 $490 免運門檻"
                if price >= 490
                else f"未滿 $490 免運門檻（還差 ${int(490 - price)}）"
            )

            items.append(
                ProductItem(
                    id=f"pchome_{prod_id}",
                    title=title,
                    price=price,
                    original_price=origin_price,
                    store_id=self.store_id,
                    store_name=self.store_name,
                    store_category=self.store_category,
                    source_mode=SourceMode.LIVE_DIRECT,
                    url=prod_url,
                    image_url=image_url,
                    in_stock=True,
                    promo_text=" · ".join(promo_parts) if promo_parts else None,
                    shipping_note=shipping_note,
                    free_shipping_threshold=self.free_shipping_threshold,
                    unit_spec=spec,
                    unit_price=spec.unit_price if spec else None,
                    unit_label=spec.unit_label if spec else None,
                )
            )

        self._set_run_meta(SourceMode.LIVE_DIRECT, f"取得 {len(items)} 筆直連商品")
        return items
