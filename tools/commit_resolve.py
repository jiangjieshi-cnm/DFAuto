# -*- coding: utf-8 -*-
"""未决提交的清账工具（2026-12-04 口径 A 的配套）.

口径 A 删掉了"按挂单列表自动清账"——因为挂单区 OCR 经常整片读不到，
拿它当证据会把真上架成功的单判成未上架，下一轮重复上架。

代价是：未决提交必须由人确认后清账，否则那一笔的同名任务会被
CommitLog.begin() 永久拦住（返回 unknown、不执行），表现为"某一项
永远不动"。这个工具就是那条清账的口子。

用法：
    python tools/commit_resolve.py --list
    python tools/commit_resolve.py --fail op1796334670153   # 确认没成交
    python tools/commit_resolve.py --done op1796334670153   # 确认已成交
    python tools/commit_resolve.py --fail op1796334670153 --note "交易行无此单"

判断依据（自己去游戏里看一眼再定）：
    * 挂单里有这件、售位数对得上 → --done
    * 挂单里没有、售位也没占 → --fail（下一轮会重试）
    * 界面读不准、看不清  → 先别清，等看清楚了再说
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.loop_lock import CommitLog  # noqa: E402


def _fmt(ts: float) -> str:
    try:
        return time.strftime("%m-%d %H:%M", time.localtime(float(ts or 0)))
    except (TypeError, ValueError, OSError):
        return "?"


def main() -> int:
    ap = argparse.ArgumentParser(description="未决提交清账")
    ap.add_argument("--list", action="store_true", help="列出未决提交")
    ap.add_argument("--fail", metavar="OP_ID", help="标记为未成交（允许下轮重试）")
    ap.add_argument("--done", metavar="OP_ID", help="标记为已成交（不再重试）")
    ap.add_argument("--note", default="", help="清账备注，写进账本")
    ap.add_argument("--root", default=None, help="账本目录（默认 data/loop）")
    args = ap.parse_args()

    cl = CommitLog(args.root or (ROOT / "data" / "loop"))
    if args.fail or args.done:
        op_id = args.fail or args.done
        state = "failed" if args.fail else "done"
        note = args.note or "人工确认后清账"
        cur = [c for c in cl.load() if c.op_id == op_id]
        if not cur:
            print(f"[x] 账本里没有 op_id={op_id}；先 --list 看看")
            return 2
        if cur[0].state != "unknown":
            print(f"[!] {op_id} 当前是 {cur[0].state}，不是未决状态，不处理")
            return 3
        r = cl.resolve(op_id, state, note)
        print(f"[ok] {op_id} → {r.state}：{note}")
        return 0

    unk = cl.unknown()
    if not unk:
        print("[i] 没有未决提交")
        return 0
    print(f"未决提交 {len(unk)} 笔（界面确认后再清账）：")
    for c in unk:
        d = getattr(c, "detail", None) or {}
        name = d.get("name") or d.get("output") or d.get("item") or "?"
        print(f"  {c.op_id}  {c.action:<8} {name}  起于 {_fmt(c.updated_at)}")
    print("\n  --fail <op_id>  确认没成交（下轮重试）")
    print("  --done <op_id>  确认已成交（不再重试）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
