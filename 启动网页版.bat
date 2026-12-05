@echo off
setlocal
cd /d "%~dp0"

set "PY=%~dp0.venv\Scripts\python.exe"

if not exist "%PY%" goto mkenv
goto run

:mkenv
echo.
echo   首次运行：正在创建虚拟环境并安装依赖，大约几分钟，请稍候...
echo.
python -m venv "%~dp0.venv"
if not exist "%PY%" (
  echo   [错误] 没找到可用的 Python，请先安装 Python 3.10+ 并勾选 Add Python to PATH。
  pause
  exit /b 1
)
"%PY%" -m pip install --upgrade pip -q
"%PY%" -m pip install -r requirements.txt
if errorlevel 1 (
  echo   [错误] 依赖安装失败，请检查网络后重试。
  pause
  exit /b 1
)
echo.
echo   依赖安装完成。

:run
echo.
echo   正在启动「小说推文生成器 StoryReel」网页版...
echo   浏览器会自动打开；要停止服务，关闭这个窗口或按 Ctrl+C。
echo.
"%PY%" run_web.py %*
echo.
echo   服务已退出，按任意键关闭窗口。
pause >nul
exit /b 0
