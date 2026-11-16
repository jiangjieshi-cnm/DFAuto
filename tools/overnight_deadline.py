#!/usr/bin/env python
"""6I-Overnight 实际截止时间检查器。

绝对停止：2026-11-16 07:50:00 Asia/Shanghai。
07:40 后禁止新任务/新代码/新测试批次；07:45 后禁止真实输入与启动测试；
07:48 后只允许保存报告；07:50 后任何工作都返回拒绝。
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, time, timedelta, timezone

TZ = timezone(timedelta(hours=8), "Asia/Shanghai")
DATE = (2026, 11, 16)
STOP_NEW = datetime(*DATE, 7, 40, tzinfo=TZ)
KILL_RUNNING = datetime(*DATE, 7, 45, tzinfo=TZ)
REPORT_ONLY = datetime(*DATE, 7, 48, tzinfo=TZ)
HARD_STOP = datetime(*DATE, 7, 50, tzinfo=TZ)


def now() -> datetime:
    return datetime.now(TZ)


def minutes_left(deadline: datetime | None = None) -> float:
    return ((deadline or HARD_STOP) - now()).total_seconds() / 60.0


def allow_new_work() -> bool:
    return now() < STOP_NEW


def allow_input() -> bool:
    return now() < KILL_RUNNING


def allow_test_batch() -> bool:
    return now() < KILL_RUNNING


def allow_report_only() -> bool:
    return now() < HARD_STOP


def require(phase: str) -> dict:
    t = now()
    checks = {
        "new_work": allow_new_work(),
        "input": allow_input(),
        "test_batch": allow_test_batch(),
        "report_only": allow_report_only(),
    }
    key = {"new": "new_work", "input": "input", "test": "test_batch",
           "report": "report_only"}.get(phase, "new_work")
    ok = checks[key]
    return {
        "at": t.isoformat(timespec="seconds"),
        "phase": phase,
        "allowed": ok,
        "minutes_to_hard_stop": round(minutes_left(), 2),
        "minutes_to_0740": round(minutes_left(STOP_NEW), 2),
        "minutes_to_0745": round(minutes_left(KILL_RUNNING), 2),
        "checks": checks,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", choices=("new", "input", "test", "report"), default="new")
    ap.add_argument("--json", action="store_true")
    ns = ap.parse_args()
    r = require(ns.phase)
    print(json.dumps(r, ensure_ascii=False))
    return 0 if r["allowed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
