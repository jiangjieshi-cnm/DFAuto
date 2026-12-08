# -*- coding: utf-8 -*-
"""上架成功后的挂单记账 / duplicate 不算失败 / 日志不再自相矛盾.

2026-11-29 01:00-01:41 实跑：AP SX 300 发其实已经挂上去了（售位 3→5、挂单卡片命中、
提交账本 done），但

1. 成功后没写 ``ledger.listings``（``listing_added`` 全代码无调用点），
   于是 ``loop_plan`` 每轮又把它排一遍；
2. 幂等键 ``sell(name+qty+day+gen)`` 当天已 done → ``begin()`` 返回 duplicate，
   ``_sell_one`` 把它当失败，标 failed → "连败 1/2/3 次"，每 10 分钟重试一次；
3. 日志把兜底时残留的 reason 拼在 listed 后面 →「listed 品名不符：…」，看着像失败。

这里把三条都钉住。
"""
from __future__ import annotations

import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from dfauto import resident as RS
from dfauto import reconcile as RC
from dfauto.custom_sell import SellEntry
from dfauto.duty import Ledger


class _Commits:
    def __init__(self, begin_result=(None, "duplicate")):
        self.begin_result = begin_result
        self.finished: list[tuple] = []

    def begin(self, *a, **k):
        return self.begin_result

    def finish(self, *a, **k):
        self.finished.append((a, k))
        return None


class _Store:
    def __init__(self, ledger: Ledger | None = None):
        self.ledger = ledger or Ledger()
        self.saves = 0

    def load_ledger(self) -> Ledger:
        return self.ledger

    def save_ledger(self, ledger: Ledger) -> None:
        self.ledger = ledger
        self.saves += 1


class _Flows:
    """只实现上架链路会碰到的几个方法."""

    def __init__(self, last_sell: dict | None = None, sort: bool = False):
        self._last_sell = last_sell or {}
        self._sort = sort

    def visit_warehouse_sort(self) -> bool:
        return self._sort


def _ctx(store, commits, flows, **cfg) -> SimpleNamespace:
    return SimpleNamespace(rehearse=False, store=store, commits=commits,
                           cfg={"custom_sell": dict(cfg)},
                           ensure_flows=lambda: flows)


class DuplicateIsNotFailureTest(unittest.TestCase):
    def test_duplicate_returns_ok_and_writes_nothing(self) -> None:
        """同 key 已 done = 今天已经上架过，不能记 failed（否则每 10 分钟"连败"）."""
        store, commits = _Store(), _Commits((None, "duplicate"))
        flows = _Flows()
        ok, why = RS._sell_one(_ctx(store, commits, flows), {"name": "AP SX", "qty": 0})
        self.assertTrue(ok)
        self.assertIn("已挂单", why)
        self.assertEqual(commits.finished, [])          # 没有新开提交
        self.assertEqual(store.ledger.listings, [])     # 也没凭空多一条挂单

    def test_unknown_still_blocks(self) -> None:
        """unknown（上次结果不明）必须继续拦，不能当成已完成."""
        commits = _Commits((None, "unknown"))
        ok, why = RS._sell_one(_ctx(_Store(), commits, _Flows()), {"name": "AP SX"})
        self.assertFalse(ok)
        self.assertIn("unknown", why)


class RecordListingTest(unittest.TestCase):
    def test_listed_writes_listing_ledger(self) -> None:
        store = _Store()
        commits = _Commits((SimpleNamespace(op_id="op1"), "begun"))
        flows = _Flows({"name": "AP SX", "qty": 300, "price": 4052,
                        "res": "listed", "sold_in_records": False})
        with patch("dfauto.custom_sell.execute_list",
                   return_value=[{"result": "listed", "reason": ""}]):
            ok, why = RS._sell_one(_ctx(store, commits, flows,
                                        warehouse_sort=False), {"name": "AP SX"})
        self.assertTrue(ok)
        open_l = store.ledger.open_listings()
        self.assertEqual(len(open_l), 1)
        self.assertEqual(open_l[0]["name"], "AP SX")
        self.assertEqual(open_l[0]["qty"], 300)
        self.assertEqual(open_l[0]["price"], 4052)

    def test_fast_sold_records_no_listing(self) -> None:
        """秒成交：货已经出手，记成"在挂单"会让下一批卖不出去."""
        store = _Store()
        commits = _Commits((SimpleNamespace(op_id="op1"), "begun"))
        flows = _Flows({"name": "AP SX", "qty": 300, "price": 4052,
                        "res": "listed", "sold_in_records": True})
        with patch("dfauto.custom_sell.execute_list",
                   return_value=[{"result": "listed"}]):
            RS._sell_one(_ctx(store, commits, flows, warehouse_sort=False),
                         {"name": "AP SX"})
        self.assertEqual(store.ledger.open_listings(), [])

    def test_same_item_not_recorded_twice(self) -> None:
        store = _Store()
        store.ledger.listing_added(name="AP SX", qty=300, price=4052)
        commits = _Commits((SimpleNamespace(op_id="op1"), "begun"))
        flows = _Flows({"name": "AP SX", "qty": 300, "price": 4052})
        with patch("dfauto.custom_sell.execute_list",
                   return_value=[{"result": "listed"}]):
            RS._sell_one(_ctx(store, commits, flows, warehouse_sort=False),
                         {"name": "AP SX"})
        self.assertEqual(len(store.ledger.listings), 1)


