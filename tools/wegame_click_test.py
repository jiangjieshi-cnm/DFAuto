# -*- coding: utf-8 -*-
"""WeGame「启动」按钮点击实验：对比 SendInput / PostMessage 两种方式，观察是否触发启动。

用法： python tools/wegame_click_test.py <mode>  (mode = sendinput | postmsg | both)
"""
from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import winio  # noqa: E402

u = winio.user32

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
MK_LBUTTON = 0x0001


def find_wegame():
    ws = [w for w in winio.iter_windows()
          if (w.exe or "").endswith("browser.exe") and w.title == "WeGame"]
    return ws[0] if ws else None


def render_child(hwnd: int) -> int:
    child = u.GetWindow(hwnd, 5)
    while child:
        cls = ctypes.create_unicode_buffer(200)
        u.GetClassNameW(child, cls, 200)
        if cls.value == "Chrome_RenderWidgetHostHWND":
            return child
        child = u.GetWindow(child, 2)
    return 0


def make_lparam(x: int, y: int) -> int:
    return (y << 16) | (x & 0xFFFF)


def main(argv: list[str]) -> int:
    mode = argv[0] if argv else "both"
    wg = find_wegame()
    if not wg:
        print("no WeGame window")
        return 1
    l, t, r, b = wg.client_rect()
    print("WG", wg.hwnd, (l, t, r, b), "fg", wg.is_foreground())
    # 激活并置前
    winio.user32.ShowWindow(wg.hwnd, 9)
    time.sleep(0.2)
    wg.foreground()
    time.sleep(0.4)
    print("after foreground, fg?", wg.is_foreground(), "GetForegroundWindow", u.GetForegroundWindow())
    # 按钮位置：窗口内 (1311, 847)（截图实测 启动 按钮中心）
    sx, sy = l + 1311, t + 847
    child = render_child(wg.hwnd)
    print("button screen", (sx, sy), "render child", child)
    if mode in ("sendinput", "both"):
        winio.move_human(sx, sy)
        time.sleep(0.2)
        winio.click_at(sx, sy, human=False)
        print("sent SendInput click")
        time.sleep(0.6)
        winio.click_at(sx, sy, human=False)
        print("sent second SendInput click")
    if mode in ("postmsg", "both"):
        cxp, cyp = sx - l, sy - t
        for _ in range(2):
            u.PostMessageW(child, WM_MOUSEMOVE, 0, make_lparam(cxp, cyp))
            u.PostMessageW(child, WM_LBUTTONDOWN, MK_LBUTTON, make_lparam(cxp, cyp))
            time.sleep(0.06)
            u.PostMessageW(child, WM_LBUTTONUP, 0, make_lparam(cxp, cyp))
            time.sleep(0.4)
        print("sent PostMessage clicks to child")
    time.sleep(2.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
