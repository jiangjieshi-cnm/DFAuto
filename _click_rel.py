# -*- coding: utf-8 -*-
"""在游戏窗口里按相对坐标点一下（先切前台，保证点的是游戏不是 GUI 窗口）.

    .venv/Scripts/python.exe _click_rel.py 0.34 0.667 [--shot name]
"""
from __future__ import annotations

import sys
import time

sys.path.insert(0, "src")

from dfauto import winio as W  # noqa: E402


def main() -> int:
    rx, ry = float(sys.argv[1]), float(sys.argv[2])
    name = ""
    if "--shot" in sys.argv:
        name = sys.argv[sys.argv.index("--shot") + 1]
    win = None
    for w in W.iter_windows():
        if "三角洲" in (w.title or ""):
            win = w
            break
    if win is None:
        print("游戏窗口不在")
        return 2
    win.foreground()
    time.sleep(0.9)
    l, t, w_, h_ = win.client_rect()
    x, y = int(l + rx * w_), int(t + ry * h_)
    print(f"click abs=({x},{y}) client=({l},{t},{w_},{h_})")
    W.click_at(x, y, human=True)
    if name:
        time.sleep(1.2)
        from PIL import Image
        Image.fromarray(W.capture_window_np(win)[:, :, ::-1]).save(f"_shots/{name}.png")
        print("shot", name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
