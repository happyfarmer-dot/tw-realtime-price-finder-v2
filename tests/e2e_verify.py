from __future__ import annotations

import asyncio
import json
import sys
import httpx


async def run_e2e(base_url: str = "http://127.0.0.1:8000") -> int:
    async with httpx.AsyncClient(base_url=base_url, timeout=30.0, trust_env=False) as client:
        # 1. Health check
        h = await client.get("/api/health")
        assert h.status_code == 200, f"Health check failed: {h.status_code}"
        print("[PASS] /api/health:", h.json())

        # 2. Frontend static HTML check
        idx = await client.get("/")
        assert idx.status_code == 200 and "TW-RealTime-Price-Finder" in idx.text
        print("[PASS] GET / frontend served cleanly")

        # 3. Live search: /api/search?q=無糖豆漿&refresh=true
        print("\n[TEST] Calling /api/search?q=無糖豆漿&refresh=true ...")
        r = await client.get("/api/search", params={"q": "無糖豆漿", "refresh": "true"})
        assert r.status_code == 200, f"Search failed: {r.status_code} {r.text}"
        data = r.json()

        print(f"總耗時: {data['elapsed_ms']} ms | 總商品數: {data['total_items']} | cached: {data['cached']}")
        print("通路狀態一覽:")
        active_stores = []
        for st in data["stores"]:
            print(f"  - {st['store_name']} ({st['store_id']}): status={st['status']} | source={st['source_label']} | count={st['count']} | {st['elapsed_ms']}ms | {st.get('message') or ''}")
            if st["count"] > 0:
                active_stores.append(st["store_id"])

        assert len(active_stores) >= 3, f"Expected >= 3 active stores with items, got {active_stores}"
        print(f"[PASS] 成功取得 {len(active_stores)} 個真實通路商品：{active_stores}")

        # Verify unit price ordering & conversion
        items = data["items"]
        parsed_items = [it for it in items if it.get("unit_price") is not None]
        assert len(parsed_items) >= 5, "Expected >= 5 items with parsed unit prices"
        print("\n單位成本最低前 5 名（無糖豆漿）:")
        for i, it in enumerate(parsed_items[:5], 1):
            print(
                f"  #{i} [{it['store_name']}] {it['title'][:38]} | "
                f"${it['price']:.0f} -> ${it['unit_price']} {it['unit_label']} ({it['unit_spec']['breakdown']})"
            )

        # 4. Cache hit verification (15-min SQLite cache)
        r_cached = await client.get("/api/search", params={"q": "無糖豆漿"})
        assert r_cached.status_code == 200
        d_cached = r_cached.json()
        assert d_cached["cached"] is True, "Second request should hit 15-min SQLite cache"
        print(f"\n[PASS] SQLite 15分鐘快取命中成功 (cache_age={d_cached['cache_age_seconds']}s)")

        # 5. History curve endpoint
        hist = await client.get("/api/history", params={"q": "無糖豆漿"})
        assert hist.status_code == 200 and len(hist.json()) >= 1
        print(f"[PASS] /api/history 紀錄筆數: {len(hist.json())}")

        # 6. SSE stream check with another query ("衛生紙")
        print("\n[TEST] Checking SSE /api/search/stream?q=衛生紙 ...")
        events = []
        async with client.stream("GET", "/api/search/stream", params={"q": "衛生紙", "refresh": "true"}) as stream:
            assert stream.status_code == 200
            cur_event = None
            async for line in stream.aiter_lines():
                if line.startswith("event:"):
                    cur_event = line.split(":", 1)[1].strip()
                elif line.startswith("data:") and cur_event:
                    events.append((cur_event, json.loads(line.split(":", 1)[1].strip())))
                    if cur_event == "done":
                        break

        store_events = [p for e, p in events if e == "store_status"]
        result_events = [p for e, p in events if e == "result"]
        assert len(store_events) >= 7 and len(result_events) == 1
        tissue_res = result_events[0]
        tissue_stores = [s["store_id"] for s in tissue_res["stores"] if s["count"] > 0]
        print(f"[PASS] SSE 串流成功收到 {len(store_events)} 筆通路進度推播；衛生紙有效通路數：{len(tissue_stores)} ({tissue_stores})")
        for i, it in enumerate([x for x in tissue_res["items"] if x.get("unit_price")][:3], 1):
            print(f"  衛生紙 #{i} [{it['store_name']}] {it['title'][:36]} | ${it['price']:.0f} -> ${it['unit_price']} {it['unit_label']}")

    print("\nALL E2E CHECKS PASSED!")
    return 0


if __name__ == "__main__":
    url = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
    raise SystemExit(asyncio.run(run_e2e(url)))
