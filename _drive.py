"""临时键鼠驱动脚本（人工操作替代品，不进包、不进测试）。

用法::

    python _drive.py shot out.png
    python _drive.py lines                 # 全屏 OCR，打印 文本 / 中心 / 框
    python _drive.py find 常驻循环
    python _drive.py click 常驻循环 [--nth 0] [--roi x0 y0 x1 y1] [--dry]
    python _drive.py clickxy 500 600 [--dry]
    python _drive.py type "9x39"
    python _drive.py key enter
    python _drive.py rects                 # 列出可见窗口矩形
"""
from __future__ import annotations

import json
import sys

import numpy as np

try:  # 物理像素坐标，避免 DPI 缩放错位
    import ctypes

    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:  # noqa: BLE001
    pass


def _pg():
    """统一的 pyautogui 入口：关掉角落 fail-safe（否则鼠标停在 (0,0) 时按键会抛异常）."""
    import pyautogui

    pyautogui.FAILSAFE = False
    pyautogui.PAUSE = 0.05
    return pyautogui


def grab(roi=None):
    import mss

    with mss.mss() as s:
        mon = s.monitors[0]
        left, top = 0, 0
        width, height = mon["width"], mon["height"]
        if roi:
            left, top, width, height = int(roi[0]), int(roi[1]), int(roi[2] - roi[0]), int(roi[3] - roi[1])
        im = s.grab({"left": left, "top": top, "width": width, "height": height})
        arr = np.array(im)[:, :, :3][:, :, ::-1]  # BGRA->BGR
    return arr, left, top


def ocr_lines(roi=None, scale=1.0):
    from dfauto.perception import legacy_ocr

    img, ox, oy = grab(roi)
    ocr = legacy_ocr()
    lines = ocr.read(img, scale=scale, min_score=0.3) or []
    out = []
    for ln in lines:
        x0, y0, x1, y1 = ln.box
        out.append({
            "text": str(ln.text),
            "score": round(float(ln.score), 3),
            "cx": round(ox + (x0 + x1) / 2.0, 1),
            "cy": round(oy + (y0 + y1) / 2.0, 1),
            "box": [round(ox + x0), round(oy + y0), round(ox + x1), round(oy + y1)],
        })
    return out


def find(text, roi=None, scale=1.0, exact=False):
    hits = []
    for ln in ocr_lines(roi, scale=scale):
        t = ln["text"]
        if (t == text) if exact else (text in t):
            hits.append(ln)
    return hits


def do_click(x, y, dry=False, double=False):
    if dry:
        print(f"[dry] click ({x},{y})")
        return
    pg = _pg()
    pg.moveTo(x, y, duration=0.18)
    pg.click(clicks=2 if double else 1, interval=0.08)
    print(f"clicked ({x},{y})")


def main(argv):
    cmd = argv[0] if argv else "lines"
    args = argv[1:]
    dry = "--dry" in args
    double = "--dbl" in args
    args = [a for a in args if a not in ("--dry", "--dbl")]
    roi = None
    if "--roi" in args:
        i = args.index("--roi")
        roi = [float(v) for v in args[i + 1:i + 5]]
        del args[i:i + 5]
    if "--nth" in args:
        i = args.index("--nth")
        nth = int(args[i + 1])
        del args[i:i + 2]
    else:
        nth = 0

    if cmd == "wait":
        import time

        limit = float(args[0]) if args else 120.0
        started = time.time()
        while time.time() - started < limit:
            img, _, _ = grab([0, 0, 200, 120])
            if float(img.mean()) > 1:
                print(f"display ok after {time.time() - started:.0f}s")
                return
            time.sleep(2)
        print("display still black")
        raise SystemExit(4)
    if cmd == "shot":
        from PIL import Image

        path = args[0] if args else "_shots/win_full.png"
        img, _, _ = grab(roi)
        Image.fromarray(img[:, :, ::-1]).save(path)
        print("saved", path)
    elif cmd == "lines":
        for ln in ocr_lines(roi, scale=float(args[0]) if args else 1.0):
            print(json.dumps(ln, ensure_ascii=False))
    elif cmd == "find":
        hits = find(args[0], roi)
        for h in hits:
            print(json.dumps(h, ensure_ascii=False))
        print(f"-- {len(hits)} hits")
    elif cmd == "click":
        hits = find(args[0], roi)
        if len(hits) <= nth:
            print(f"NOT FOUND: {args[0]}")
            raise SystemExit(3)
        h = hits[nth]
        print(json.dumps(h, ensure_ascii=False))
        do_click(h["cx"], h["cy"], dry, double)
    elif cmd == "clickxy":
        do_click(float(args[0]), float(args[1]), dry, double)
    elif cmd == "clip":
        import ctypes

        text = args[0]
        CF_UNICODETEXT = 13
        GMEM_MOVEABLE = 0x0002
        u = ctypes.windll.user32
        k = ctypes.windll.kernel32
        k.GlobalAlloc.restype = ctypes.c_void_p
        k.GlobalLock.restype = ctypes.c_void_p
        k.GlobalLock.argtypes = [ctypes.c_void_p]
        k.GlobalUnlock.argtypes = [ctypes.c_void_p]
        u.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        data = text.encode("utf-16-le") + b"\x00\x00"
        h = k.GlobalAlloc(GMEM_MOVEABLE, len(data))
        p = k.GlobalLock(h)
        ctypes.memmove(p, data, len(data))
        k.GlobalUnlock(h)
        u.OpenClipboard(0)
        u.EmptyClipboard()
        u.SetClipboardData(CF_UNICODETEXT, h)
        u.CloseClipboard()
        print("clip set", text)
    elif cmd == "paste":
        _pg().hotkey("ctrl", "v")
        print("pasted")
    elif cmd == "type":
        if dry:
            print("[dry] type", args[0])
        else:
            _pg().write(args[0], interval=0.05)
            print("typed", args[0])
    elif cmd == "key":
        keys = args[0].split("+")
        if dry:
            print("[dry] key", keys)
        else:
            if len(keys) > 1:
                _pg().hotkey(*keys)
            else:
                _pg().press(keys[0])
            print("key", keys)
    elif cmd == "rects":
        import ctypes
        import ctypes.wintypes as wt

        u = ctypes.windll.user32
        res = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
        def cb(h, l):
            if u.IsWindowVisible(h):
                n = u.GetWindowTextLengthW(h)
                if n:
                    b = ctypes.create_unicode_buffer(n + 1)
                    u.GetWindowTextW(h, b, n + 1)
                    r = wt.RECT()
                    u.GetWindowRect(h, ctypes.byref(r))
                    cr = wt.RECT()
                    u.GetClientRect(h, ctypes.byref(cr))
                    res.append({"title": b.value, "hwnd": int(h),
                                "rect": [r.left, r.top, r.right, r.bottom],
                                "client": [cr.right, cr.bottom]})
            return True

        u.EnumWindows(cb, 0)
        for r in res:
            print(json.dumps(r, ensure_ascii=False))
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
