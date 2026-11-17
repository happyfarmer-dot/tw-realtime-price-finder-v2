# TW-RealTime-Price-Finder（台灣即時商品比價與單位成本換算系統）

本專案為可本地部署、高併發之台灣跨通路即時比價系統，透過非同步 `asyncio` + `httpx` + `Playwright` 併發擷取主要量販店與電商平台即時售價，並以規格解析引擎自動換算每 100ml、每 100g 或每抽／顆的「單位單價」，幫助找出當下真正最划算的購買通路。

## 系統架構

- `app/main.py`：FastAPI 主程式，提供 `/api/search`、`/api/search/stream`（SSE 即時推播）、`/ws/search`（WebSocket）、`/api/history` 與靜態頁面託管。
- `app/adapters/`：通路適配器（Adapter Pattern），各通路獨立封裝與 6 秒超時隔離：
  - `pchome.py`：PChome 24h 公開搜尋 JSON API
  - `carrefour.py`：家樂福線上購物解析器（含 Playwright 無頭模式與聚合索引雙重降級）
  - `amart.py`：愛買線上購物 / friDay 購物即時搜尋與價格 API（含 Playwright 備援）
  - `rtmart.py`：大潤發 / 大全聯適配器（含聚合索引即時查詢）
  - `momo.py`：momo 購物網搜尋 API（含 Playwright 隱匿模式與聚合索引備援）
  - `pxmart_shopee.py`：全聯 PXGo! 與蝦皮購物雙重策略適配器（優先直連探測，遇驗證牆自動切換 BigGo / Feebee 聚合索引並標示來源）
- `app/engine/unit_parser.py`：重量（`kg`/`g`）、容量（`L`/`ml`/`cc`）、計數（`抽`/`包`/`入`/`顆`）連乘規格解析與關鍵字噪音過濾引擎。
- `app/engine/aggregator.py`：併發調度、超時控制、相關性過濾與雙模式智慧排序。
- `app/db/cache.py`：SQLite + `aiosqlite` 15 分鐘查詢快取與歷史最低價追蹤庫。
- `frontend/index.html`：響應式單頁比價儀表板（Tailwind CSS + Alpine.js，深淺色自動適應、SSE 即時燈號、`localStorage` 常購清單、歷史最低價曲線）。

## 本地一鍵啟動

### Linux / macOS
```bash
chmod +x run.sh
./run.sh
```

### Windows
雙擊或在終端機執行：
```bat
run.bat
```

啟動後開啟瀏覽器前往：<http://localhost:8000>

## 手動安裝與啟動

```bash
python3 -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

## 測試指令

```bash
python -m pytest -v tests/test_unit_parser.py
python tests/e2e_verify.py http://127.0.0.1:8000
```
