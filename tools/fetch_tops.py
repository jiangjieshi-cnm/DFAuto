# -*- coding: utf-8 -*-
"""查 zxfps 昨日/当日涨跌榜 Top，用于挑一个"目标子弹"做买/卖学习。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.market import zxfps_client as zx  # noqa: E402


def show(tag: str, rows) -> None:
    print("=" * 20, tag, f"({len(rows)} 行)")
    for r in rows or []:
        print("  ", json.dumps(r, ensure_ascii=False)[:400])


def main() -> int:
    c = zx.get_client()
    for period in ("1", "7-1", "7-2"):
        for cat in ("ammo", "item", "collectible"):
            try:
                rows = c.fetch_tops(cat, period, 10)
            except Exception as exc:  # noqa: BLE001
                print(f"[{cat} {period}] 失败: {type(exc).__name__}: {exc}")
                continue
            if rows:
                show(f"{cat} period={period}", rows)
    try:
        show("ammo_zr_yc 昨日倒子弹收益", c.fetch_ammo_zr_yc(-1))
    except Exception as exc:  # noqa: BLE001
        print("ammo_zr_yc 失败:", exc)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
