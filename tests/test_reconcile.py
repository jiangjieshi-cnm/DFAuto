# -*- coding: utf-8 -*-
"""对账模块的离线测试：用假 flows 构造各种"脏现场"（不碰游戏）."""
from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import reconcile as RC  # noqa: E402
from dfauto.duty import LoopStore  # noqa: E402
from dfauto.loop_lock import CommitLog  # noqa: E402


class Slot:
    def __init__(self, facility: str, state: str, seconds_left: int | None = None,
                 text: str = "") -> None:
        self.facility = facility
        self.state = state
        self.seconds_left = seconds_left
        self.text = text


class FakeFlows:
    def __init__(self, slots: list[Slot], *, market_ok: bool = False) -> None:
        self.slots = slots
        self.market_ok = market_ok
        self.claimed = 0
        self.claim_calls = 0

    def scan_home_slots(self):
        return list(self.slots)

    def claim_all(self) -> int:
        self.claim_calls += 1
        self.claimed += 1
        return 1

    def _market_ensure(self, kind: str = "sell") -> bool:
        return self.market_ok

    def _market_sell_slots_top(self):
        return 1, 15

    def _market_sell_listing_card_visible(self, name: str = "") -> bool:
        return True

    def market_read_balance(self, *, click: bool = True) -> dict:
        return {"game_coin": 100_000_000, "coupon": 0, "precise": True}


class TestReconcile(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = LoopStore(Path(self._tmp.name))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_adopt_when_crafting_but_book_empty(self) -> None:
        """界面在制、账本没记（提交后验证假失败）→ 认领回账本."""
        flows = FakeFlows([Slot("workbench", "working", 3600)])
        res = RC.reconcile(flows, self.store)
        self.assertEqual(res.verdict, "minor")
        self.assertEqual(len(res.adopt), 1)
        self.assertIn("adopt", res.actions)
        applied = RC.apply_result(self.store, res)
        self.assertEqual(applied["adopted"], 1)
        working = self.store.load_ledger().working()
        self.assertEqual(len(working), 1)
        self.assertEqual(working[0]["facility"], "workbench")
        self.assertAlmostEqual(working[0]["finish_at"], time.time() + 3600, delta=30)

    def test_close_when_idle_but_book_working(self) -> None:
        """账本说在制、槽位已空（已领/被取消）→ 关闭批次，避免重复排产."""
        ledger = self.store.load_ledger()
        ledger.craft_started(facility="armory", output="背心", qty=1, seconds=7200)
        self.store.save_ledger(ledger)
        flows = FakeFlows([Slot("armory", "idle")])
        res = RC.reconcile(flows, self.store)
        self.assertEqual(res.verdict, "minor")
        self.assertEqual(len(res.close), 1)
        RC.apply_result(self.store, res)
        self.assertEqual(self.store.load_ledger().working(), [])

    def test_unknown_commit_does_not_block(self) -> None:
        """有未决提交 → **不再整轮停手**（2026-12-04 18:20 架构口径）.

        账本只是几秒级防抖（DOING_TTL），那几笔由 CommitLog.begin() 按 key
        单独拦住；其它动作照常。旧行为是 verdict=hold、连领取都不做，
        实跑后果是任务线永久停摆（战地医疗箱从 14:39 卡到 18:39）。
        """
        clog = CommitLog(self.store.root)
        op, _ = clog.begin("buy", "k-unknown")
        clog.finish(op.op_id, "unknown", "断电")
        flows = FakeFlows([Slot("pharmacy", "done")])
        res = RC.reconcile(flows, self.store, do_claim=True)
        self.assertNotEqual(res.verdict, "hold")
        self.assertTrue(res.unknown_commits)      # 仍然如实报告
        self.assertEqual(res.claimed, 1)          # 领取照做
        self.assertNotIn("hold", res.actions)

    def test_hold_when_all_slots_unknown(self) -> None:
        flows = FakeFlows([Slot(f, "unknown") for f in
                           ("tech", "workbench", "pharmacy", "armory")])
        res = RC.reconcile(flows, self.store)
        self.assertEqual(res.verdict, "hold")
        self.assertFalse(res.read_ok)

    def test_hold_when_no_slots(self) -> None:
        res = RC.reconcile(FakeFlows([]), self.store)
        self.assertEqual(res.verdict, "hold")

    def test_claim_marks_and_reports(self) -> None:
        flows = FakeFlows([Slot("workbench", "done")])
        res = RC.reconcile(flows, self.store, do_claim=True)
        self.assertEqual(res.claimed, 1)
        self.assertEqual(flows.claim_calls, 1)
        self.assertTrue(any(c["facility"] == "workbench" for c in res.claimable))

    def test_material_diff_detected(self) -> None:
        ledger = self.store.load_ledger()
        ledger.materials = {"原木木板": 5}
        self.store.save_ledger(ledger)
        flows = FakeFlows([Slot("armory", "idle")])
        res = RC.reconcile(flows, self.store,
                           material_reader=lambda names: {"原木木板": 1})
        self.assertIn("原木木板", res.material_diff)
        self.assertEqual(res.material_diff["原木木板"]["diff"], -4)
        RC.apply_result(self.store, res)
        self.assertEqual(self.store.load_ledger().material("原木木板"), 1)

    def test_material_reader_empty_is_not_diff(self) -> None:
        """读不到材料（返回空）不能当成"持有 0"去改账本."""
        ledger = self.store.load_ledger()
        ledger.materials = {"原木木板": 5}
        self.store.save_ledger(ledger)
        res = RC.reconcile(FakeFlows([Slot("armory", "idle")]), self.store,
                           material_reader=lambda names: {})
        self.assertEqual(res.material_diff, {})
        self.assertEqual(self.store.load_ledger().material("原木木板"), 5)

    def test_full_level_market_fail_is_note_only(self) -> None:
        flows = FakeFlows([Slot("tech", "idle")], market_ok=False)
        res = RC.reconcile(flows, self.store, level="full")
        self.assertTrue(any("交易行" in n or "出售页" in n for n in res.notes))
        self.assertNotEqual(res.verdict, "hold")

    def test_full_level_reads_slots_and_balance(self) -> None:
        flows = FakeFlows([Slot("tech", "idle")], market_ok=True)
        res = RC.reconcile(flows, self.store, level="full")
        self.assertEqual(res.market.get("slots"), {"used": 1, "total": 15})
        self.assertEqual(res.balance, 100_000_000)

    def test_summary_text(self) -> None:
        flows = FakeFlows([Slot("workbench", "working", 600)])
        txt = RC.reconcile(flows, self.store).summary()
        self.assertIn("裁决=", txt)
        self.assertIn("认领在制", txt)


if __name__ == "__main__":
    unittest.main(verbosity=2)
