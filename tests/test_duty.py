# -*- coding: utf-8 -*-
"""跨进程状态层回归：排程 / 账本 / 打断判定.

这些逻辑决定"关掉程序再打开能不能接上"，所以全部用固定时间戳断言，
不依赖当前时刻。
"""
from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from dfauto import duty


class DutyTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = duty.LoopStore(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()


class LedgerTest(DutyTestBase):
    def test_roundtrip(self):
        led = duty.Ledger()
        led.materials["原木木板"] = 2
        led.add_spend(4200, "买原木木板", now=1000.0)
        self.store.save_ledger(led)
        back = self.store.load_ledger()
        self.assertEqual(back.material("原木木板"), 2)
        self.assertEqual(back.spend_within(3600, now=1000.0), 4200)

    def test_craft_lifecycle(self):
        led = duty.Ledger()
        rec = led.craft_started(facility="工作台", output=".300 BLK TTV",
                                qty=120, seconds=28800, now=1000.0)
        self.assertEqual(len(led.working()), 1)
        self.assertEqual(led.claimable(now=1000.0 + 28799), [])
        ready = led.claimable(now=1000.0 + 28800)
        self.assertEqual(len(ready), 1)
        led.craft_finished(rec["id"])
        self.assertEqual(led.working(), [])
        # 领取后不再重复出现在 claimable
        self.assertEqual(led.claimable(now=1e9), [])

    def test_same_ms_crafts_get_unique_ids(self):
        """同一毫秒内开工多个设施，id 不能撞（否则只会关掉第一条）."""
        led = duty.Ledger()
        recs = [led.craft_started(facility=f, output="", qty=0, seconds=3600,
                                  now=1795340867.856)
                for f in ("workbench", "armory", "pharmacy")]
        ids = [r["id"] for r in recs]
        self.assertEqual(len(set(ids)), 3, f"id 撞号：{ids}")
        # 关中间那个，另外两个必须还在
        led.craft_finished(recs[1]["id"])
        self.assertEqual([c["facility"] for c in led.working()],
                         ["workbench", "pharmacy"])

    def test_listing_lifecycle(self):
        led = duty.Ledger()
        rec = led.listing_added(name="战地医疗箱", qty=58, price=200000, now=1000.0)
        self.assertEqual(len(led.open_listings()), 1)
        led.listing_closed(rec["id"], sold=True)
        self.assertEqual(led.open_listings(), [])
        self.assertEqual(led.listings[0]["state"], "sold")

    def test_spend_window(self):
        led = duty.Ledger()
        led.add_spend(100, "a", now=100.0)
        led.add_spend(200, "b", now=1000.0)
        self.assertEqual(led.spend_within(3600, now=1000.0), 300)
        self.assertEqual(led.spend_within(500, now=1000.0), 200)

    def test_material_never_negative(self):
        led = duty.Ledger()
        self.assertEqual(led.adjust_material("钛合金", -3), 0)

    def test_prune_keeps_working_craft(self):
        led = duty.Ledger()
        led.craft_started(facility="工作台", output="X", qty=1, seconds=99999, now=0.0)
        led.add_spend(1, "old", now=0.0)
        led.prune(keep_seconds=86400, now=10 * 86400)
        self.assertEqual(len(led.working()), 1)
        self.assertEqual(led.spend, [])


class ScheduleTest(DutyTestBase):
    def test_dedupe_and_due(self):
        s = duty.Schedule()
        s.add(2000.0, "claim", {"facility": "工作台"})
        self.assertIsNone(s.add(2500.0, "claim", {"facility": "工作台"}))
        s.add(1000.0, "sell", {"name": "TTV"})
        self.assertEqual([it["action"] for it in s.due(now=1500.0)], ["sell"])
        self.assertEqual(s.next_at(now=1500.0), 2000.0)

    def test_mark_removes_from_pending(self):
        s = duty.Schedule()
        rec = s.add(1000.0, "claim", {})
        self.assertTrue(s.mark(rec["id"], "done"))
        self.assertEqual(s.pending(), [])
        self.assertIsNone(s.next_at(now=0.0))

    def test_same_action_different_params_not_deduped(self):
        s = duty.Schedule()
        s.add(1000.0, "craft", {"output": "A"})
        s.add(1000.0, "craft", {"output": "B"})
        self.assertEqual(len(s.pending()), 2)

    def test_drop_done_keeps_pending(self):
        s = duty.Schedule()
        rec = s.add(1000.0, "claim", {})
        s.add(2000.0, "sell", {"name": "A"})
        s.mark(rec["id"], "done")
        s.items[0]["done_at"] = 0.0
        s.drop_done(older_than=100, now=10000.0)
        self.assertEqual([it["action"] for it in s.items], ["sell"])


class StatusTest(DutyTestBase):
    def test_clean_exit_is_not_interrupted(self):
        self.store.begin("start")
        self.store.end("manual")
        self.assertFalse(self.store.interrupted())

    def test_dead_pid_is_interrupted(self):
        self.store.save_status(duty.Status(pid=999999, phase="sell", clean=False))
        self.assertTrue(self.store.interrupted())
        self.assertEqual(self.store.resume_summary()["last_phase"], "sell")

    def test_live_pid_not_interrupted(self):
        import os
        self.store.save_status(duty.Status(pid=os.getpid(), phase="x", clean=False))
        self.assertFalse(self.store.interrupted())

    def test_beat_updates_phase(self):
        self.store.begin("plan")
        self.store.beat("buy")
        self.assertEqual(self.store.load_status().phase, "buy")


class FileHygieneTest(DutyTestBase):
    def test_atomic_write_leaves_no_tmp(self):
        self.store.save_ledger(duty.Ledger())
        self.store.save_schedule(duty.Schedule())
        self.store.save_status(duty.Status())
        leftovers = list(Path(self._tmp.name).glob("*.tmp"))
        self.assertEqual(leftovers, [])

    def test_broken_json_falls_back_to_default(self):
        self.store.ledger_path.write_text("{not json", encoding="utf-8")
        led = self.store.load_ledger()
        self.assertEqual(led.crafts, [])
        self.assertEqual(led.materials, {})

    def test_resume_summary_shape(self):
        led = duty.Ledger()
        led.craft_started(facility="防具台", output="背心", qty=1, seconds=10, now=time.time() - 20)
        self.store.save_ledger(led)
        s = duty.Schedule()
        s.add(time.time() - 5, "claim", {"facility": "防具台"})
        self.store.save_schedule(s)
        out = self.store.resume_summary()
        for k in ("interrupted", "last_phase", "overdue_actions", "working_crafts",
                  "claimable", "open_listings", "spend_1h", "spend_24h", "next_at"):
            self.assertIn(k, out)
        self.assertEqual(len(out["claimable"]), 1)
        self.assertEqual(len(out["overdue_actions"]), 1)
        json.dumps(out, ensure_ascii=False)   # 必须可序列化


if __name__ == "__main__":
    unittest.main()
