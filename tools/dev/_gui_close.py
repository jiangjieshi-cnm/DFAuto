# -*- coding: utf-8 -*-
"""只关 DFAuto GUI 窗口（WM_CLOSE，等价点右上角 ×），不重启、不点按钮.

    .venv/Scripts/python.exe _gui_close.py

_on_close 会先 request_stop、等循环线程收尾（最多 30s）、清安全阀，
所以退出是干净的（status.json clean=True），看护不会把死掉的进程当崩溃拉起。
"""
from __future__ import annotations

import ctypes
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from dfauto import winio as W  # noqa: E402

TITLE = "DFAuto · 三角洲行动特勤处自动制造"
WM_CLOSE = 0x0010


def gui():
    for w in W.iter_windows():
        if TITLE in (w.title or ""):
            return w
    return None


def main() -> int:
    win = gui()
    print("gui:", win.hwnd if win else None, flush=True)
    if win is None:
        return 2
    ctypes.windll.user32.PostMessageW(win.hwnd, WM_CLOSE, 0, 0)
    for i in range(60):
        time.sleep(1.0)
        if gui() is None:
            print(f"GUI 已关闭（{i + 1}s）", flush=True)
            return 0
    print("60s 后窗口仍在（可能有确认框），需人工处理", flush=True)
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
