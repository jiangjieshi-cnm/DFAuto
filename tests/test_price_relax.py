"""价格上限「放宽一次」的离线测试（custom_exec.resolve_price_caps / plan）.

口径（2026-11-28 用户）：整批差额全被价格拦时，放宽 5% 试买一次；还是不行就
停运转人工。放宽只放大**本次**上限，不写回 config。

用法: python tests/test_price_relax.py
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import custom_exec as CE  # noqa: E402


class TestPriceRelax(unittest.TestCase):
    def setUp(self) -> None:
        self._orig = CE.windows.dynamic_price_cap_for
        CE.windows.dynamic_price_cap_for = lambda name: (20000, {"days": {"d": {}}})

    def tearDown(self) -> None:
        CE.windows.dynamic_price_cap_for = self._orig

    def test_no_relax_keeps_dynamic_cap(self) -> None:
        self.assertEqual(CE.resolve_price_caps(["x"], {})["x"], 20000)

    def test_relax_scales_dynamic_cap(self) -> None:
        self.assertEqual(CE.resolve_price_caps(["x"], {}, relax_pct=5)["x"], 21000)

    def test_relax_scales_override_cap(self) -> None:
        cfg = {"custom_craft": {"price_cap_overrides": {"x": 10000}}}
        self.assertEqual(CE.resolve_price_caps(["x"], cfg, relax_pct=5)["x"], 10500)

    def test_relax_leaves_uncapped_item_alone(self) -> None:
        """没有上限（0 = 不设）的项不能因为放宽变成有上限."""
        CE.windows.dynamic_price_cap_for = lambda name: (None, {"note": "no data"})
        self.assertEqual(CE.resolve_price_caps(["y"], {}, relax_pct=5)["y"], 0)

    def test_plan_relax_pct_reaches_buy_task(self) -> None:
        plan = {"buy": [{"name": "x", "qty": 2}], "relax_pct": 5,
                "craft": [], "exchange": []}
        sp = CE.build_supervisor_plan(plan, {}, candidates={})
        item = sp["buy_list"][0]
        self.assertEqual(item["name"], "x")
        self.assertEqual(item["max_unit_price"], 21000)

    def test_plan_without_relax_unchanged(self) -> None:
        plan = {"buy": [{"name": "x", "qty": 2}], "craft": [], "exchange": []}
        sp = CE.build_supervisor_plan(plan, {}, candidates={})
        self.assertEqual(sp["buy_list"][0]["max_unit_price"], 20000)


if __name__ == "__main__":
    unittest.main(verbosity=2)
