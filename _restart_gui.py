# -*- coding: utf-8 -*-
"""重启 DFAuto GUI（让刚改的源码生效）并重新拉起常驻循环。

    python _restart_gui.py --dry     # 只报状态
    python _restart_gui.py --go

为什么必须重启整个 GUI、而不是点「停止循环」再「常驻循环」：
循环是 GUI 进程里的一个线程（gui.py `threading.Thread(target=work)`），
停止再启动仍在同一个 Python 解释器里，`dfauto.flows` 等模块已在 sys.modules，
改过的源码不会重新加载。只有新进程才会读到新代码。

关闭走 WM_CLOSE（等价点窗口右上角 ×），触发 _on_close：先 request_stop、
等循环线程收尾（最多 30s）、清安全阀，不是强杀。
"""
from __future__ import annotations

import argparse
import ctypes
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

import numpy as np  # noqa: E402
import pyautogui  # noqa: E402

from dfauto import winio as W  # noqa: E402
from dfauto.ocr import Ocr  # noqa: E402

TITLE = "DFAuto · 三角洲行动特勤处自动制造"
# 兜底用的桌面快捷方式坐标（屏幕绝对像素）。只在直接起进程失败时才用。
# 2026-11-30：这个坐标是写死的，桌面图标一挪位置就双击落空（11-30 01:59 白等 200s）。
# 现在主力改成直接 `python -m dfauto.app`，这个坐标只作为兜底，可用 --icon x,y 覆盖。
DESKTOP_ICON = (1781, 940)
WM_CLOSE = 0x0010
pyautogui.FAILSAFE = False
O = Ocr()


def gui():
    for w in W.iter_windows():
        if TITLE in (w.title or ""):
            return w
    return None


def find(img, win, needle: str, *, y_min: float = 0.0, y_max: float = 1.0):
    h = img.shape[0]
    l, t, _, _ = win.client_rect()
    for ln in O.read(img, scale=1.0):
        if needle.replace(" ", "") not in ln.text.replace(" ", ""):
            continue
        ry = ln.center[1] / max(1, h)
        if not (y_min <= ry <= y_max):
            continue
        return int(l + ln.center[0]), int(t + ln.center[1])
    return None


def find_screen(needle: str):
    img = np.asarray(pyautogui.screenshot())[:, :, ::-1].copy()
    for ln in O.read(img, scale=1.0):
        if needle.replace(" ", "") in ln.text.replace(" ", ""):
            return int(ln.center[0]), int(ln.center[1])
    return None


def close_gui(win) -> bool:
    ctypes.windll.user32.PostMessageW(win.hwnd, WM_CLOSE, 0, 0)
    for i in range(60):
        time.sleep(1.0)
        if gui() is None:
            print(f"GUI 已关闭（{i + 1}s）", flush=True)
            return True
    print("WM_CLOSE 后 60s 窗口仍在，可能弹了确认框", flush=True)
    return False


def spawn_gui() -> subprocess.Popen | None:
    """直接起进程拉起 GUI（主力路径）：不切桌面、不依赖任何图标坐标.

    2026-11-30：原来靠 `win+d` 切桌面 + 双击固定像素 (1781,940) 的快捷方式，
    图标位置一变就落空，白等 200s（11-30 01:59 实测 relaunched=None）。改为
    直接 `python -m dfauto.app`，环境与本脚本一致（PYTHONPATH=src + UTF-8），
    用 DETACHED_PROCESS 让它脱离本脚本的控制台与进程组，脚本退出后照常运行。
    本脚本若以管理员运行，子进程继承同一权限，无需再点 UAC。

    2026-12-01：**必须用 pythonw.exe**。`.venv/Scripts/python.exe` 是个"转发壳"，
    它会把真正的解释器（miniconda python）当子进程拉起来，而子进程是控制台程序、
    拿不到 DETACHED 标记 → Windows 给它分配一个**新的黑色控制台窗口**，正好压在
    游戏画面上：OCR 读不到顶栏、部门页找不到物品。pythonw.exe 是 GUI 子系统，
    实测不产生任何控制台窗口。
    """
    pw = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    py = ROOT / ".venv" / "Scripts" / "python.exe"
    exe = str(pw) if pw.exists() else (str(py) if py.exists() else sys.executable)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    flags = 0
    if os.name == "nt":
        flags = 0x00000008 | 0x00000200        # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    try:
        p = subprocess.Popen(
            [exe, "-m", "dfauto.app"], cwd=str(ROOT), env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, close_fds=True,
            creationflags=flags)
        print(f"已起进程 pid={p.pid}（{exe} -m dfauto.app）", flush=True)
        return p
    except Exception as exc:  # noqa: BLE001 - 起不来就走兜底
        print(f"直接起进程失败：{exc!r}", flush=True)
        return None


