#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "=== TW-RealTime-Price-Finder 啟動檢查 ==="

if ! command -v python3 >/dev/null 2>&1; then
  echo "[錯誤] 找不到 python3，請先安裝 Python 3.11 以上版本。"
  exit 1
fi

if [ ! -d ".venv" ]; then
  echo "[1/4] 建立虛擬環境 (.venv)..."
  python3 -m venv .venv
fi

# shellcheck disable=SC1091
source .venv/bin/activate

echo "[2/4] 安裝／更新 Python 相依套件..."
if command -v uv >/dev/null 2>&1; then
  uv pip install --python .venv/bin/python -r requirements.txt
else
  python -m pip install --upgrade pip -q
  python -m pip install -r requirements.txt
fi

echo "[3/4] 檢查 Playwright Chromium 核心..."
if ! python -c "from playwright.sync_api import sync_playwright; import os; p=sync_playwright().start(); exe=p.chromium.executable_path; p.stop(); assert os.path.exists(exe)" >/dev/null 2>&1; then
  echo "正在安裝 Playwright Chromium..."
  playwright install chromium
else
  echo "Playwright Chromium 已就緒。"
fi

PORT="${PORT:-8000}"
echo "[4/4] 啟動 FastAPI 伺服器於 http://localhost:${PORT} ..."
exec uvicorn app.main:app --host 0.0.0.0 --port "$PORT"
