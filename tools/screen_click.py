# -*- coding: utf-8 -*-
"""屏幕级点击/截图（普通权限即可，用于 WeGame/任务栏等 Medium 进程）。

用法：
  python tools/screen_click.py x y [--wait 1.2] [--cap 路径.png]
  python tools/screen_cap.py 路径.png
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import winio  # noqa: E402
from dfauto.submit_guard import BypassBlocked, guard_bus_action  # noqa: E402


def cap(path: Path) -> None:
    from PIL import ImageGrab
    path.parent.mkdir(parents=True, exist_ok=True)
    ImageGrab.grab().save(str(path))
    print(f"cap -> {path}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("x", type=int, nargs="?")
    ap.add_argument("y", type=int, nargs="?")
    ap.add_argument("--wait", type=float, default=1.2)
    ap.add_argument("--cap", default="")
    ap.add_argument("--button", default="left")
    ns = ap.parse_args(argv)
    if ns.x is not None and ns.y is not None:
        try:
            guard_bus_action("screen_click")
        except BypassBlocked as exc:
            print(f"[blocked] 屏幕点击被安全守卫拒绝: {exc}")
            return 3
        winio.click_at(int(ns.x), int(ns.y), human=True, button=ns.button)
        print(f"click ({ns.x},{ns.y})")
        time.sleep(ns.wait)
    if ns.cap:
        cap(ROOT / ns.cap)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
