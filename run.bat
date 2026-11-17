@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion

cd /d "%~dp0"
echo === TW-RealTime-Price-Finder 啟動檢查 ===

where python >nul 2>&1
if errorlevel 1 (
    echo [錯誤] 找不到 python，請先安裝 Python 3.11 以上版本並加入 PATH。
    pause
    exit /b 1
)

if not exist ".venv" (
    echo [1/4] 建立虛擬環境 (.venv)...
    python -m venv .venv
)

call ".venv\Scripts\activate.bat"

echo [2/4] 安裝／更新 Python 相依套件...
python -m pip install --upgrade pip -q
python -m pip install -r requirements.txt

echo [3/4] 檢查 Playwright Chromium 核心...
python -c "from playwright.sync_api import sync_playwright; import os; p=sync_playwright().start(); exe=p.chromium.executable_path; p.stop(); assert os.path.exists(exe)" >nul 2>&1
if errorlevel 1 (
    echo 正在安裝 Playwright Chromium...
    playwright install chromium
) else (
    echo Playwright Chromium 已就緒。
)

if "%PORT%"=="" set PORT=8000
echo [4/4] 啟動 FastAPI 伺服器於 http://localhost:%PORT% ...
uvicorn app.main:app --host 0.0.0.0 --port %PORT%
