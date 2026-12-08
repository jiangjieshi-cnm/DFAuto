# -*- coding: utf-8 -*-
"""兑换接执行链（2026-11-25，用户 Q6=B）.

用户口径：
* 兑换是「买」的**附属步骤**——挂在买后面，只要有买就跑一遍兑换，
  下一轮没买就不跑；不单独排期、不单独占预算。
* **默认 0 组**（高级燃料 / 钛合金存量不多，不自动囤），要用时在第三层手填保底组数。

历史对照：兑换执行器本身一直是好的（11-21 日志 `exchange/高级燃料 → done`），
断的是自定义链路：build_supervisor_plan 只吐 buy_list+slots，plan["exchange"]
只用来打一行日志；resident 开工时又把 exchange 写死成 []。
本文件锁住「填了组数 → 真的变成 EXCHANGE 任务」以及「默认 0 时完全不产生任务」。
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import custom_exec as CE  # noqa: E402
from dfauto import custom_layer as CL  # noqa: E402
from dfauto import loop_plan as LP  # noqa: E402

_CFG = {"planner": {}, "custom_craft": {}, "safety": {}}


def _cand(materials: list[dict], output: str = "测试防弹背心") -> CL.Candidate:
    return CL.Candidate(facility="armory", output=output, output_qty=1,
                        craft_seconds=3600, materials=materials, source="test")


class TestBaseGroups(unittest.TestCase):
    """决策层：保底组数默认 0，行为必须与旧版完全一致."""

    def _plan(self, hold: int = 0, base: int = 0, max_groups: int = 5) -> dict:
        c = _cand([{"name": "钛合金", "qty": 2}])
        ui = CL.LayerInput(
            # 注意：GUI 写进 targets 的 facility 是**中文**（fac_cn），
            # build_custom_plan 的索引键也是 (设施中文, 产物名)。
            targets=[{"facility": "防具台", "output": "测试防弹背心",
                      "qty": 1, "holdings": {}}],
            exchange={"钛合金": {"hold": hold, "max_groups": max_groups,
                               "base_groups": base, "materials": {}}},
        )
        return CL.build_custom_plan(ui, {"防具台": [c]})

    def test_default_zero_keeps_old_behaviour(self) -> None:
        """保底 0（默认）：持有够 → 0 组，与旧版一致."""
        self.assertEqual(self._plan(hold=10, base=0)["exchange"], [])

    def test_base_groups_forces_exchange(self) -> None:
        """保底 1：持有够也换 1 组（trigger=base，不是缺口）."""
        p = self._plan(hold=10, base=1)
        self.assertEqual(len(p["exchange"]), 1)
        self.assertEqual(p["exchange"][0]["item"], "钛合金")
        self.assertEqual(p["exchange"][0]["groups"], 1)
        self.assertEqual(p["exchange"][0]["trigger"], "base")

    def test_low_stock_still_triggers(self) -> None:
        """持有 0 < 4：触发兑换（trigger=low，按存量线而不是 3n 缺口）."""
        p = self._plan(hold=0, base=0)
        self.assertEqual(len(p["exchange"]), 1)
        self.assertEqual(p["exchange"][0]["trigger"], "low")

    def test_no_cap_on_base_groups(self) -> None:
        """2026-11-25 傍晚口径「兑换上限不管」：max_groups 不再截断保底组数."""
        p = self._plan(hold=10, base=9, max_groups=2)
        self.assertEqual(p["exchange"][0]["groups"], 9)


class TestExchangeTasks(unittest.TestCase):
    """转换层：exchange → EXCHANGE 任务（优先级紧跟买入）."""

    def test_exchange_becomes_one_task_per_group(self) -> None:
        plan = {"buy": [], "exchange": [{"item": "钛合金", "groups": 2}], "craft": []}
        sp = CE.build_supervisor_plan(plan, _CFG)
        ex = [b for b in sp["buy_list"] if b.get("obtain") == "exchange"]
        self.assertEqual(len(ex), 2)          # 一次确认框只换 1 组
        self.assertTrue(all(b["name"] == "钛合金" for b in ex))
        self.assertTrue(all(b["max_unit_price"] == 0 for b in ex))  # 以物换物不花钱

    def test_no_exchange_no_task(self) -> None:
        plan = {"buy": [], "exchange": [], "craft": []}
        self.assertEqual(CE.build_supervisor_plan(plan, _CFG)["buy_list"], [])

    def test_converter_turns_it_into_exchange_kind(self) -> None:
        """端到端：converter 必须产出 kind=exchange 的任务（否则执行器永远收不到）."""
        from dfauto.supervisor.converter import plan_to_tasks
        plan = {"buy": [], "exchange": [{"item": "钛合金", "groups": 2}], "craft": []}
        sp = CE.build_supervisor_plan(plan, _CFG)
        tasks = plan_to_tasks(sp, "test-run", dry_run=False)
        kinds = [str(getattr(t.kind, "value", t.kind)) for t in tasks]
        self.assertEqual(kinds.count("exchange"), 2)


class TestAttachExchange(unittest.TestCase):
    """排程层：兑换只挂给真正用到它的批次，且每项只挂一次."""

    def _load(self, rows: list[dict]) -> list[dict]:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "custom_layer_plan.json"
            p.write_text(json.dumps({"exchange": rows}, ensure_ascii=False),
                         encoding="utf-8")
            return LP._load_exchange_plan(p)

    def test_load_keeps_trigger_and_skips_zero_groups(self) -> None:
        ex = self._load([
            {"item": "钛合金", "groups": 1, "trigger": "base"},
            {"item": "高级燃料", "groups": 0, "trigger": "gap"},
            {"item": "高级燃料", "groups": 2, "trigger": "gap"},
        ])
        self.assertEqual([e["item"] for e in ex], ["钛合金", "高级燃料"])
        self.assertEqual(ex[1]["groups"], 2)

    def test_only_batches_that_use_the_item(self) -> None:
        ex = self._load([
            {"item": "钛合金", "groups": 1, "trigger": "base"},
            {"item": "高级燃料", "groups": 1, "trigger": "base"},
        ])
        got = LP._attach_exchange(ex, [{"name": "钛合金", "qty": 2}],
                                  gap=[{"name": "钛合金", "qty": 1}])
        self.assertEqual([g["item"] for g in got], ["钛合金"])

    def test_not_attached_twice(self) -> None:
        ex = self._load([{"item": "钛合金", "groups": 1, "trigger": "base"}])
        first = LP._attach_exchange(ex, [{"name": "钛合金"}], gap=[{"name": "钛合金"}])
        second = LP._attach_exchange(ex, [{"name": "钛合金"}], gap=[{"name": "钛合金"}])
        self.assertEqual(len(first), 1)
        self.assertEqual(second, [])          # 同一轮排程里不重复挂

    def test_attaches_even_when_nothing_to_buy(self) -> None:
        """买 0 也要兑换（2026-11-25 用户口径）：料齐、不用买任何东西，兑换照跑.

        流程固定为「买料 → 兑换 → 开工」，买是 0 个也要走到兑换那一步。
        """
        gap_ex = self._load([{"item": "钛合金", "groups": 1, "trigger": "gap"}])
        got = LP._attach_exchange(gap_ex, [{"name": "钛合金"}], gap=[])
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["item"], "钛合金")

    def test_cumulative_ledger_stops_when_enough(self) -> None:
        """计划内累计：换够组数后不再挂（这是"不重复换"的唯一闸门）."""
        tmp = Path(tempfile.mkdtemp())
        plan = tmp / "plan.json"
        plan.write_text(json.dumps({"generated_at": 1.0, "exchange": [
            {"item": "钛合金", "groups": 1, "trigger": "gap"}]},
            ensure_ascii=False), encoding="utf-8")
        state_path = tmp / "exchange_done.json"
        orig = LP._exchange_state_path
        LP._exchange_state_path = lambda: state_path
        try:
            first = LP._load_exchange_plan(plan)
            self.assertEqual(len(first), 1)
            LP.save_exchange_state({"plan_id": "1", "done": {"钛合金": 1},
                                    "blocked": {}})
            self.assertEqual(LP._load_exchange_plan(plan), [])   # 换够即停
            # 2026-11-25 傍晚口径：料不足不再"一次就死"，记下原因继续重试
            # （要靠买入把料补齐、下一轮自然换成功）。
            LP.save_exchange_state({"plan_id": "1", "done": {},
                                    "blocked": {"钛合金": "兑换料不足"}})
            retry = LP._load_exchange_plan(plan)
            self.assertEqual(len(retry), 1)
            self.assertEqual(retry[0]["last_error"], "兑换料不足")
        finally:
            LP._exchange_state_path = orig


if __name__ == "__main__":
    unittest.main()
