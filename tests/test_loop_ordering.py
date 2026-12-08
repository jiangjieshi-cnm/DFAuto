# -*- coding: utf-8 -*-
"""主轴排序与取号的离线测试（2026-11-24 用户口径：买→兑换→造→卖，先来后到）.

覆盖三件事：
1. 号码固定：重排清单不会让老货掉队（跨重启同样稳定）；
2. 同一时刻到点：造排在卖前面；
3. 卖单到点后等超过 30 分钟 → 提到造前面，防止库存被连续开工压一整天。
"""
from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import loop_plan as LP  # noqa: E402
from dfauto import resident as RS  # noqa: E402
from dfauto.duty import LoopStore  # noqa: E402


def no_window(name: str, hours: float) -> dict:
    return {"available": False}


def _entry(name: str, **kw) -> SimpleNamespace:
    base = {"name": name, "category": "弹药", "container": "主仓库", "node": 0,
            "row": 0, "col": 0, "qty": 0, "unit_price": 0, "note": ""}
    base.update(kw)
    return SimpleNamespace(to_dict=lambda: dict(base), **base)


class TestTickets(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_ticket_survives_new_items_and_restart(self) -> None:
        ts = LP.TicketStore(self.root)
        first = ts.assign(["sell:TTV", "craft:背心"])
        self.assertLess(first["sell:TTV"], first["craft:背心"])
        # 新来一件：排到最后，老号码不变
        ts2 = LP.TicketStore(self.root)          # 模拟重启：从磁盘读
        second = ts2.assign(["craft:医疗箱", "sell:TTV", "craft:背心"])
        self.assertEqual(second["sell:TTV"], first["sell:TTV"])
        self.assertEqual(second["craft:背心"], first["craft:背心"])
        self.assertGreater(second["craft:医疗箱"], second["craft:背心"])

    def test_pin_jumps_the_queue(self) -> None:
        ts = LP.TicketStore(self.root)
        got = ts.assign(["sell:TTV", "craft:背心"], pins={"craft:背心": 1})
        self.assertEqual(got["craft:背心"], 1)
        self.assertGreater(got["sell:TTV"], 1)


class TestMainAxisOrder(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = LoopStore(Path(self._tmp.name))
        self.cfg = {"loop": {"auto_sell": False, "keep_batches": {},
                             "check_interval_seconds": 3600}}

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_buy_exchange_craft_sell_same_time(self) -> None:
        """同时到点时，主轴顺序必须是 买/兑换 → 造 → 卖 → 核对."""
        now = time.time()
        order = [LP.ACTION_CLASS[k] for k in
                 ("buy", "claim", "exchange", "craft", "sell", "check")]
        self.assertEqual(order, sorted(order))
        self.assertLess(LP.ACTION_CLASS["craft"], LP.ACTION_CLASS["sell"])

    def test_entries_sorted_by_bucket_then_class(self) -> None:
        now = time.time()
        self.cfg["loop"]["auto_sell"] = True
        self.cfg["loop"]["keep_batches"] = {"防具台": 1}
        target = {"facility": "防具台", "output": "精英防弹背心（全新）", "qty": 1}
        cand = SimpleNamespace(facility="armory", facility_cn="防具台",
                               output="精英防弹背心（全新）", output_qty=1,
                               craft_seconds=28800, materials=[],
                               leader_hits=0, source="oss")
        entry = _entry(".300 BLK TTV")
        with patch("dfauto.custom_sell.load_list", return_value=[entry]), \
             patch("dfauto.custom_layer.load_input",
                   return_value=SimpleNamespace(targets=[target])), \
             patch("dfauto.custom_layer.load_candidates",
                   return_value={"防具台": [cand]}):
            built = LP.build_entries(self.cfg, self.store, now=now,
                                     window_fn=no_window)
        acts = [e["action"] for e in built["entries"]]
        # 造与卖都排在"现在"这一桶：造在前
        self.assertLess(acts.index("craft"), acts.index("sell"))
        for e in built["entries"]:
            self.assertIn("ticket", e)


class TestExecuteOrder(unittest.TestCase):
    """execute_due 的组顺序：领 → 造(料齐) → 卖 → 造(要买料)。"""

    def setUp(self) -> None:
        self.calls: list[str] = []
        self.ctx = SimpleNamespace(rehearse=False, cfg={}, store=None,
                                   ensure_flows=lambda: None)

    def _due(self, sell_age: float = 0.0) -> list[dict]:
        now = time.time()
        return [
            {"at": now - sell_age, "action": "sell", "ticket": 1,
             "params": {"name": "TTV"}},
            {"at": now, "action": "craft", "ticket": 2,
             "params": {"output": "背心", "buy": []}},
        ]

    def _run(self, due: list[dict]) -> list[str]:
        self.calls = []
        with patch.object(RS, "ensure_foreground", return_value=True), \
             patch.object(RS, "_run_claims",
                          lambda c, items: self.calls.append("claim")), \
             patch.object(RS, "_run_sells",
                          lambda c, items: self.calls.append("sell")), \
             patch.object(RS, "_run_crafts",
                          lambda c, items: self.calls.append("craft")):
            RS.execute_due(self.ctx, due)
        return list(self.calls)

    def test_craft_runs_before_sell(self) -> None:
        self.assertEqual(self._run(self._due()), ["craft", "sell"])

    def test_aged_sell_jumps_ahead(self) -> None:
        due = self._due(sell_age=LP.SELL_AGE_PROMOTE + 60)
        self.assertEqual(self._run(due), ["sell", "craft"])

    def test_craft_needing_buy_goes_after_sell(self) -> None:
        """要买料的造排在卖后面：不能把界面时间耗在注定失败的开工上."""
        now = time.time()
        due = [
            {"at": now, "action": "sell", "ticket": 1, "params": {"name": "TTV"}},
            {"at": now, "action": "craft", "ticket": 2,
             "params": {"output": "背心", "buy": [{"name": "粉碎钳", "qty": 1}]}},
        ]
        self.assertEqual(self._run(due), ["sell", "craft"])


class TestSellPrefetch(unittest.TestCase):
    def test_warehouse_sort_before_listing(self) -> None:
        """上架前必须先触发仓库自动整理（2026-11-24 用户指定）."""
        visited = {"sort": 0}

        class _Flows:
            def visit_warehouse_sort(self):
                visited["sort"] += 1
                return True

        class _Commits:
            def begin(self, *a, **k):
                return SimpleNamespace(op_id="x"), ""

            def finish(self, *a, **k):
                return None

        class _Store:
            def load_ledger(self):
                return SimpleNamespace(crafts=[])

        ctx = SimpleNamespace(rehearse=False, store=_Store(), commits=_Commits(),
                              cfg={"custom_sell": {"warehouse_sort": True}},
                              ensure_flows=lambda: _Flows())
        with patch("dfauto.custom_sell.execute_list",
                   return_value=[{"result": "listed"}]):
            ok, why = RS._sell_one(ctx, {"name": "背心", "qty": 0})
        self.assertTrue(ok)
        self.assertEqual(visited["sort"], 1)
        self.assertIn("listed", why)

    def test_warehouse_sort_can_be_disabled(self) -> None:
        visited = {"sort": 0}

        class _Flows:
            def visit_warehouse_sort(self):
                visited["sort"] += 1
                return True

        class _Commits:
            def begin(self, *a, **k):
                return SimpleNamespace(op_id="x"), ""

            def finish(self, *a, **k):
                return None

        ctx = SimpleNamespace(rehearse=False,
                              store=SimpleNamespace(load_ledger=lambda: SimpleNamespace(crafts=[])),
                              commits=_Commits(),
                              cfg={"custom_sell": {"warehouse_sort": False}},
                              ensure_flows=lambda: _Flows())
        with patch("dfauto.custom_sell.execute_list",
                   return_value=[{"result": "listed"}]):
            RS._sell_one(ctx, {"name": "背心"})
        self.assertEqual(visited["sort"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
