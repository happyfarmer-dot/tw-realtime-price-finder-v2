# TW-RealTime-Price-Finder（台灣即時商品比價與單位成本換算系統）

本專案為可本地或雲端部署、高併發之台灣跨通路即時比價系統，透過非同步 `asyncio` + `httpx` + `Playwright` 併發擷取主要量販店與電商平台即時售價，並以規格解析引擎自動換算每 100ml、每 100g 或每抽／顆的「單位單價」，幫助找出當下真正最便宜的購買通路。

## 手機瀏覽器直接開啟（免電腦）

> [!NOTE]
> 由於本系統需要執行 Python FastAPI 後端與 Playwright 無頭瀏覽器來即時查詢各電商與量販店價格，**純靜態的 GitHub Pages 無法獨立執行爬蟲後端**。以下提供兩種可直接用手機瀏覽器開啟的免費方案：

### 方法 1：GitHub Codespaces（最推薦，免離開 GitHub、私人倉庫直接可用）
1. 用手機瀏覽器點擊：
   **[▶ 開啟 GitHub Codespaces 雲端啟動](https://codespaces.new/happyfarmer-dot/tw-realtime-price-finder-v2)**
2. 點選 **Create codespace**，等待約 1～2 分鐘自動安裝依賴與 Playwright 瀏覽器並背景啟動 FastAPI。
3. 啟動完成後，點擊右下角彈出的 **Open in Browser**（或於下方 **Ports / 連接埠** 分頁點擊 `8000` 旁的地球圖示），即可直接在手機瀏覽器使用完整比價介面。

### 方法 2：Render 一鍵免費雲端部署（取得永久 HTTPS 網址）
1. 用手機瀏覽器點擊：
   **[🚀 Deploy to Render](https://render.com/deploy?repo=https://github.com/happyfarmer-dot/tw-realtime-price-finder-v2)**
2. 使用 GitHub 帳號授權登入，確認 Blueprint 後點擊 **Apply / Deploy**（已內建 [Dockerfile](Dockerfile) 與新加坡機房設定 [render.yaml](render.yaml)）。
3. 建置完成後即可獲得專屬的 `https://tw-realtime-price-finder-xxxx.onrender.com` 網址，隨時打開手機瀏覽器書籤即可使用。
   *(注意：Render 免費方案閒置 15 分鐘後會休眠，下次開啟首次載入約需等待 20～40 秒喚醒。)*

*(進階說明：若將倉庫設為 Public 並啟用 GitHub Pages，可透過 Actions 手動執行 `Deploy Static UI to GitHub Pages` 部署靜態前端，再點擊頁面右上角「API」設定貼上 Render 後端網址搭配使用。)*

---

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

## 本地一鍵啟動（PC / Mac）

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

## Docker 啟動

```bash
docker build -t tw-price-finder .
docker run --rm -p 8000:8000 tw-price-finder
```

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
