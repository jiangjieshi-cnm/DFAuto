# -*- coding: utf-8 -*-
"""枚举当前可见顶层窗口（Z 序） + 全屏截图，排查到底是谁盖住了游戏."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from dfauto import winio  # noqa: E402
from live_cli import send  # noqa: E402

user32 = ctypes.windll.user32
user32.GetWindow.argtypes = [wt.HWND, wt.UINT]
user32.GetWindow.restype = wt.HWND
GW_HWNDFIRST = 0
GW_HWNDNEXT = 2


def enum_z() -> list[dict]:
    rows = []
    hwnd = user32.GetWindow(user32.GetDesktopWindow(), GW_HWNDFIRST) if False else user32.GetTopWindow(0)
    seen = 0
    while hwnd and seen < 80:
        seen += 1
        if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0:
            buf = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, buf, 512)
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            rect = wt.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            ex = user32.GetWindowLongW(hwnd, -20) & 0xFFFFFFFF
            rows.append({"hwnd": int(hwnd), "pid": int(pid.value),
                         "exe": winio._exe_name(pid.value), "title": buf.value[:60],
                         "rect": (rect.left, rect.top, rect.right, rect.bottom),
                         "topmost": bool(ex & 0x8)})
        hwnd = user32.GetWindow(hwnd, GW_HWNDNEXT)
        if not hwnd:
            break
    return rows


def main() -> int:
    print("=== Z 序可见窗口（上→下） ===")
    for r in enum_z():
        print(f"  {r['hwnd']:>10} pid={r['pid']:<7} {r['exe'][:28]:<28} top={int(r['topmost'])} "
              f"{r['rect']} {r['title']}")
    g = winio.find_game_window()
    print("\nfind_game_window:", None if g is None else (g.hwnd, g.title, g.client_rect()))
    # 全屏截图
    r = send("screen_cap", {"path": str(ROOT / "_shots" / "fullscreen_debug.png")}, timeout=120)
    print("fullscreen:", r.get("shot"))
    r2 = send("cap", {"tag": "game_cap_debug"}, timeout=120)
    print("game cap:", r2.get("shot"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
