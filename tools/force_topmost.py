# -*- coding: utf-8 -*-
"""将游戏窗口临时置顶（TOPMOST）并截图，验证是否绕过遮挡；随后恢复."""
from __future__ import annotations

import ctypes
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from dfauto import winio  # noqa: E402
from live_cli import send  # noqa: E402

user32 = ctypes.windll.user32
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_SHOWWINDOW = 0x0040

GS_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008


def main() -> int:
    win = winio.find_game_window()
    if win is None:
        print("找不到游戏窗口")
        return 1
    hwnd = win.hwnd
    ex = user32.GetWindowLongW(hwnd, GS_EXSTYLE) & 0xFFFFFFFF
    print("game exstyle topmost:", bool(ex & WS_EX_TOPMOST))
    # 置顶 + 前台
    user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                        SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
    time.sleep(0.3)
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.8)
    print("foreground:", bool(user32.GetForegroundWindow() == hwnd))
    r = send("cap", {"tag": "topmost_cap"}, timeout=180)
    print("SHOT", r.get("shot"))
    for ln in (r.get("ocr") or [])[:20]:
        c = ln["center"]
        print(f"{c[1]:.3f} {c[0]:.3f} {ln['text']}")
    # 恢复非置顶
    user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0,
                        SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
