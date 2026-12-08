@echo off
chcp 65001 >nul
cd /d "%~dp0"
title DFAuto 环境安装

echo ==========================================
echo   DFAuto 环境安装：Python 3.12 + 依赖
echo ==========================================
echo.

if exist ".venv\Scripts\python.exe" goto reuse

set "PY="
py -3.12 -V >nul 2>&1
if errorlevel 1 goto try_py
set "PY=py -3.12"
goto ver

:try_py
python -V >nul 2>&1
if errorlevel 1 goto need
set "PY=python"

:ver
for /f "tokens=2" %%v in ('%PY% -V 2^>^&1') do set "VER=%%v"
echo [i] 找到 Python %VER%
echo %VER% | findstr /b "3.12." >nul
if errorlevel 1 goto wrongver
goto make

:wrongver
echo [!] 这个版本不是 3.12，本项目只在 3.12 上验证过。
goto need

:need
echo.
echo [x] 没找到 Python 3.12。
where winget >nul 2>&1
if errorlevel 1 goto manual
echo [i] 可以用 winget 装（系统自带）
choice /c YN /m "现在装 Python 3.12 吗"
if errorlevel 2 goto manual
winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
if errorlevel 1 goto manual
echo.
echo [i] 装完了。请关掉这个窗口，重新双击 安装.bat
pause
exit /b 0

:manual
echo.
echo [i] 手动安装：
echo     1. 打开 https://www.python.org/downloads/windows/
echo     2. 下载 3.12.x 的 Windows installer 64-bit
echo     3. 安装时务必勾选 Add python.exe to PATH
echo     4. 装完关掉窗口，重新双击 安装.bat
start "" https://www.python.org/downloads/windows/
pause
exit /b 1

:make
echo [i] 创建虚拟环境 .venv
%PY% -m venv .venv
if errorlevel 1 goto fail_venv

:reuse
echo [i] 安装依赖，第一次约 200MB
".venv\Scripts\python.exe" -m pip install --upgrade pip --quiet
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto fail_dep
echo [i] 自检
".venv\Scripts\python.exe" -c "import cv2, onnxruntime, rapidocr_onnxruntime, yaml; print('imports OK')"
if errorlevel 1 goto fail_dep
echo.
echo ==========================================
echo   装好了。游戏切窗口 1600x900，双击 启动.bat
echo ==========================================
pause
exit /b 0

:fail_venv
echo [x] 建 venv 失败，看看上面的报错。
pause
exit /b 1

:fail_dep
echo.
echo [x] 依赖装失败。两个常见原因：
echo     网络问题，换国内镜像重试：
echo     .venv\Scripts\python.exe -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
echo     缺 VC++ 运行库，装 Microsoft Visual C++ Redistributable
pause
exit /b 1
