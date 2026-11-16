# -*- coding: utf-8 -*-
"""TTV 24h 排产：库存采购固定成本 + 三趟排产对比。"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
d = json.loads((ROOT / "data" / "ttv_cycle_plan.json").read_text(encoding="utf-8"))
h = d["hourly"]
keys = ["TTV", "COOLANT", "COFFEE", "CUTLASS"]

print("hour  " + "  ".join(f"{k:>8}" for k in keys))
for i in range(24):
    print(f"{i:02d}    " + "  ".join(f"{h[k][i]!s:>8}" for k in keys))

FEE = 0.13
DISC = 0.98
BATCH = 120
REV_K = BATCH * (1 - FEE) * DISC  # 收入 = REV_K * TTV价格


def fuel(c: int) -> float:
    return (h["COFFEE"][c] + h["CUTLASS"][c]) / 4


def cost(c: int) -> float:
    return h["COOLANT"][c] + fuel(c)


# 方案1：每批按“开工时刻”现买材料
print("\n=== 方案1 现买现做（每批按开工时刻材料价）===")
rows = []
for base in range(24):
    starts = [(base + 8 * i) % 24 for i in range(3)]
    sells = [(s + 8) % 24 for s in starts]
    prof = sum(REV_K * h["TTV"][sell] - cost(start) for start, sell in zip(starts, sells))
    rows.append((prof, starts, sells))
rows.sort(reverse=True)
for prof, starts, sells in rows[:6]:
    print(f"  开工{starts} → 出售{sells}  日利润 {prof:,.0f}")

# 方案2：统一在 03:30-04:30 低谷采购（成本按 4 时价），三批材料一次买齐
print("\n=== 方案2 凌晨 04 时一次采购（成本锁定 4 时价）===")
c0 = cost(4)
rows2 = []
for base in range(24):
    starts = [(base + 8 * i) % 24 for i in range(3)]
    sells = [(s + 8) % 24 for s in starts]
    rev = sum(REV_K * h["TTV"][sell] for sell in sells)
    prof = rev - 3 * c0
    rows2.append((prof, starts, sells, rev))
rows2.sort(reverse=True)
for prof, starts, sells, rev in rows2[:6]:
    print(f"  开工{starts} → 出售{sells}  收入 {rev:,.0f} 日利润 {prof:,.0f}")

# 方案3：只做 2 趟（留出空档，两批都卡 03-06 峰），比较
print("\n=== 方案3 两趟（不连续，争取两批都靠峰值）===")
rows3 = []
for s1 in range(24):
    for s2 in range(24):
        if s2 - s1 < 8 and s2 - s1 > 0:
            continue
        if s1 <= s2 < s1 + 8:
            continue
        # 两批不能在同一槽位重叠；允许空档
        if not (s1 + 8 <= s2 or s2 + 8 <= s1):
            continue
        rev = REV_K * h["TTV"][(s1 + 8) % 24] + REV_K * h["TTV"][(s2 + 8) % 24]
        prof = rev - 2 * c0
        rows3.append((prof, s1, s2))
rows3.sort(reverse=True)
for prof, s1, s2 in rows3[:6]:
    print(f"  开工[{s1},{s2}] → 出售[{(s1+8)%24},{(s2+8)%24}]  日利润 {prof:,.0f}")

print("\n基准参数：成本(4时)=%.0f  TTV(4时)=%s  REV_K=%.3f" % (c0, h["TTV"][4], REV_K))
print("单批利润(卖04时)=%.0f  三批连续(卖12/20/04)=%.0f" % (
    REV_K * h["TTV"][4] - c0,
    REV_K * sum(h["TTV"][x] for x in (12, 20, 4)) - 3 * c0))
# 费率敏感性
for fee in (0.10, 0.13, 0.15):
    k = BATCH * (1 - fee) * DISC
    print(f"费率{fee:.0%}: 三批(12/20/04)利润 {k*sum(h['TTV'][x] for x in (12,20,4)) - 3*c0:,.0f}")
