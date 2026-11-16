@echo off
rem ============================================================================
rem  DFAuto 启动器（UTF-8 编码，请勿用记事本另存为 ANSI）
rem  流程：请求管理员权限 -> 设置 PYTHONPATH/PYTHONUTF8 -> 启动 GUI
rem  说明：只提权本工具自己，绝不操作游戏进程；自动化动作需在界面内手动开始。
rem ============================================================================
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
set "APP_VERSION=0.1.0"
set "PYTHONPATH=%~dp0src"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
title DFAuto v%APP_VERSION% - 三角洲行动特勤处自动制造 [未提权]

rem ---- 管理员检查：fltmc 在非管理员下返回非 0 --------------------------------
fltmc >nul 2>&1
if not errorlevel 1 goto :run_elevated

echo [i] 正在请求管理员权限 ...
echo     游戏若以管理员身份运行，本工具只有同级权限才能发送键鼠输入。
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -Verb RunAs" >nul 2>&1
if errorlevel 1 (
    echo [x] 提权被取消或失败。
    echo     请右键本文件 -^> "以管理员身份运行"，或直接双击后在 UAC 弹窗点"是"。
    pause
    exit /b 1
)
echo [i] 已请求提权，新窗口正在启动，本窗口退出。
exit /b 0

:run_elevated
title DFAuto v%APP_VERSION% - 三角洲行动特勤处自动制造 [管理员]

if not exist ".venv\Scripts\python.exe" (
    echo [x] 找不到虚拟环境：%~dp0.venv\Scripts\python.exe
    echo     请先按 README_GUI.md 创建 venv 并安装 requirements.txt：
    echo         python -m venv .venv
    echo         .venv\Scripts\python.exe -m pip install -r requirements.txt
    pause
    exit /b 1
)

echo [i] 启动 DFAuto v%APP_VERSION% ...
echo     PYTHONPATH=%PYTHONPATH%
echo     提示：F9 开始 / F12 急停；首次使用请保持"干跑"。
".venv\Scripts\python.exe" -m dfauto.app %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo.
    echo [x] DFAuto 退出码 %RC%
    pause
)
exit /b %RC%