class ReconcileClosesStaleListingTest(unittest.TestCase):
    class _F(  ):
        def __init__(self, visible: bool):
            self.visible = visible

        def _market_ensure(self, *_a, **_k):
            return True

        def _market_sell_slots_top(self):
            return 2, 15

        def _market_sell_listing_card_visible(self, _name):
            return self.visible

        def market_read_balance(self, click=False):
            return {}

    def _run(self, visible: bool, *, misses_before: int, age: float):
        led = Ledger()
        rec = led.listing_added(name="AP SX", qty=300, price=4052,
                                now=time.time() - age)
        rec["misses"] = misses_before
        store = _Store(led)
        res = RC.ReconcileResult()
        RC._reconcile_market(self._F(visible), led, res, lambda *a, **k: None,
                             store=store)
        return led, res

    def test_closes_after_two_misses(self) -> None:
        led, res = self._run(False, misses_before=1, age=3600)
        self.assertEqual(led.open_listings(), [])
        self.assertEqual(led.listings[0]["state"], "sold")
        self.assertTrue(any("关闭记录" in n for n in res.notes))

    def test_keeps_when_only_one_miss(self) -> None:
        """单次看不到可能只是排在下面，不能判死."""
        led, _ = self._run(False, misses_before=0, age=3600)
        self.assertEqual(len(led.open_listings()), 1)

    def test_keeps_when_too_fresh(self) -> None:
        led, _ = self._run(False, misses_before=1, age=60)
        self.assertEqual(len(led.open_listings()), 1)

    def test_visible_resets_misses(self) -> None:
        led, _ = self._run(True, misses_before=1, age=3600)
        self.assertEqual(led.listings[0]["misses"], 0)
        self.assertEqual(len(led.open_listings()), 1)


class ListedClearsStaleReasonTest(unittest.TestCase):
    def test_reason_cleared_when_fallback_succeeds(self) -> None:
        """位置核对失败→按名字兜底成功：reason 要清空，只留过程记录."""
        from dfauto import custom_sell as CS

        class _Flows:
            _last_sell = {"name": "AP SX", "qty": 300, "price": 4052, "res": "listed"}

            def _market_ensure(self, *_a, **_k):
                return True

            def market_sell(self, *_a, **_k):
                return "listed"

        entry = SellEntry(name="AP SX", category="子弹", container="拓展箱1",
                          node=1, row=1, col=0, qty=0, unit_price=0)
        with patch.object(CS, "locate_and_verify",
                          return_value={"ok": False, "reason": "品名不符：位置上是「5.45x39mmBS」",
                                        "view_top_row": 0, "form_title": ""}):
            recs = CS.execute_list(_Flows(), [entry], allow=True, rehearse=False,
                                   cfg={"custom_sell": {"fallback_by_name": True}},
                                   fallback=True)
        self.assertEqual(recs[0]["result"], "listed")
        self.assertEqual(recs[0]["reason"], "")
        self.assertIn("品名不符", recs[0]["position_note"])


class ExchangeMaterialBookkeepingTest(unittest.TestCase):
    """兑换成功后账本要自己变（否则每轮都判定"存量不足"再换一次）.

    2026-11-29 实测：01:40 换到 4 个钛合金，账本还写着 1，02:11 又排一次兑换，
    再花 38,731 买一块凝胶。
    """

    def test_success_adds_output_and_deducts_inputs(self) -> None:
        store = _Store(Ledger(materials={"可编程处理器": 2, "清新橘味能量凝胶": 1}))
        ctx = SimpleNamespace(store=store)
        with patch.object(RS.LP, "record_exchange", lambda *a, **k: {}):
            done, bad = RS._record_exchanges(
                [{"kind": "exchange", "subject": "钛合金", "task_state": "done"}], ctx)
        self.assertEqual(done, ["钛合金"])
        self.assertEqual(bad, [])
        self.assertEqual(store.ledger.material("钛合金"), 4)
        self.assertEqual(store.ledger.material("可编程处理器"), 1)
        self.assertEqual(store.ledger.material("清新橘味能量凝胶"), 0)

    def test_without_ctx_keeps_old_behaviour(self) -> None:
        """不传 ctx（旧调用/测试）时只记累计账，不碰账本."""
        with patch.object(RS.LP, "record_exchange", lambda *a, **k: {}):
            done, _ = RS._record_exchanges(
                [{"kind": "exchange", "subject": "高级燃料", "task_state": "done"}])
        self.assertEqual(done, ["高级燃料"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
