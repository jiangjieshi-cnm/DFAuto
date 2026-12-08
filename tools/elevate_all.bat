@echo off
chcp 65001 >nul
cd /d "D:\DELL\Documents\DFAuto"
setlocal EnableExtensions
set "PYTHONPATH=%CD%\src"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

> "logs\elevate_workbuddy.log" echo ==== %date% %time% ====
net session >nul 2>&1
if not errorlevel 1 (
  >> "logs\elevate_workbuddy.log" echo elevated=true
) else (
  >> "logs\elevate_workbuddy.log" echo elevated=false
)
>> "logs\elevate_workbuddy.log" whoami

start "" "E:\Tools\WorkBuddy\WorkBuddy.exe"
start "" /min ".venv\Scripts\python.exe" "tools\live_agent.py"
>> "logs\elevate_workbuddy.log" echo launched_workbuddy_and_live_agent
endlocal
