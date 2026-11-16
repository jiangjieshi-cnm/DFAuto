@echo off
chcp 65001 >nul
cd /d "%~dp0.."
title DFAuto 控制台
set PY="D:\DELL\Documents\DFAuto\.venv\Scripts\python.exe"
:menu
echo ============================================
echo   DFAuto 控制台   （游戏需在窗口模式运行）
echo ============================================
echo  1. 定位当前界面
echo  2. 回大厅
echo  3. 去 工作台-制造页
echo  4. 打开 .300 BLK TTV 购买页
echo  5. 买 3 个航天冷却剂（阈值 358,000）
echo  6. 网络自测 demo
echo  0. 退出
echo ============================================
set /p CH= 选择: 
if "%CH%"=="1" %PY% tools\ui_go.py locate
if "%CH%"=="2" %PY% tools\ui_go.py home
if "%CH%"=="3" %PY% tools\ui_go.py goto craft_bullets
if "%CH%"=="4" %PY% tools\ui_go.py bullet ".300 BLK" ".300 BLK TTV"
if "%CH%"=="5" %PY% tools\buy_coolant.py --max-price 358000 --qty 3
if "%CH%"=="6" %PY% tools\ui_go.py demo
if "%CH%"=="0" exit /b
echo.
pause
cls
goto menu
