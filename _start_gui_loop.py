# -*- coding: utf-8 -*-
"""用键鼠把 DFAuto GUI 拉到前台、载入上次填写、启动常驻循环。

只做界面操作，不传任何命令行参数给 DFAuto，也不改代码/配置。

    python _start_gui_loop.py --dry   # 只报位置，不点
    python _start_gui_loop.py --go    # 真点

步骤（全部基于窗口内 OCR 定位，坐标只作兜底）：
1. 找 GUI 窗口；没有就 win+D 回桌面、双击 DF Auto 图标；
2. 点顶部「自定义制造层」标签；
3. 点「载入上次填写」；
4. 点底部「常驻循环」→ 确认框点「是(Y)」；
5. 校验按钮变成「停止循环」。
"""
from __future__ import annotations

import argparse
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
DESKTOP_ICON = (1781, 940)          # 桌面「DF Auto」图标（1920x1080）
pyautogui.FAILSAFE = False

O = Ocr()


def gui():
    for w in W.iter_windows():
        if TITLE in (w.title or ""):
            return w
    return None


def ensure_gui(timeout: float = 60.0):
    w = gui()
    if w is not None:
        return w, "already"
    pyautogui.hotkey("win", "d")
    time.sleep(1.2)
    pyautogui.moveTo(*DESKTOP_ICON, duration=0.3)
    time.sleep(0.3)
    pyautogui.doubleClick(*DESKTOP_ICON, interval=0.12)
    end = time.time() + timeout
    while time.time() < end:
        w = gui()
        if w is not None:
            return w, "launched"
        time.sleep(1.0)
    return None, "timeout"


def shot(win):
    win.foreground()
    time.sleep(0.6)
    return W.capture_window_np(win)


def find(img, win, needle: str, *, y_min: float = 0.0, y_max: float = 1.0):
    """窗口内找文字，返回屏幕坐标；y 用相对窗口高度的比例过滤."""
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


def find_after_scroll(win, needle: str, *, y_min: float = 0.85, tries: int = 8):
    """按钮那排会随面板滚出可视区：先在面板里向下滚，再找."""
    l, t, r, b = win.client_rect()
    cx, cy = int((l + r) / 2), int(t + (b - t) * 0.55)
    for i in range(tries):
        img = shot(win)
        pt = find(img, win, needle, y_min=y_min)
        if pt is not None:
            return pt
        pyautogui.moveTo(cx, cy, duration=0.15)
        pyautogui.scroll(-6)
        time.sleep(0.45)
    return None


def find_screen(needle: str):
    img = np.asarray(pyautogui.screenshot())[:, :, ::-1].copy()
    for ln in O.read(img, scale=1.0):
        if needle.replace(" ", "") in ln.text.replace(" ", ""):
            return int(ln.center[0]), int(ln.center[1])
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--go", action="store_true")
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args()
    go = args.go and not args.dry

    win, how = ensure_gui()
    print("gui:", win.hwnd if win else None, how, flush=True)
    if win is None:
        return 2
    time.sleep(2.0)

    img = shot(win)
    tab_pt = find(img, win, "自定义制造层", y_max=0.25)
    if tab_pt is None:
        print("找不到「自定义制造层」标签", flush=True)
        return 3
    print("tab:", tab_pt, flush=True)
    if go:
        W.click_at(*tab_pt, human=True)
        time.sleep(1.6)

    img = shot(win)
    restore_pt = find(img, win, "载入上次填写", y_min=0.85)
    if restore_pt is None:
        print("「载入上次填写」不在可视区（面板已滚出），跳过——"
              "运行文件已是上次那份，回填过就不用再点", flush=True)
    else:
        print("restore:", restore_pt, flush=True)
        if go:
            W.click_at(*restore_pt, human=True)
            time.sleep(2.5)

    img = shot(win)
    loop_pt = find(img, win, "常驻循环", y_min=0.90)
    print("loop btn:", loop_pt, flush=True)
    if loop_pt is None:
        return 5
    if go:
        W.click_at(*loop_pt, human=True)
        time.sleep(3.0)
        yes = find_screen("是(")
        print("confirm yes:", yes, flush=True)
        if yes is None:
            print("没等到确认框，尝试回车（默认按钮=是）", flush=True)
            pyautogui.press("enter")
        else:
            W.click_at(*yes, human=True)
        time.sleep(3.0)
        img = shot(win)
        ok = find(img, win, "停止循环", y_min=0.90)
        print("running:", bool(ok), flush=True)
        if not ok:
            print("按钮未变成「停止循环」，请人工确认", flush=True)
            return 6
    print("dry-run 结束" if not go else "已启动常驻循环", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
