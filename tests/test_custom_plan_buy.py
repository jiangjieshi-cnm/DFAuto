# -*- coding: utf-8 -*-
"""自定义制造层回归：用户手填的「希望买入」不能被静默丢弃（2026-11-22）.

背景：用户填了 8 项希望买入，但计划只出了 4 项——第三层兑换材料因「持有充足
无需兑换」从未进入 buy_need，其 override 被忽略。修复后缺口项 + 手动项都进买入，
手动无缺口的项附风险提示供核对。
"""
from __future__ import annotations

import unittest

from dfauto.custom_layer import LayerInput, build_custom_plan, load_candidates


CANDIDATES = load_candidates()


def _ui(buy_overrides, targets=None, exchange=None):
    return LayerInput(targets=targets or [], exchange=exchange or {},
                      buy_overrides=buy_overrides)


class CustomPlanBuyTest(unittest.TestCase):
    def test_manual_override_without_gap_is_bought(self):
        """系统无缺口、但用户手填的兑换材料必须进买入（bug 核心）."""
        plan = build_custom_plan(_ui({"可编程处理器": 1, "盒装挂耳咖啡": 2}), CANDIDATES)
        names = {b["name"]: b["qty"] for b in plan["buy"]}
        self.assertEqual(names.get("可编程处理器"), 1)
        self.assertEqual(names.get("盒装挂耳咖啡"), 2)

    def test_manual_no_gap_gets_risk_note(self):
        """手动指定但系统无缺口的项要有风险提示，便于核对."""
        plan = build_custom_plan(_ui({"海盗弯刀": 1}), CANDIDATES)
        self.assertTrue(any("海盗弯刀" in r and "手动指定" in r for r in plan["risks"]))

    def test_gap_item_override_overrides_qty(self):
        """有缺口时 override 覆盖系统数量（原行为保持）."""
        # 精英防弹背心需要 钛合金×2/原木木板×1/高出力粉碎钳×1；持有全 0 时
        # 原木木板缺口=1，用户 override=9 → 买入应为 9
        targets = [{"facility": "防具台", "output": "精英防弹背心（全新）",
                    "qty": 1, "holdings": {}}]
        plan = build_custom_plan(_ui({"原木木板": 9}, targets=targets), CANDIDATES)
        names = {b["name"]: b["qty"] for b in plan["buy"]}
        self.assertEqual(names.get("原木木板"), 9)

    def test_zero_override_ignored(self):
        """填 0 不产生买入项."""
        plan = build_custom_plan(_ui({"可编程处理器": 0}), CANDIDATES)
        self.assertNotIn("可编程处理器", [b["name"] for b in plan["buy"]])

    def test_real_saved_input_all_eight(self):
        """真实保存的 8 项希望买入（4 缺口 + 4 兑换）全部进计划."""
        import json
        from pathlib import Path
        p = Path(__file__).resolve().parents[1] / "data" / "custom_layer_input.json"
        if not p.exists():
            self.skipTest("无保存的输入文件")
        d = json.loads(p.read_text(encoding="utf-8"))
        ui = LayerInput(targets=d.get("targets", []),
                        exchange=d.get("exchange", {}),
                        buy_overrides=d.get("buy_overrides", {}))
        plan = build_custom_plan(ui, CANDIDATES)
        bought = {b["name"] for b in plan["buy"]}
        for name, qty in d["buy_overrides"].items():
            if qty > 0:
                self.assertIn(name, bought, f"手填的 {name} 未进买入计划")


if __name__ == "__main__":
    unittest.main()
