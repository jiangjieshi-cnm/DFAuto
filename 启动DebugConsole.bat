@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
if not exist ".venv\Scripts\python.exe" (
  echo [x] 未找到 .venv\Scripts\python.exe
  pause
  exit /b 1
)
echo [i] 启动 DFAuto Debug Console（只读）...
".venv\Scripts\python.exe" -m dfauto.debug_console
if errorlevel 1 (
  echo [x] Debug Console 退出码 %errorlevel%
  pause
)
endlocal
