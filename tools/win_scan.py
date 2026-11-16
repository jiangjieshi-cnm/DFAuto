# -*- coding: utf-8 -*-
"""窗口扫描：列出 WeGame / 三角洲行动 相关窗口状态（含是否最小化）。

用法： python tools/win_scan.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import winio  # noqa: E402

user32 = winio.user32


def _visible(hwnd) -> bool:
    return bool(user32.IsWindowVisible(hwnd))


def _minimized(hwnd) -> bool:
    return bool(user32.IsIconic(hwnd))


def main() -> int:
    rows = []
    for w in winio.iter_windows():
        title = (w.title or "").strip()
        exe = (w.exe or "").lower()
        if not title and "wegame" not in exe and "deltaforce" not in exe:
            continue
        if "wegame" not in exe and "deltaforce" not in exe and "三角洲" not in title and "wegame" not in title.lower():
            continue
        try:
            rect = w.rect() if callable(getattr(w, "rect", None)) else getattr(w, "rect", None)
        except Exception:  # noqa: BLE001
            rect = None
        rows.append({
            "hwnd": w.hwnd, "title": title, "exe": Path(w.exe).name if w.exe else "",
            "visible": _visible(w.hwnd), "minimized": _minimized(w.hwnd),
            "rect": rect,
            "client": w.client_rect() if w.client_size() != (0, 0) else None,
            "foreground": w.is_foreground(),
        })
    for r in rows:
        print(r)
    print(f"\n共 {len(rows)} 个相关窗口；虚拟屏幕={winio.virtual_screen()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
