# -*- coding: utf-8 -*-
"""自定义决策层→执行层转换回归（2026-11-22）."""
from __future__ import annotations

import unittest

from dfauto import config as C
from dfauto import custom_exec as CE


class CustomExecTest(unittest.TestCase):
    def setUp(self):
        self.cfg = C.load()

    def _plan(self):
        return {
            "buy": [{"name": "原木木板", "qty": 4},
                    {"name": "听诊器", "qty": 3}],
            "craft": [{"facility": "armory", "facility_cn": "防具台",
                       "output": "精英防弹背心（全新）", "output_qty": 1,
                       "craft_seconds": 28800}],
            "exchange": [], "risks": [],
        }

    def test_build_plan_shape(self):
        sp = CE.build_supervisor_plan(self._plan(), self.cfg)
        self.assertEqual(len(sp["buy_list"]), 2)
        self.assertEqual(len(sp["slots"]["防具台"]), 1)
        opt = sp["slots"]["防具台"][0]
        self.assertEqual(opt["output"], "精英防弹背心（全新）")
        # 材料明细从配方库补齐（executor 审计/预算要用）
        names = {m["name"] for m in opt["materials"]}
        self.assertIn("钛合金", names)

    def test_price_caps_positive(self):
        sp = CE.build_supervisor_plan(self._plan(), self.cfg)
        caps = {b["name"]: b["max_unit_price"] for b in sp["buy_list"]}
        self.assertGreater(caps["原木木板"], 0)
        self.assertGreater(caps["听诊器"], 0)

    def test_price_cap_override_beats_dynamic(self):
        """配置的固定上限优先于动态算法（原木木板 5,000 全天可买）."""
        sp = CE.build_supervisor_plan(self._plan(), self.cfg)
        caps = {b["name"]: b["max_unit_price"] for b in sp["buy_list"]}
        self.assertEqual(caps["原木木板"], 5000)
        # 没配覆盖的材料仍走动态/静态，不跟着被改
        self.assertNotEqual(caps["听诊器"], 5000)

    def test_to_tasks_kinds_and_priority(self):
        tasks = CE.to_tasks(self._plan(), self.cfg, "run_test")
        buys = [t for t in tasks if t.kind.value == "buy"]
        crafts = [t for t in tasks if t.kind.value == "craft"]
        self.assertEqual(len(buys), 2)
        self.assertEqual(len(crafts), 1)
        # 买入优先级必须高于制造（否则材料没到就开工，实机踩过）
        self.assertGreater(min(t.priority for t in buys),
                           max(t.priority for t in crafts))

    def test_empty_exchange_ok(self):
        p = self._plan()
        p["exchange"] = []
        tasks = CE.to_tasks(p, self.cfg, "run_test2")
        self.assertEqual(len(tasks), 3)  # 不为兑换生成额外任务

    def test_exchange_runs_after_buy_before_craft(self):
        """兑换必须排在「买入之后、制造之前」（2026-11-25 20:26 实跑踩坑）.

        当时兑换优先级写成 买入+10，队列按 -priority 降序 → 兑换先跑：
        兑换料还没买、按钮显示「一键补齐」→ blocked；随后买入才成功，
        但兑换任务已结束不会回头，整轮「买了、没换、开不了工」。
        """
        p = self._plan()
        p["exchange"] = [{"item": "钛合金", "groups": 1}]
        tasks = CE.to_tasks(p, self.cfg, "run_ord")
        buys = [t for t in tasks if t.kind.value == "buy"]
        exs = [t for t in tasks if t.kind.value == "exchange"]
        crafts = [t for t in tasks if t.kind.value == "craft"]
        self.assertEqual(len(exs), 1)
        # 严格三分：买入 > 兑换 > 制造（队列按 -priority 排序）
        self.assertGreater(min(t.priority for t in buys),
                           max(t.priority for t in exs))
        self.assertGreater(min(t.priority for t in exs),
                           max(t.priority for t in crafts))
        # 按队列真实排序复核一遍执行顺序
        order = sorted(tasks, key=lambda t: (-t.priority, tasks.index(t)))
        kinds = [t.kind.value for t in order]
        self.assertEqual(kinds, ["buy", "buy", "exchange", "craft"])


if __name__ == "__main__":
    unittest.main()
