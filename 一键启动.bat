@echo off
chcp 936 >nul
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo [错误] 未检测到 Python，请先安装 Python 3.10 及以上版本，并勾选 "Add python.exe to PATH"
  pause
  exit /b 1
)

python -c "import webview, yt_dlp, requests, qrcode, PIL" >nul 2>nul
if errorlevel 1 (
  echo 检测到缺少依赖，正在自动安装...
  python -m pip install -r requirements.txt
  if errorlevel 1 (
    echo 依赖安装失败，请检查网络后重试，或手动运行「一键安装依赖.bat」
    pause
    exit /b 1
  )
)

where pythonw >nul 2>nul
if errorlevel 1 (
  python main.py
) else (
  start "" pythonw main.py
)
