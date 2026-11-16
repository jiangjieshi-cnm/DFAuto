# -*- coding: utf-8 -*-
"""列出全部顶层窗口（含隐藏/零尺寸），按 exe/关键字过滤。用于找 WeGame 主窗口。

用法： python tools/win_scan_all.py [wegame|delta|三角洲]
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
k32 = winio.kernel32

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def exe_of(pid: int) -> str:
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return Path(buf.value).name
        return ""
    finally:
        k32.CloseHandle(h)


def main(argv: list[str]) -> int:
    kw = (argv[0] if argv else "").lower()
    rows: list[dict] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, lparam):  # noqa: ANN001
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        exe = exe_of(pid.value)
        length = u.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 2)
        u.GetWindowTextW(hwnd, buf, length + 2)
        cls = ctypes.create_unicode_buffer(256)
        u.GetClassNameW(hwnd, cls, 256)
        r = wintypes.RECT()
        u.GetWindowRect(hwnd, ctypes.byref(r))
        rows.append({
            "hwnd": int(hwnd), "pid": int(pid.value), "exe": exe,
            "title": buf.value, "class": cls.value,
            "visible": bool(u.IsWindowVisible(hwnd)),
            "min": bool(u.IsIconic(hwnd)),
            "rect": (r.left, r.top, r.right, r.bottom),
            "size": (r.right - r.left, r.bottom - r.top),
        })
        return True

    u.EnumWindows(cb, 0)
    for row in rows:
        blob = f'{row["exe"]} {row["title"]} {row["class"]}'.lower()
        if kw and kw not in blob:
            continue
        if row["size"] == (0, 0) and not kw:
            continue
        print(row)
    print(f"总窗口 {len(rows)}，匹配 {sum(1 for r in rows if kw in f'{r['exe']} {r['title']} {r['class']}'.lower()) if kw else 'n/a'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
