# -*- coding: utf-8 -*-
"""用 2026-11-14 16:00 的实机数据校准 data/exchanges.json.

关键实机证据（一次点击一次截图，_shots/live_bus/shots/160143_842_52_titanium_confirm.png）：
  - 军需处/医疗部门/收集品 → 钛合金 → 一键补齐(119,175) → 兑换 → 确认弹窗原文
    「确定用以下物品兑换钛合金x4吗？」，确认后 限购 20→19 → **1 次兑换产出 4 个**。
  - 高级燃料 侧栏描述原文「可由盒装挂耳咖啡同其他材料一次性兑换四个，禁止交易」。
  - 两个兑换品刷新周期实测：16:00 前显示「0时1分后更新上架」，兑换完显示「1时59分后更新上架」
    → 约每 2 小时刷新一次；单次限购 20。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
P = ROOT / "data" / "exchanges.json"


def main() -> int:
    data = json.loads(P.read_text(encoding="utf-8"))
    data["snapshot_time"] = time.strftime("%Y-%m-%dT%H:%M+08:00", time.localtime())
    for it in data["items"]:
        if it["output"] == "高级燃料":
            it["output_qty"] = 4
            it["materials"] = [
                {"name": "盒装挂耳咖啡", "name_en": "Boxed Drip Coffee", "qty": 1,
                 "market_price": 372637, "tradeable": True},
                {"name": "海盗弯刀", "name_en": "Pirate Cutlass", "qty": 1,
                 "market_price": 24682, "tradeable": True},
            ]
            it["derived_unit_cost"] = round((372637 + 24682) / 4)
            it["derived_unit_cost_note"] = \
                "(372637+24682)/4，按 2026-11-14 16:00 交易行在售最低价折算；高级燃料禁止交易"
            it["limit"] = "单次刷新限购 20 组（每组产出 4 个）；约每 2 小时刷新一次（实测）"
            it["in_game_evidence"] = (
                "医疗部门-收集品 侧栏描述：『可由盒装挂耳咖啡同其他材料一次性兑换四个，禁止交易』；"
                "_shots/live_bus/shots/155951_283_46_dept_advfuel.png")
            it["confidence"] = "high"
        if it["output"] == "钛合金":
            it["output_qty"] = 4
            it["materials"] = [
                {"name": "可编程处理器", "name_en": "Programmable Processor", "qty": 1,
                 "market_price": 72219, "tradeable": True},
                {"name": "清新橘味能量凝胶", "name_en": "Fresh Orange Energy Gel", "qty": 1,
                 "market_price": 46956, "tradeable": True},
            ]
            it["derived_unit_cost"] = round((72219 + 46956) / 4)
            it["derived_unit_cost_note"] = \
                "(72219+46956)/4，按 2026-11-14 16:00 交易行在售最低价折算；钛合金禁止交易"
            it["limit"] = "单次刷新限购 20 组（每组产出 4 个）；约每 2 小时刷新一次（实测 限购20→19）"
            it["in_game_evidence"] = (
                "实机兑换确认弹窗原文『确定用以下物品兑换钛合金x4吗？』，确认后限购 20→19；"
                "_shots/live_bus/shots/160134_999_51_titanium_exchange.png / 160143_842_52_titanium_confirm.png")
            it["confidence"] = "high"
    data["refresh_rules"] = [
        "部门/军需处兑换品约每 2 小时刷新一次（实测：16:00 前显示 0时1分后更新上架，"
        "16:01 兑换后显示 1时59分后更新上架）",
        "单次刷新限购 20 组；一组 = 可编程处理器×1+清新橘味能量凝胶×1 → 钛合金×4，"
        "或 盒装挂耳咖啡×1+海盗弯刀×1 → 高级燃料×4",
        "军需处常驻兑换（以物换物）不受刷新影响；限时兑换会轮换",
        "军需处兑换得到的物品为绑定状态，不能再上架交易行",
    ]
    P.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print("已更新", P)
    for it in data["items"]:
        if it["output"] in ("钛合金", "高级燃料"):
            print(f'  {it["output"]}: ×{it["output_qty"]} 单套成本 '
                  f'{sum(m["market_price"] for m in it["materials"]):,} → 单件 {it["derived_unit_cost"]:,}')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
