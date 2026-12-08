# -*- coding: utf-8 -*-
"""第三层「兑换信息」默认值回归（2026-11-23 用户实测）.

用户场景：钛合金持有 5、高级燃料持有 7，界面却把四种兑换材料的「希望买入」
都写成 1，而且下拉里找不到 0。原因有三：
  1. 旧默认值 = 每组用量 × **最多组数**（默认 1）− 材料持有，完全没看「持有够不够」；
  2. 生成计划时把所有非 0 的显示值都当成用户手填，于是那 4 个 1 真的去买；
  3. 下拉 values 被覆盖成「需求×2/3/4」，0 和 1 都不在列表里；手输 0 会被
     立刻按缺口填回去，等于 0 输不进去。
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from dfauto.custom_layer import (
    LayerInput,
    build_custom_plan,
    derive_exchange,
    exchange_groups,
    exchange_material_demand,
    load_candidates,
)


CANDIDATES = load_candidates()
DATA = Path(__file__).resolve().parents[1] / "data"


class ExchangeGroupsTest(unittest.TestCase):
    def test_hold_covers_need_means_zero_groups(self):
        """持有 5 ≥ 需求 2 → 0 组（不该有任何兑换、也不该买兑换材料）."""
        self.assertEqual(exchange_groups(2, 5, 4, 1), 0)

    def test_ceil_by_output_qty(self):
        """缺口 5、每组产 4 → 需要 2 组."""
        self.assertEqual(exchange_groups(5, 0, 4, 0), 2)

    def test_max_groups_caps(self):
        self.assertEqual(exchange_groups(5, 0, 4, 1), 1)

    def test_material_demand_zero_when_no_groups(self):
        self.assertEqual(exchange_material_demand(0, 1, 0), 0)

    def test_material_demand_subtracts_hold(self):
        """2 组 × 每组 1 个，手上已有 1 个 → 只买 1 个."""
        self.assertEqual(exchange_material_demand(2, 1, 1), 1)


class ZeroOverridePlanTest(unittest.TestCase):
    TARGETS = [
        {"facility": "防具台", "output": "精英防弹背心（全新）", "qty": 1,
         "holdings": {"原木木板": 0, "高出力粉碎钳": 0}},
    ]

    def _plan(self, overrides):
        ui = LayerInput(targets=self.TARGETS, exchange={}, buy_overrides=overrides)
        return build_custom_plan(ui, CANDIDATES)

    def test_zero_override_suppresses_gap_purchase(self):
        """明确的 0 要压掉系统缺口（旧实现 0 会被当成"没填"照样买）."""
        plan = self._plan({"原木木板": 0})
        self.assertNotIn("原木木板", [b["name"] for b in plan["buy"]])

    def test_positive_override_still_wins(self):
        plan = self._plan({"原木木板": 4})
        self.assertEqual({b["name"]: b["qty"] for b in plan["buy"]}.get("原木木板"), 4)

    def test_absent_override_falls_back_to_gap(self):
        # 2026-11-25 口径：3 倍备料，需要 1 → 目标 3，持有 0 → 买 3
        plan = self._plan({})
        self.assertEqual({b["name"]: b["qty"] for b in plan["buy"]}.get("原木木板"), 3)

    def test_holdings_cover_three_times_need(self):
        """持有 ≥ 3n → 不买（3n−m ≤ 0 不进清单）."""
        targets = [{"facility": "防具台", "output": "精英防弹背心（全新）", "qty": 1,
                    "holdings": {"原木木板": 3, "高出力粉碎钳": 3}}]
        plan = build_custom_plan(
            LayerInput(targets=targets, exchange={}), CANDIDATES)
        names = {b["name"] for b in plan["buy"]}
        self.assertNotIn("原木木板", names)
        self.assertNotIn("高出力粉碎钳", names)

    def test_no_exchange_when_holdings_cover_targets(self):
        """存量都 ≥4 → 兑换为空、不买兑换材料.

        2026-11-25 傍晚口径：兑换品只看存量（≥4 不管），不再按 3n 算。
        这里**不读真实运行文件**——那份文件天天在变，测试跟着变就没有意义了。
        """
        targets = [
            {"facility": "防具台", "output": "精英防弹背心（全新）", "qty": 1,
             "holdings": {"钛合金": 5, "原木木板": 3, "高出力粉碎钳": 3}},
            {"facility": "工作台", "output": ".300 BLK TTV", "qty": 1,
             "holdings": {"高级燃料": 7, "航天冷却剂": 3}},
        ]
        ex = derive_exchange([
            {"materials": [{"name": "钛合金", "qty": 2}], "holdings": {"钛合金": 5}},
            {"materials": [{"name": "高级燃料", "qty": 1}], "holdings": {"高级燃料": 7}},
        ])
        plan = build_custom_plan(LayerInput(targets=targets, exchange=ex), CANDIDATES)
        self.assertEqual(plan["exchange"], [])
        bought = {b["name"] for b in plan["buy"]}
        for name in ("可编程处理器", "清新橘味能量凝胶", "盒装挂耳咖啡", "海盗弯刀"):
            self.assertNotIn(name, bought, f"{name} 无需兑换却被买入")


class DeriveExchangeTest(unittest.TestCase):
    """第三层删除后（2026-11-25）：兑换项从目标配方自动推导，不再手填.

    用户口径：界面只保留「持有（参考）」和「希望买入」；兑换几组由
    「配方需要 − 持有」自动算，总量由累计账控制，换够即停。
    """

    def test_item_used_by_target_is_derived(self):
        ex = derive_exchange([{"materials": [{"name": "钛合金", "qty": 2}],
                               "holdings": {"钛合金": 3}}])
        self.assertIn("钛合金", ex)
        self.assertEqual(ex["钛合金"]["hold"], 3)
        self.assertEqual(ex["钛合金"]["max_groups"], 0, "不设上限，组数由缺口算")

    def test_plain_material_is_ignored(self):
        ex = derive_exchange([{"materials": [{"name": "原木木板", "qty": 1}],
                               "holdings": {}}])
        self.assertEqual(ex, {})

    def test_same_item_appears_once(self):
        ex = derive_exchange([
            {"materials": [{"name": "钛合金", "qty": 2}], "holdings": {"钛合金": 1}},
            {"materials": [{"name": "钛合金", "qty": 3}], "holdings": {"钛合金": 4}},
        ])
        self.assertEqual(list(ex), ["钛合金"])
        self.assertEqual(ex["钛合金"]["hold"], 1)      # 先出现的那个为准

    def test_hold_covers_three_times_need_means_no_exchange(self):
        """持有 7 ≥ 3n=6 → 不换（3n 口径，不是「够造一次」）."""
        targets = [{"facility": "防具台", "output": "精英防弹背心（全新）", "qty": 1,
                    "holdings": {"钛合金": 7, "原木木板": 3, "高出力粉碎钳": 3}}]
        ex = derive_exchange([{"materials": [{"name": "钛合金", "qty": 2}],
                               "holdings": {"钛合金": 7}}])
        plan = build_custom_plan(LayerInput(targets=targets, exchange=ex), CANDIDATES)
        self.assertEqual(plan["exchange"], [])

    def test_hold_below_four_exchanges_one_group(self):
        """持有 3 < 4 → 换 1 组（2026-11-25 傍晚口径：只看存量，不乘 3）."""
        targets = [{"facility": "防具台", "output": "精英防弹背心（全新）", "qty": 1,
                    "holdings": {"钛合金": 3, "原木木板": 3, "高出力粉碎钳": 3}}]
        ex = derive_exchange([{"materials": [{"name": "钛合金", "qty": 2}],
                               "holdings": {"钛合金": 3}}])
        plan = build_custom_plan(LayerInput(targets=targets, exchange=ex), CANDIDATES)
        self.assertEqual(len(plan["exchange"]), 1)
        self.assertEqual(plan["exchange"][0]["groups"], 1)
        self.assertEqual(plan["exchange"][0]["trigger"], "low")

    def test_hold_at_four_is_left_alone(self):
        """持有 4（刚好达标）→ 不管：不换、也不买兑换料."""
        targets = [{"facility": "防具台", "output": "精英防弹背心（全新）", "qty": 1,
                    "holdings": {"钛合金": 4, "原木木板": 3, "高出力粉碎钳": 3}}]
        ex = derive_exchange([{"materials": [{"name": "钛合金", "qty": 2}],
                               "holdings": {"钛合金": 4}}])
        plan = build_custom_plan(LayerInput(targets=targets, exchange=ex), CANDIDATES)
        self.assertEqual(plan["exchange"], [])
        bought = {b["name"] for b in plan["buy"]}
        self.assertNotIn("可编程处理器", bought)

    def test_low_stock_triggers_one_group_even_without_gap(self):
        """持有 3 ≤ 4 且 3n 已够 → 仍保 1 组（用户口径：m≤4 就换一次）."""
        targets = [{"facility": "工作台", "output": ".300 BLK TTV", "qty": 1,
                    "holdings": {"高级燃料": 3}}]
        cand = next(c for c in CANDIDATES["工作台"] if c.output == ".300 BLK TTV")
        if not any(m["name"] == "高级燃料" and m["qty"] == 1 for m in cand.materials):
            self.skipTest("该配方不含 1 个高级燃料")
        ex = derive_exchange([{"materials": [{"name": "高级燃料", "qty": 1}],
                               "holdings": {"高级燃料": 3}}])
        plan = build_custom_plan(LayerInput(targets=targets, exchange=ex), CANDIDATES)
        ex_items = {e["item"]: e for e in plan["exchange"]}
        self.assertIn("高级燃料", ex_items)
        self.assertEqual(ex_items["高级燃料"]["trigger"], "low")
        # 1 组只要各 1 个兑换料，持有 0 → 各买 1
        bought = {b["name"]: b["qty"] for b in plan["buy"]}
        self.assertEqual(bought.get("盒装挂耳咖啡"), 1)
        self.assertEqual(bought.get("海盗弯刀"), 1)

    def test_gap_yields_one_group_and_buys_materials(self):
        """持有 0、需求 2 → 只换 1 组（不追换）；兑换料各买 1 个."""
        targets = [{"facility": "防具台", "output": "精英防弹背心（全新）", "qty": 1,
                    "holdings": {"钛合金": 0, "原木木板": 3, "高出力粉碎钳": 3}}]
        ex = derive_exchange([{"materials": [{"name": "钛合金", "qty": 2}],
                               "holdings": {"钛合金": 0}}])
        plan = build_custom_plan(LayerInput(targets=targets, exchange=ex), CANDIDATES)
        self.assertEqual(len(plan["exchange"]), 1)
        self.assertEqual(plan["exchange"][0]["groups"], 1)
        bought = {b["name"]: b["qty"] for b in plan["buy"]}
        self.assertEqual(bought.get("可编程处理器"), 1)
        self.assertEqual(bought.get("清新橘味能量凝胶"), 1)
        # 存量 0 + 换 4 个 ≥ 需要 2 个 → 不该报「仍差」
        self.assertFalse([r for r in plan["risks"] if "仍差" in r])

    def test_exchange_material_hold_reduces_purchase(self):
        """兑换料填了持有 → 只买差额（用户口径：清单买「所没有的」）."""
        targets = [{"facility": "防具台", "output": "精英防弹背心（全新）", "qty": 1,
                    "holdings": {"钛合金": 0, "原木木板": 3, "高出力粉碎钳": 3}}]
        ex = derive_exchange(
            [{"materials": [{"name": "钛合金", "qty": 2}],
              "holdings": {"钛合金": 0}}],
            {"钛合金": {"可编程处理器": 1, "清新橘味能量凝胶": 0}})
        plan = build_custom_plan(LayerInput(targets=targets, exchange=ex), CANDIDATES)
        bought = {b["name"]: b["qty"] for b in plan["buy"]}
        # 1 组只要 1 个处理器，已有 1 → 不买；凝胶 0 → 买 1
        self.assertNotIn("可编程处理器", bought)
        self.assertEqual(bought.get("清新橘味能量凝胶"), 1)

    def test_buy_zero_still_plans_exchange(self):
        """「希望买入」全填 0（什么都不买）也不能取消兑换——买 0 也要兑换."""
        targets = [{"facility": "防具台", "output": "精英防弹背心（全新）", "qty": 1,
                    "holdings": {"钛合金": 0, "原木木板": 1, "高出力粉碎钳": 1}}]
        ex = derive_exchange([{"materials": [{"name": "钛合金", "qty": 2}],
                               "holdings": {"钛合金": 0}}])
        overrides = {"可编程处理器": 0, "清新橘味能量凝胶": 0, "原木木板": 0,
                     "高出力粉碎钳": 0}
        plan = build_custom_plan(
            LayerInput(targets=targets, exchange=ex, buy_overrides=overrides),
            CANDIDATES)
        self.assertEqual(plan["buy"], [], "用户明确 0 = 不买")
        self.assertEqual(len(plan["exchange"]), 1, "但兑换仍要执行")


if __name__ == "__main__":
    unittest.main()
