# -*- coding: utf-8 -*-
"""点 DFAuto GUI 的「停止循环」按钮（只操作界面，不动代码/配置）。

    python _gui_loop_stop.py --dry   # 只看按钮在哪
    python _gui_loop_stop.py --go    # 真点

为什么不用 F12：F12 会把 stop_reason 记成 f12，和误触分不开；点按钮是
stop_reason="" 的干净停止。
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
pyautogui.FAILSAFE = False
O = Ocr()


def gui():
    for w in W.iter_windows():
        if TITLE in (w.title or ""):
            return w
    return None


def find(img, win, needle: str, *, y_min: float = 0.0):
    h = img.shape[0]
    l, t, _, _ = win.client_rect()
    for ln in O.read(img, scale=1.0):
        if needle.replace(" ", "") not in ln.text.replace(" ", ""):
            continue
        if ln.center[1] / max(1, h) < y_min:
            continue
        return int(l + ln.center[0]), int(t + ln.center[1]), ln.text
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--go", action="store_true")
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args()
    go = args.go and not args.dry

    win = gui()
    print("gui:", win.hwnd if win else None, flush=True)
    if win is None:
        return 2
    win.foreground()
    time.sleep(0.8)
    img = W.capture_window_np(win)

    hit = find(img, win, "停止循环", y_min=0.80)
    if hit is None:
        hit = find(img, win, "停止中", y_min=0.80)
    if hit is None:
        print("底部没有「停止循环」——循环可能没在跑（按钮是「常驻循环」）", flush=True)
        b = find(img, win, "常驻循环", y_min=0.80)
        print("底部按钮:", b, flush=True)
        return 3
    x, y, text = hit
    print(f"停止按钮: ({x},{y}) 文本={text!r}", flush=True)
    if not go:
        return 0
    W.click_at(x, y, human=True)
    time.sleep(3.0)
    # 等按钮变回「常驻循环」或状态栏出现"已停止"
    for i in range(20):
        time.sleep(1.0)
        img = W.capture_window_np(win)
        if find(img, win, "常驻循环", y_min=0.80) is not None:
            print(f"已停止（{i + 1}s，按钮变回「常驻循环」）", flush=True)
            return 0
    print("点了停止但 20s 内没看到按钮恢复，请人工确认", flush=True)
    return 4


if __name__ == "__main__":
    raise SystemExit(main())
