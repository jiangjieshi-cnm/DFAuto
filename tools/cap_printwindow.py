# -*- coding: utf-8 -*-
"""用 PrintWindow 抓取被遮挡的游戏窗口（不依赖前台/不被其它窗口覆盖）.

用于 DSH 窗口盖住游戏、或游戏被其它窗口遮挡时仍能截图。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import winio  # noqa: E402

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

PW_RENDERFULLCONTENT = 0x00000002


def grab(hwnd: int, x: int, y: int, w: int, h: int) -> Image.Image:
    hdc_win = user32.GetWindowDC(hwnd)
    hdc_mem = gdi32.CreateCompatibleDC(hdc_win)
    bmp = gdi32.CreateCompatibleBitmap(hdc_win, w, h)
    gdi32.SelectObject(hdc_mem, bmp)
    ok = user32.PrintWindow(hwnd, hdc_mem, PW_RENDERFULLCONTENT)
    print("PrintWindow ok=", ok)
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi32.BitBlt(hdc_mem, 0, 0, w, h, hdc_mem, 0, 0, 0x00CC0020)  # no-op placeholder
    # 取位图数据
    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                    ("biPlanes", wt.WORD), ("biBitCount", wt.WORD),
                    ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                    ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
                    ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]
    bi = BITMAPINFOHEADER()
    bi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.biWidth = w
    bi.biHeight = -h  # top-down
    bi.biPlanes = 1
    bi.biBitCount = 32
    bi.biCompression = 0
    lines = gdi32.GetDIBits(hdc_mem, bmp, 0, h, buf, ctypes.byref(bi), 0)
    print("GetDIBits lines=", lines)
    arr = np.frombuffer(buf.raw[:w * h * 4], dtype=np.uint8).reshape((h, w, 4))
    img = Image.fromarray(arr[:, :, [2, 1, 0]])
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(hdc_mem)
    user32.ReleaseDC(hwnd, hdc_win)
    return img


def main() -> int:
    win = winio.find_game_window()
    if win is None:
        print("找不到游戏窗口")
        return 1
    l, t, r, b = win.client_rect()
    print("game window:", win.hwnd, win.title, "client", (l, t, r, b))
    img = grab(win.hwnd, l, t, r - l, b - t)
    out = ROOT / "_shots" / "printwindow_test.png"
    img.save(out)
    print("saved", out, img.size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
