# -*- coding: utf-8 -*-
"""临时最小化 DSH 窗口，让游戏窗口可见（截图/点击才能拿到游戏画面）."""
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
SW_MINIMIZE = 6
SW_RESTORE = 9


def find_dsh_hwnd() -> int | None:
    out: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def _cb(hwnd, lparam):  # noqa: ANN001
        if not user32.IsWindowVisible(hwnd) or user32.GetWindowTextLengthW(hwnd) == 0:
            return True
        buf = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(hwnd, buf, 512)
        title = buf.value
        if "DeepSeek" in title or "三角洲自动制造盈利工具开发" in title:
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if "deepseek" in winio._exe_name(pid.value).lower():
                out.append(int(hwnd))
        return True

    user32.EnumWindows(_cb, 0)
    return out[0] if out else None


def main() -> int:
    dsh = find_dsh_hwnd()
    print("DSH hwnd:", dsh)
    if dsh:
        user32.ShowWindow(dsh, SW_MINIMIZE)
        print("已最小化 DSH 窗口")
    game = winio.find_game_window()
    if game is None:
        print("游戏窗口不存在")
        return 1
    game.foreground()
    print("游戏前台:", game.is_foreground())
    r = send("cap", {"tag": "after_min_dsh"}, timeout=180)
    print("SHOT", r.get("shot"))
    for ln in (r.get("ocr") or [])[:25]:
        c = ln["center"]
        print(f"{c[1]:.3f} {c[0]:.3f} {ln['text']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
