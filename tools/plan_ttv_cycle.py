# -*- coding: utf-8 -*-
"""TTV 24h 周期排产分析：材料低谷采购 + 三趟 8h 制造 + 峰值出售。

数据：zxfps 72h 逐小时（hourly_profile）+ 当前价。
口径：
  - 1 批 TTV = 120 发，耗时 8h
  - 材料 = 航天冷却剂×1（交易行）+ 高级燃料×1（军需处兑换：盒装挂耳咖啡×1+海盗弯刀×1 → ×4）
    高级燃料单件成本 = (咖啡[c] + 弯刀[c]) / 4
  - 收入 = 120 × TTV_price[sell_hour] × (1 - fee) × sell_discount
输出：data/ttv_cycle_plan.json + 控制台表格
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import windows as win_mod  # noqa: E402
from dfauto.market import zxfps_client as zx  # noqa: E402

OUT = ROOT / "data" / "ttv_cycle_plan.json"
FEE = 0.13          # 交易行费率口径（保守：手续费+保证金）
SELL_DISCOUNT = 0.98  # 挂单价相对在售最低价的折扣（快速成交）
BATCH_ROUNDS = 120
CRAFT_HOURS = 8

ITEMS = {
    "TTV": ".300 BLK TTV",
    "COOLANT": "航天冷却剂",
    "COFFEE": "盒装挂耳咖啡",
    "CUTLASS": "海盗弯刀",
}


def main() -> int:
    c = zx.get_client()
    prof: dict[str, list[float | None]] = {}
    ids: dict[str, int] = {}
    now_price: dict[str, float | None] = {}
    for key, name in ITEMS.items():
        item = c.find_item(name)
        iid = int(item["id"])
        ids[key] = iid
        p, samples = win_mod.hourly_profile(c, iid)
        prof[key] = p
        try:
            now_price[key] = float(c.fetch_price(iid).get("price") or 0) or None
        except Exception:  # noqa: BLE001
            now_price[key] = None
        print(f"{name}: id={iid} samples={samples}")

    hours = range(24)

    def v(key: str, h: int, default: float = 0.0) -> float:
        p = prof[key][h % 24]
        return float(p) if p else default

    # 每小时视角：若此刻开工，8h 后出售的利润（按 120 发）
    per_craft = []
    for craft_h in hours:
        sell_h = (craft_h + CRAFT_HOURS) % 24
        ttv = v("TTV", sell_h)
        cost = v("COOLANT", craft_h) + (v("COFFEE", craft_h) + v("CUTLASS", craft_h)) / 4
        revenue = BATCH_ROUNDS * ttv * (1 - FEE) * SELL_DISCOUNT
        profit = revenue - cost
        per_craft.append({
            "craft_hour": craft_h, "sell_hour": sell_h,
            "ttv_price_sell": round(ttv), "coolant_cost": round(v("COOLANT", craft_h)),
            "fuel_cost": round((v("COFFEE", craft_h) + v("CUTLASS", craft_h)) / 4),
            "material_cost": round(cost), "revenue": round(revenue),
            "profit": round(profit),
        })

    # 三趟 8h 连续排产：开工时刻必须相差 8h（单槽位连续占满 24h）
    triple = []
    for base in range(8):  # 0..7 唯一（8 小时后平移等价）
        rows = [per_craft[(base + 8 * i) % 24] for i in range(3)]
        triple.append({
            "base_start": base,
            "starts": [r["craft_hour"] for r in rows],
            "sells": [r["sell_hour"] for r in rows],
            "total_profit": sum(r["profit"] for r in rows),
            "rows": rows,
        })
    triple.sort(key=lambda x: -x["total_profit"])

    # 材料低谷 / 成品高峰
    def rank(key: str, reverse: bool = False):
        vals = [(h, v(key, h)) for h in hours if prof[key][h] is not None]
        vals.sort(key=lambda x: -x[1] if reverse else x[1])
        return [{"hour": h, "price": round(p)} for h, p in vals[:5]]

    summary = {
        "generated_at": time.time(),
        "now_price": now_price,
        "unit_rule": {"batch_rounds": BATCH_ROUNDS, "craft_hours": CRAFT_HOURS,
                      "fee": FEE, "sell_discount": SELL_DISCOUNT},
        "hourly": {k: [None if x is None else round(x) for x in prof[k]] for k in ITEMS},
        "per_craft_hour": per_craft,
        "best_triple": triple[0],
        "top_triples": triple[:4],
        "sell_peak_hours": rank("TTV", reverse=True),
        "coolant_low_hours": rank("COOLANT"),
        "coffee_low_hours": rank("COFFEE"),
        "cutlass_low_hours": rank("CUTLASS"),
    }
    OUT.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")

    print("\n当前价:", {k: (round(x) if x else None) for k, x in now_price.items()})
    print("\n== 每小时开工（8h 后卖）利润 Top8 ==")
    for r in sorted(per_craft, key=lambda x: -x["profit"])[:8]:
        print(f"  开工{r['craft_hour']:02d}时→卖{r['sell_hour']:02d}时 "
              f"TTV卖价{r['ttv_price_sell']:,} 冷却剂{r['coolant_cost']:,} "
              f"燃料{r['fuel_cost']:,} 成本{r['material_cost']:,} "
              f"收入{r['revenue']:,} 利润{r['profit']:,}")
    print("\n== 三趟连续排产（单槽位 24h 占满）Top4 ==")
    for t in triple[:4]:
        print(f"  开工{t['starts']} → 出售{t['sells']}  日利润 {t['total_profit']:,}")
    print("\n== TTV 成品高价时段 ==", [(x["hour"], x["price"]) for x in summary["sell_peak_hours"]])
    print("== 冷却剂低价时段 ==", [(x["hour"], x["price"]) for x in summary["coolant_low_hours"]])
    print("== 咖啡低价时段 ==", [(x["hour"], x["price"]) for x in summary["coffee_low_hours"]])
    print("== 弯刀低价时段 ==", [(x["hour"], x["price"]) for x in summary["cutlass_low_hours"]])
    print("已写入", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
