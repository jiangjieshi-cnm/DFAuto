# -*- coding: utf-8 -*-
"""从「主菜单/模式选择」进到有顶栏（特勤处|部门|交易行）的行动准备大厅.

    .venv/Scripts/python.exe _goto_hub.py [--dry]

步骤：关掉误触的「退出游戏」确认框 → 点「前往游玩」→ 等界面 → 打印顶栏是否出现特勤处。
只做导航，不点匹配/部署。
"""
from __future__ import annotations

import sys
import time

sys.path.insert(0, "src")

from dfauto import config as C  # noqa: E402
from dfauto.session import GameSession  # noqa: E402


def log(msg, level="info"):
    print(f"[{time.strftime('%H:%M:%S')}] {level.upper():7s} {msg}", flush=True)


def main() -> int:
    dry = "--dry" in sys.argv
    cfg = C.load()
    s = GameSession(cfg, dry_run=False, log_cb=log)
    if not s.ensure_window():
        log("游戏窗口没准备好", "error")
        return 2
    s.win.foreground()
    time.sleep(0.8)

    # 1) 确认框
    for _ in range(3):
        if not s.click_text("返回", min_score=0.5, timeout=2.5):
            break
        log("关掉了确认框（返回）")
        time.sleep(1.2)
        s.invalidate()

    lines = s.read(force=True)
    texts = [ln.text.strip() for ln in lines]
    log(f"当前可见 {len(texts)} 行；含顶栏关键词："
        f"{[t for t in texts if any(k in t for k in ('特勤处', '部门', '交易行'))][:6]}")
    if any("特勤处" in t for t in texts):
        log("已经在带顶栏的大厅里，不需要再进")
        return 0

    hit = None
    for name in ("前往游玩", "烽火地带", "行动准备"):
        hit = s.click_text(name, min_score=0.5, timeout=3.0)
        if hit:
            log(f"点了「{name}」")
            break
    if not hit:
        log("没找到入口（前往游玩/烽火地带）", "error")
        return 3
    if dry:
        return 0

    time.sleep(6.0)
    s.invalidate()
    lines = s.read(force=True)
    texts = [ln.text.strip() for ln in lines]
    top = [t for t in texts if any(k in t for k in ('特勤处', '部门', '交易行'))]
    log(f"进入后可见 {len(texts)} 行；顶栏关键词：{top[:8]}")
    return 0 if top else 4


if __name__ == "__main__":
    raise SystemExit(main())
