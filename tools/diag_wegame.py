# -*- coding: utf-8 -*-
"""诊断：WeGame 窗口的命中测试与子窗口结构（排查点击不生效原因）。

用法： python tools/diag_wegame.py
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import winio  # noqa: E402

u = winio.user32


def info(h):
    if not h:
        return None
    buf = ctypes.create_unicode_buffer(200)
    u.GetWindowTextW(h, buf, 200)
    cls = ctypes.create_unicode_buffer(200)
    u.GetClassNameW(h, cls, 200)
    pid = wintypes.DWORD()
    u.GetWindowThreadProcessId(h, ctypes.byref(pid))
    r = wintypes.RECT()
    u.GetWindowRect(h, ctypes.byref(r))
    return {"hwnd": int(h), "pid": int(pid.value), "title": buf.value, "cls": cls.value,
            "rect": (r.left, r.top, r.right, r.bottom),
            "visible": bool(u.IsWindowVisible(h))}


def children(h, depth=0, out=None):
    if out is None:
        out = []
    child = u.GetWindow(h, 5)  # GW_CHILD
    while child:
        out.append((depth, info(child)))
        if depth < 3:
            children(child, depth + 1, out)
        child = u.GetWindow(child, 2)  # GW_HWNDNEXT
    return out


def main() -> int:
    wg = [w for w in winio.iter_windows()
          if (w.exe or "").endswith("browser.exe") and w.title == "WeGame"]
    if not wg:
        print("WeGame window not found")
        return 1
    w = wg[0]
    print("WG", info(w.hwnd))
    print("exstyle", hex(u.GetWindowLongW(w.hwnd, -20) & 0xFFFFFFFF),
          "style", hex(u.GetWindowLongW(w.hwnd, -16) & 0xFFFFFFFF))
    for pt in [(1471, 913), (1300, 900), (900, 500), (1650, 700), (200, 200)]:
        print("point", pt, info(u.WindowFromPoint(wintypes.POINT(*pt))))
    print("--- children")
    for depth, ci in children(w.hwnd):
        if ci is None:
            continue
        print(" " * depth * 2, ci)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