def _wait_gui(timeout: float, proc: subprocess.Popen | None = None, tag: str = ""):
    """等 GUI 窗口出现；proc 提前退出就立即返回 None（不必等到超时）。"""
    t0 = time.time()
    last = 0.0
    while time.time() - t0 < timeout:
        w = gui()
        if w is not None:
            time.sleep(4.0)          # 等 tkinter 首帧画完
            return w
        if proc is not None and proc.poll() is not None:
            print(f"GUI 进程已退出 rc={proc.returncode}{tag}", flush=True)
            return None
        waited = time.time() - t0
        if waited - last >= 20.0:
            last = waited
            print(f"等 GUI… {int(waited)}s{tag}", flush=True)
        time.sleep(1.0)
    return None


def launch_gui(timeout: float = 200.0, icon: tuple[int, int] | None = None):
    """拉起 GUI：先直接起进程，失败才退回「切桌面 + 双击图标」."""
    proc = spawn_gui()
    if proc is not None:
        w = _wait_gui(min(90.0, timeout), proc, tag="（直接起进程）")
        if w is not None:
            return w
        print("直接起进程没等到窗口，改用桌面图标兜底", flush=True)

    pt = icon or DESKTOP_ICON
    pyautogui.hotkey("win", "d")
    time.sleep(1.0)
    pyautogui.moveTo(*pt, duration=0.25)
    time.sleep(0.3)
    pyautogui.doubleClick(*pt, interval=0.12)
    return _wait_gui(timeout, None, tag=f"（桌面图标兜底 @{pt[0]},{pt[1]}）")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--go", action="store_true")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--icon", default="", help="兜底用的桌面图标坐标，形如 1781,940")
    args = ap.parse_args()
    go = args.go and not args.dry
    icon = None
    if args.icon:
        try:
            a, b = args.icon.replace("，", ",").split(",")
            icon = (int(float(a)), int(float(b)))
        except Exception:  # noqa: BLE001 - 传错就当没传
            print(f"--icon 解析失败，忽略：{args.icon!r}", flush=True)

    win = gui()
    try:
        from dfauto import elevate

        print(f"admin: {elevate.is_admin()} ({elevate.integrity_name()})", flush=True)
        if not elevate.is_admin():
            # 不改行为，只留证据：子进程继承本进程令牌，Medium 起的 GUI 会被
            # game.require_admin 拒绝启动，日志里要能一眼看到是这个原因。
            print("警告：本重启链路是非管理员，拉起的 GUI 也无法启动循环", flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"admin 检测失败：{exc!r}", flush=True)
    print("gui:", win.hwnd if win else None, flush=True)
    if not go:
        return 0 if win else 2

    if win is not None and not close_gui(win):
        return 3

    win = launch_gui(icon=icon)
    print("relaunched:", win.hwnd if win else None, flush=True)
    if win is None:
        return 4

    win.foreground()
    time.sleep(1.5)
    img = W.capture_window_np(win)
    tab = find(img, win, "自定义制造层", y_max=0.25)
    print("tab:", tab, flush=True)
    if tab is None:
        return 5
    W.click_at(*tab, human=True)
    time.sleep(2.0)

    img = W.capture_window_np(win)
    restore = find(img, win, "载入上次填写", y_min=0.80)
    print("restore:", restore, flush=True)
    if restore is not None:
        W.click_at(*restore, human=True)
        time.sleep(3.0)

    img = W.capture_window_np(win)
    loop = find(img, win, "常驻循环", y_min=0.88)
    print("loop btn:", loop, flush=True)
    if loop is None:
        return 6
    W.click_at(*loop, human=True)
    time.sleep(3.0)
    yes = find_screen("是(")
    print("confirm yes:", yes, flush=True)
    if yes is None:
        pyautogui.press("enter")
    else:
        W.click_at(*yes, human=True)
    time.sleep(4.0)

    img = W.capture_window_np(win)
    ok = find(img, win, "停止循环", y_min=0.88)
    print("running:", bool(ok), flush=True)
    return 0 if ok else 7


if __name__ == "__main__":
    raise SystemExit(main())
