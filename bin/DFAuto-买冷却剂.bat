@echo off
chcp 65001 >nul
cd /d "%~dp0.."
title DFAuto - 航天冷却剂自动采购（陪伴日志）
echo ============================================
echo  DFAuto 航天冷却剂采购   阈值 358,000 / 3 个
echo  日志会同时写入 _shots\companion\
echo ============================================
"D:\DELL\Documents\DFAuto\.venv\Scripts\python.exe" tools\buy_coolant.py --max-price 358000 --qty 3
echo.
echo 运行结束，按任意键关闭窗口
pause >nul
