# -*- coding: utf-8 -*-
"""TTV 日收益三种出售策略精确测算（兑换按 4 天 3 组，零余料损耗）。"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
h = json.loads((ROOT / "data" / "ttv_cycle_plan.json").read_text(encoding="utf-8"))["hourly"]

COOLANT = h["COOLANT"][4]
COFFEE = h["COFFEE"][4]
CUTLASS = h["CUTLASS"][4]
TTV4 = h["TTV"][4]
BATCH = 120

# 材料/日 = 3 冷却剂 + 3/4 个兑换组（4 天买 3 组=12 高级燃料，正好 12 批）
cost_day = 3 * COOLANT + 3 * (COFFEE + CUTLASS) / 4
print(f"冷却剂3={3*COOLANT:,}  兑换组3/4={(COFFEE+CUTLASS)*3/4:,.0f}  "
      f"(单组 {COFFEE:,}+{CUTLASS:,}={COFFEE+CUTLASS:,})")
print(f"材料成本/日: {cost_day:,.0f}  单批摊: {cost_day/3:,.0f}")

for fee in (0.10, 0.13, 0.15):
    k = BATCH * (1 - fee)

    def p(prices: list[int], disc: float = 0.98) -> float:
        return sum(k * disc * h["TTV"][x] for x in prices) - cost_day

    print(f"费率{fee:.0%}: A完工即卖(12/20/4) {p([12,20,4]):,.0f} | "
          f"B全攒04时卖×3 {p([4,4,4]):,.0f} | C错峰(3/4/5) {p([3,4,5]):,.0f} | "
          f"B顶价不打折 {p([4,4,4],1.0):,.0f}")

fee = 0.13
k = BATCH * (1 - fee) * 0.98
per = k * TTV4 - cost_day / 3
print(f"\n单批@04:00(fee13%): 毛收入 {k*TTV4:,.0f} - 材料 {cost_day/3:,.0f} = {per:,.0f}")
print(f"日毛利(3批攒峰值): {per*3:,.0f}")
print(f"月(30天): {per*3*30:,.0f}  |  年化约 {per*3*365/1e8:.1f} 亿哈夫币")
