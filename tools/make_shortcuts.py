# -*- coding: utf-8 -*-
"""创建桌面快捷方式与启动脚本（bat 用 GBK 编码写，cmd 中文不乱码）."""
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
BIN.mkdir(exist_ok=True)
PY = ROOT / ".venv" / "Scripts" / "python.exe"
DESKTOP = Path.home() / "Desktop"

buy_bat = BIN / "DFAuto-买冷却剂.bat"
buy_bat.write_text(
    "@echo off\r\n"
    "chcp 65001 >nul\r\n"
    "cd /d \"%~dp0..\"\r\n"
    "title DFAuto - 航天冷却剂自动采购（陪伴日志）\r\n"
    "echo ============================================\r\n"
    "echo  DFAuto 航天冷却剂采购   阈值 358,000 / 3 个\r\n"
    "echo  日志会同时写入 _shots\\companion\\\r\n"
    "echo ============================================\r\n"
    f"\"{PY}\" tools\\buy_coolant.py --max-price 358000 --qty 3\r\n"
    "echo.\r\n"
    "echo 运行结束，按任意键关闭窗口\r\n"
    "pause >nul\r\n", encoding="gbk")

menu_bat = BIN / "DFAuto-控制台.bat"
menu_bat.write_text(
    "@echo off\r\n"
    "chcp 65001 >nul\r\n"
    "cd /d \"%~dp0..\"\r\n"
    "title DFAuto 控制台\r\n"
    "set PY=\"" + str(PY) + "\"\r\n"
    ":menu\r\n"
    "echo ============================================\r\n"
    "echo   DFAuto 控制台   （游戏需在窗口模式运行）\r\n"
    "echo ============================================\r\n"
    "echo  1. 定位当前界面\r\n"
    "echo  2. 回大厅\r\n"
    "echo  3. 去 工作台-制造页\r\n"
    "echo  4. 打开 .300 BLK TTV 购买页\r\n"
    "echo  5. 买 3 个航天冷却剂（阈值 358,000）\r\n"
    "echo  6. 网络自测 demo\r\n"
    "echo  0. 退出\r\n"
    "echo ============================================\r\n"
    "set /p CH= 选择: \r\n"
    "if \"%CH%\"==\"1\" %PY% tools\\ui_go.py locate\r\n"
    "if \"%CH%\"==\"2\" %PY% tools\\ui_go.py home\r\n"
    "if \"%CH%\"==\"3\" %PY% tools\\ui_go.py goto craft_bullets\r\n"
    "if \"%CH%\"==\"4\" %PY% tools\\ui_go.py bullet \".300 BLK\" \".300 BLK TTV\"\r\n"
    "if \"%CH%\"==\"5\" %PY% tools\\buy_coolant.py --max-price 358000 --qty 3\r\n"
    "if \"%CH%\"==\"6\" %PY% tools\\ui_go.py demo\r\n"
    "if \"%CH%\"==\"0\" exit /b\r\n"
    "echo.\r\n"
    "pause\r\n"
    "cls\r\n"
    "goto menu\r\n", encoding="gbk")

print("写启动脚本:", buy_bat.name, menu_bat.name)

# 桌面快捷方式
ps = f'''
$ws = New-Object -ComObject WScript.Shell
$desk = [Environment]::GetFolderPath('Desktop')
$sc = $ws.CreateShortcut((Join-Path $desk 'DFAuto 买冷却剂.lnk'))
$sc.TargetPath = '{buy_bat}'
$sc.WorkingDirectory = '{ROOT}'
$sc.IconLocation = '{PY},0'
$sc.Description = 'DFAuto 航天冷却剂自动采购（陪伴日志，阈值 358000）'
$sc.Save()
$sc2 = $ws.CreateShortcut((Join-Path $desk 'DFAuto 控制台.lnk'))
$sc2.TargetPath = '{menu_bat}'
$sc2.WorkingDirectory = '{ROOT}'
$sc2.IconLocation = '{PY},0'
$sc2.Description = 'DFAuto 游戏内导航/采购控制台'
$sc2.Save()
Write-Output 'shortcuts created'
'''
r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True,
                   text=True, encoding="utf-8", errors="ignore")
print(r.stdout.strip(), r.stderr.strip()[:300])
for name in ("DFAuto 买冷却剂.lnk", "DFAuto 控制台.lnk"):
    p = DESKTOP / name
    print(name, "存在:", p.exists(), p.stat().st_size if p.exists() else "")
