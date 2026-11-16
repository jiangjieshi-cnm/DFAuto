# -*- coding: utf-8 -*-
"""窗口控制小工具：显示/前置/截图（用于 WeGame 启动器）。

用法：
  python tools/win_ctl.py hwins [关键字]        # 列出窗口（含隐藏）
  python tools/win_ctl.py show <hwnd>           # 还原并置前
  python tools/win_ctl.py hide <hwnd>
  python tools/win_ctl.py cap <hwnd> <out.png>  # 截取该窗口矩形到 png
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

SW_HIDE = 0
SW_SHOW = 5
SW_RESTORE = 9


def _rect(hwnd: int):
    r = wintypes.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def show(hwnd: int) -> None:
    u.ShowWindow(hwnd, SW_RESTORE)
    time.sleep(0.2)
    u.ShowWindow(hwnd, SW_SHOW)
    time.sleep(0.2)
    u.SetForegroundWindow(hwnd)
    time.sleep(0.3)
    print(f"show {hwnd}: visible={bool(u.IsWindowVisible(hwnd))} rect={_rect(hwnd)}")


def hide(hwnd: int) -> None:
    u.ShowWindow(hwnd, SW_HIDE)
    print(f"hide {hwnd}")


def cap(hwnd: int, out: Path) -> None:
    import cv2
    r = _rect(hwnd)
    l, t, rr, b = r
    if rr - l <= 0 or b - t <= 0:
        print(f"窗口尺寸为 0（可能仍在托盘/隐藏）：rect={r}")
        return
    img = winio.capture_region(l, t, rr, b)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(out))
    print(f"cap {hwnd} rect={r} -> {out} ({img.size[0]}x{img.size[1]})")


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 1
    cmd = argv[0]
    if cmd == "show" and len(argv) >= 2:
        show(int(argv[1]))
        return 0
    if cmd == "hide" and len(argv) >= 2:
        hide(int(argv[1]))
        return 0
    if cmd == "cap" and len(argv) >= 3:
        cap(int(argv[1]), ROOT / argv[2])
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
