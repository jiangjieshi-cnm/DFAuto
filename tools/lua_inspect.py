# -*- coding: utf-8 -*-
"""从已提取的 Lua 字符串常量里，聚焦交易行/仓库/制造相关的 UI 业务逻辑字段与文案."""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
STR = DATA / "lua_strings.jsonl"

FOCUS = ["Market", "Auction", "Trade", "Sell", "Buy", "Price", "Fee", "Tax", "Listing",
         "Warehouse", "Deliver", "Craft", "Recipe", "Maker", "ItemId", "ItemID", "ItemConfig",
         "Stack", "Slot", "Department", "Barter", "Exchange", "Store", "Shop",
         "交易行", "上架", "仓库", "制造", "子弹", "价格"]


def main() -> int:
    recs = [json.loads(x) for x in STR.read_text(encoding="utf-8").splitlines() if x.strip()]
    print(f"共 {len(recs)} 个 Lua 文件")
    # 每个文件按命中数排序
    scored = []
    for r in recs:
        blob = "\n".join(r["strings"])
        cnt = sum(1 for kw in FOCUS if kw in blob)
        if cnt:
            scored.append((cnt, r))
    scored.sort(key=lambda x: -x[0])
    for cnt, r in scored[:8]:
        print(f"\n===== 文件 size={r['file']}  size={r['size']} 命中类别={cnt} =====")
        strings = r["strings"]
        # 优先打印含关键字的字符串
        shown = 0
        for s in strings:
            if any(kw in s for kw in FOCUS):
                print("  *", s[:180])
                shown += 1
                if shown >= 40:
                    break
        # 再打印前 15 条短标识符，判断模块用途
        print("  -- 样本标识符:", [s for s in strings if re.fullmatch(r"[A-Za-z_][\w.:]{6,}", s)][:12])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
