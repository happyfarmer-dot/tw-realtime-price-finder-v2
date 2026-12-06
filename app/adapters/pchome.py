from __future__ import annotations

import asyncio
from typing import Optional
from urllib.parse import quote

from app.adapters.base import (
    BaseStoreAdapter,
    BatchCallback,
    extract_price_number,
    http_pool,
    random_headers,
)
from app.engine.unit_parser import parse_unit_info
from app.models import ProductItem, SourceMode, StoreCategory


class PchomeAdapter(BaseStoreAdapter):
    store_id = "pchome"
    store_name = "PChome 24h"
    store_category = StoreCategory.ECOMMERCE
    timeout_seconds = 9.0
    free_shipping_threshold = 490
    default_shipping_note = "PChome 24h 滿 $490 免運（未滿收 $80~$100）"

    API_URL = "https://ecshweb.pchome.com.tw/search/v4.3/all/results"
    MAX_PAGES = 5  # 每頁約 20 筆，5 頁共約 100 筆

    async def search(
        self,
        keyword: str,
        on_batch: Optional[BatchCallback] = None,
    ) -> list[ProductItem]:
        client = await http_pool.get_client()
        headers = random_headers(
            {
                "Referer": f"https://24h.pchome.com.tw/search/?q={quote(keyword)}",
                "Accept": "application/json",
            }
        )
        seen_ids: set[str] = set()
        all_items: list[ProductItem] = []
        rate_limited = False

        async def _fetch_page(page: int) -> list[ProductItem]:
            nonlocal rate_limited
            params = {"q": keyword, "page": page, "sort": "sale/dc"}
            try:
                resp = await client.get(self.API_URL, params=params, headers=headers, timeout=4.2)
                if resp.status_code in (403, 429, 503):
                    rate_limited = True
                    return []
                if resp.status_code != 200:
                    return []
                data = resp.json()
            except Exception:
                return []

            prods = data.get("Prods") or []
            batch: list[ProductItem] = []
            for p in prods:
                prod_id = str(p.get("Id") or "").strip()
                if not prod_id or prod_id in seen_ids:
                    continue
                title = str(p.get("Name") or "").strip()
                price = extract_price_number(p.get("Price"))
                if not title or not price:
                    continue
                seen_ids.add(prod_id)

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

                batch.append(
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

            if batch:
                all_items.extend(batch)
                if on_batch is not None:
                    await on_batch(batch)
            return batch

        await asyncio.gather(*[_fetch_page(p) for p in range(1, self.MAX_PAGES + 1)])

        if all_items:
            self._set_run_meta(SourceMode.LIVE_DIRECT, f"取得 {len(all_items)} 筆直連商品")
            return all_items
        if rate_limited:
            self._set_run_meta(SourceMode.RATE_LIMITED, "PChome 暫時限流")
        else:
            self._set_run_meta(SourceMode.LIVE_DIRECT, "查無商品")
        return []
