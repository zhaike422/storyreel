@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================================
echo   纪录片自动生成器 · 目录结构（onedir）打包
echo ============================================================
echo.

rem ---- 1. 选打包用的 Python 环境 ----
rem 优先 %PKG_PY%；否则用本机专用打包环境；最后回退 PATH 里的 python
set "PY=%PKG_PY%"
if "%PY%"=="" set "PY=%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe"
if not exist "%PY%" set "PY=python"

"%PY%" -c "import PyInstaller, PySide6" >nul 2>&1
if errorlevel 1 (
  echo [错误] 当前 Python 环境缺少 PyInstaller 或 PySide6：
  echo        %PY%
  echo.
  echo 请先创建专用打包环境并安装依赖：
  echo   python -m venv "%USERPROFILE%\.workbuddy\binaries\python\envs\default"
  echo   set PIP="%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\pip"
  echo   %%PIP%% install -i https://mirrors.aliyun.com/pypi/simple --trusted-host mirrors.aliyun.com ^
  echo       PySide6-Essentials requests imageio-ffmpeg python-docx pywin32 ^
  echo       opencc-python-reimplemented pyinstaller
  echo.
  echo   也可以直接设 PKG_PY 指向任意装好上述依赖的 python.exe
  echo.
  pause
  exit /b 1
)

rem ---- 2. 关掉可能正在运行的旧版（否则产物被占用、删不掉） ----
taskkill /IM "纪录片自动生成器.exe" /F >nul 2>&1

rem ---- 3. 准备 ffmpeg.exe（spec 会把它打进 _internal） ----
if not exist "ffmpeg.exe" (
  echo === 释放 ffmpeg.exe ===
  "%PY%" -c "import imageio_ffmpeg, shutil; shutil.copy(imageio_ffmpeg.get_ffmpeg_exe(), 'ffmpeg.exe')"
  if errorlevel 1 goto fail
)

rem ---- 4. 清理 build\ 缓存与旧产物目录 ----
echo === 清理 build\ 与旧产物 ===
"%PY%" tests\clean_build.py
if errorlevel 1 goto fail
"%PY%" tests\clean_build.py --dist

rem ---- 5. 打包（走 .spec，onedir） ----
echo.
echo === 开始打包 ===
"%PY%" -m PyInstaller --noconfirm "纪录片自动生成器.spec"
if errorlevel 1 goto fail

rem ---- 6. 核验产物里是否真有新代码 ----
echo.
echo === 核验产物 ===
"%PY%" tests\verify_package.py

rem ---- 7. 收尾 ----
"%PY%" tests\clean_build.py >nul 2>&1

echo.
echo ============================================================
echo   打包完成！产物目录：dist\纪录片自动生成器\
echo   双击 纪录片自动生成器.exe 启动（分发时整个文件夹一起复制）
echo.
echo   配置与日志在 %%APPDATA%%\纪录片自动生成器\，与产物分离，
echo   重打包不会丢失；ffmpeg 与工作流都已内置。
echo ============================================================
pause
exit /b 0

:fail
echo.
echo [失败] 打包中断，请查看上方错误信息。
echo 现场保留（build\ 与 dist\ 未清理），便于排查。
pause
exit /b 1
