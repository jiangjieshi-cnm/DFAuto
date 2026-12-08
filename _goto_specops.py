# -*- coding: utf-8 -*-
"""把游戏拉回「特勤处总览」页（处理 ESC 误触弹出的「退出游戏」确认框）.

    .venv/Scripts/python.exe _goto_specops.py

背景：2026-12-01 23:06 启动对账时，scan_home_slots 的「ESC 后退重认」在大厅页
按了 ESC，游戏弹出「退出游戏 / 返回」确认框，之后 OCR 全黑，对账 hold 退出 code=3。
这里先关掉确认框，再走正常导航回总览页，最后读一遍四个槽位自证。
"""
from __future__ import annotations

import sys
import time

sys.path.insert(0, "src")

from dfauto import config as C  # noqa: E402
from dfauto.flows import GameFlows  # noqa: E402
from dfauto.session import GameSession  # noqa: E402


def log(msg, level="info"):
    print(f"[{time.strftime('%H:%M:%S')}] {level.upper():7s} {msg}", flush=True)


def main() -> int:
    cfg = C.load()
    s = GameSession(cfg, dry_run=False, log_cb=log)
    if not s.ensure_window():
        log("游戏窗口没准备好", "error")
        return 2
    f = GameFlows(s)
    s.win.foreground()
    time.sleep(0.8)

    for rnd in range(3):
        lines = s.read(force=True)
        texts = [ln.text.replace(" ", "") for ln in lines]
        if not any("退出游戏" in t or t == "返回" for t in texts):
            break
        log(f"检测到确认框（命中 {[t for t in texts if '退出' in t or t == '返回']}），点「返回」", "warn")
        hit = s.click_text("返回", min_score=0.5, timeout=4.0)
        log(f"点返回 → {hit}")
        time.sleep(1.5)
        s.invalidate()

    ok = f.ensure_specops_home()
    log(f"ensure_specops_home → {ok}")
    slots = f.scan_home_slots() if ok else []
    for st in slots:
        log(f"{getattr(st,'facility','?'):10s} {getattr(st,'state','?'):8s} "
            f"left={getattr(st,'seconds_left',None)} {getattr(st,'text','')[:40]!r}")
    return 0 if (ok and slots) else 3


if __name__ == "__main__":
    raise SystemExit(main())
