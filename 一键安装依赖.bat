@echo off
chcp 936 >nul
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo [错误] 未检测到 Python，请先安装 Python 3.10 及以上版本，并勾选 "Add python.exe to PATH"
  pause
  exit /b 1
)

echo 正在安装依赖...
python -m pip install -r requirements.txt
if errorlevel 1 (
  echo.
  echo 安装失败，请检查网络后重试
) else (
  echo.
  echo 安装完成，双击「一键启动.bat」即可运行
)
pause
