# -*- coding: utf-8 -*-
"""对已打开的 DFAuto GUI 点「自定义制造层 → 载入上次填写 → 常驻循环 → 是」。

    python _gui_start_loop.py --dry
    python _gui_start_loop.py --go

窗口标题按 ``DFAuto`` 宽松匹配：管理员实例是
「DFAuto · 三角洲行动特勤处自动制造」，普通权限实例是
「DFAuto v0.1.5 - 三角洲行动特勤处自动制造 [未提权]」，两者都要能认。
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

pyautogui.FAILSAFE = False
O = Ocr()


def gui():
    """只认 tkinter 主窗口：标题是「DFAuto · 三角洲行动特勤处自动制造」.

    控制台窗口标题形如「Administrator: DFAuto v0.1.5 - ...[管理员]」，
    也含 "DFAuto"，用宽松匹配会抓错窗口（2026-11-28 实测：抓到控制台后
    找不到「自定义制造层」标签）。tk 窗口独有「· 」这个分隔符。
    """
    for w in W.iter_windows():
        t = w.title or ""
        if "DFAuto" in t and "·" in t:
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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--go", action="store_true")
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args()
    go = args.go and not args.dry

    win = gui()
    print("gui:", win.hwnd if win else None, repr(win.title) if win else "", flush=True)
    if win is None:
        return 2
    win.foreground()
    time.sleep(1.2)

    img = W.capture_window_np(win)
    tab = find(img, win, "自定义制造层", y_max=0.25)
    print("tab:", tab, flush=True)
    if tab is None:
        return 3
    if go:
        W.click_at(*tab, human=True)
        time.sleep(2.0)

    img = W.capture_window_np(win)
    restore = find(img, win, "载入上次填写", y_min=0.80)
    print("restore:", restore, flush=True)
    if restore is not None:
        if go:
            W.click_at(*restore, human=True)
            time.sleep(3.0)
    else:
        print("「载入上次填写」不在可视区，跳过（运行文件已回填过）", flush=True)

    img = W.capture_window_np(win)
    loop = find(img, win, "常驻循环", y_min=0.88)
    print("loop btn:", loop, flush=True)
    if loop is None:
        return 4
    if go:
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
        return 0 if ok else 5
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
