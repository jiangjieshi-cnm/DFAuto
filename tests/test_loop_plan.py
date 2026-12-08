# -*- coding: utf-8 -*-
"""排程生成的离线测试（窗口函数与清单全部打桩，不触网）."""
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
from dfauto.duty import LoopStore  # noqa: E402


def no_window(name: str, hours: float) -> dict:
    return {"available": False}


class TestLoopPlan(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = LoopStore(Path(self._tmp.name))
        self.cfg = {"loop": {"auto_sell": False, "keep_batches": {},
                             "check_interval_seconds": 3600}}

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # ------------------------------------------------------------ 领取
    def test_claim_entry_scheduled_after_finish(self) -> None:
        now = time.time()
        ledger = self.store.load_ledger()
        ledger.craft_started(facility="workbench", output="TTV", qty=1,
                             seconds=3600, now=now)
        self.store.save_ledger(ledger)
        built = LP.build_entries(self.cfg, self.store, now=now, window_fn=no_window)
        claims = [e for e in built["entries"] if e["action"] == "claim"]
        self.assertEqual(len(claims), 1)
        self.assertAlmostEqual(claims[0]["at"], now + 3600 + LP.CLAIM_DELAY, delta=1)

    def test_claim_overdue_fires_now(self) -> None:
        now = time.time()
        ledger = self.store.load_ledger()
        ledger.craft_started(facility="armory", output="背心", qty=1,
                             seconds=600, now=now - 5000)   # 早就该完工
        self.store.save_ledger(ledger)
        built = LP.build_entries(self.cfg, self.store, now=now, window_fn=no_window)
        claim = [e for e in built["entries"] if e["action"] == "claim"][0]
        self.assertLessEqual(claim["at"], now + 1)

    # ------------------------------------------------------------ 售卖
    def test_sell_entry_from_list(self) -> None:
        entry = SimpleNamespace(
            name=".300 BLK TTV", category="弹药", container="主仓库", node=4,
            row=0, col=1, qty=120, unit_price=0, note="",
            to_dict=lambda: {"name": ".300 BLK TTV", "category": "弹药",
                             "container": "主仓库", "node": 4, "row": 0, "col": 1,
                             "qty": 120, "unit_price": 0, "note": ""})
        self.cfg["loop"]["auto_sell"] = True
        with patch("dfauto.custom_sell.load_list", return_value=[entry]):
            built = LP.build_entries(self.cfg, self.store, now=time.time(),
                                     window_fn=no_window)
        sells = [e for e in built["entries"] if e["action"] == "sell"]
        self.assertEqual(len(sells), 1)
        self.assertEqual(sells[0]["params"]["name"], ".300 BLK TTV")

    def test_sell_not_delayed_by_next_batch_when_stock_claimed(self) -> None:
        """领到手的成品必须现在卖：不能被"同名下一批还在制"推到 8 小时后.

        2026-11-24 实跑事故：01:24 领 240 发 TTV 后立刻开工新一批，卖单被推到
        09:32 / 17:45，一整天没上架。
        """
        entry = SimpleNamespace(
            name=".300 BLK TTV", category="弹药", container="主仓库", node=4,
            row=0, col=1, qty=0, unit_price=0, note="",
            to_dict=lambda: {"name": ".300 BLK TTV", "category": "弹药"})
        now = time.time()
        ledger = self.store.load_ledger()
        first = ledger.craft_started(facility="workbench", output=".300 BLK TTV",
                                     qty=1, seconds=3600, now=now - 7200)
        ledger.craft_finished(first["id"])          # 已完工并领取 → 有成品在手
        ledger.craft_started(facility="workbench", output=".300 BLK TTV",
                             qty=1, seconds=28800, now=now)   # 刚开工的新一批
        self.store.save_ledger(ledger)
        self.cfg["loop"]["auto_sell"] = True
        with patch("dfauto.custom_sell.load_list", return_value=[entry]):
            built = LP.build_entries(self.cfg, self.store, now=now,
                                     window_fn=no_window)
        sells = [e for e in built["entries"] if e["action"] == "sell"]
        self.assertEqual(len(sells), 1)
        self.assertLessEqual(sells[0]["at"], now + 1)

    def test_sell_waits_when_nothing_claimed(self) -> None:
        """手里没成品时仍要等这批完工领取，不能拿空仓库去核对."""
        entry = SimpleNamespace(
            name=".300 BLK TTV", category="弹药", container="主仓库", node=4,
            row=0, col=1, qty=0, unit_price=0, note="",
            to_dict=lambda: {"name": ".300 BLK TTV", "category": "弹药"})
        now = time.time()
        ledger = self.store.load_ledger()
        ledger.craft_started(facility="workbench", output=".300 BLK TTV",
                             qty=1, seconds=28800, now=now)
        self.store.save_ledger(ledger)
        self.cfg["loop"]["auto_sell"] = True
        with patch("dfauto.custom_sell.load_list", return_value=[entry]):
            built = LP.build_entries(self.cfg, self.store, now=now,
                                     window_fn=no_window)
        sells = [e for e in built["entries"] if e["action"] == "sell"]
        self.assertEqual(len(sells), 1)
        self.assertGreaterEqual(sells[0]["at"], now + 28800)

    def test_sell_skipped_when_already_listed(self) -> None:
        entry = SimpleNamespace(
            name=".300 BLK TTV", category="弹药", container="主仓库", node=4,
            row=0, col=1, qty=120, unit_price=0, note="",
            to_dict=lambda: {"name": ".300 BLK TTV"})
        ledger = self.store.load_ledger()
        ledger.listing_added(name=".300 BLK TTV", qty=120, price=7000)
        self.store.save_ledger(ledger)
        self.cfg["loop"]["auto_sell"] = True
        with patch("dfauto.custom_sell.load_list", return_value=[entry]):
            built = LP.build_entries(self.cfg, self.store, now=time.time(),
                                     window_fn=no_window)
        self.assertEqual([e for e in built["entries"] if e["action"] == "sell"], [])
        self.assertTrue(any("已在挂单" in n for n in built["notes"]))

    def test_sell_skipped_when_batch_already_committed_done(self) -> None:
        """今日这一批已上架成功（提交账本 done）→ 不再排售卖.

        2026-11-29 实跑：01:09 上架 300 发成功后，01:20/01:31/01:41/02:11/02:26
        反复重排同一个卖单，每次撞 loop_lock 的 duplicate 原样返回，白醒一轮、
        每 10 分钟抢一次游戏窗口。
        """
        from dfauto.loop_lock import CommitLog

        entry = SimpleNamespace(
            name=".300 BLK TTV", category="弹药", container="主仓库", node=4,
            row=0, col=1, qty=120, unit_price=0, note="",
            to_dict=lambda: {"name": ".300 BLK TTV"})
        now = time.time()
        ledger = self.store.load_ledger()
        ledger.craft_started(facility="workbench", output=".300 BLK TTV",
                             qty=1, seconds=3600, now=now - 7200)   # gen=1
        self.store.save_ledger(ledger)
        day = time.strftime("%Y%m%d", time.localtime(now))
        key = CommitLog.key_of("sell", name=".300 BLK TTV", qty=120, day=day, gen=1)
        log = CommitLog(self.store.root)
        op, _ = log.begin("sell", key, {"name": ".300 BLK TTV"})
        log.finish(op.op_id, "done", "listed")
        self.cfg["loop"]["auto_sell"] = True
        with patch("dfauto.custom_sell.load_list", return_value=[entry]):
            built = LP.build_entries(self.cfg, self.store, now=now,
                                     window_fn=no_window)
        self.assertEqual([e for e in built["entries"] if e["action"] == "sell"], [])
        self.assertTrue(any("已上架成功过" in n for n in built["notes"]))

    def test_sell_not_skipped_after_new_batch(self) -> None:
        """新一批（gen 变了）要照常排售卖，不能被上一批的 done 挡死."""
        from dfauto.loop_lock import CommitLog

        entry = SimpleNamespace(
            name=".300 BLK TTV", category="弹药", container="主仓库", node=4,
            row=0, col=1, qty=120, unit_price=0, note="",
            to_dict=lambda: {"name": ".300 BLK TTV"})
        now = time.time()
        ledger = self.store.load_ledger()
        ledger.craft_started(facility="workbench", output=".300 BLK TTV",
                             qty=1, seconds=3600, now=now - 7200)
        first = ledger.craft_started(facility="workbench", output=".300 BLK TTV",
                                     qty=1, seconds=3600, now=now - 3600)   # gen=2
        ledger.craft_finished(first["id"])
        self.store.save_ledger(ledger)
        day = time.strftime("%Y%m%d", time.localtime(now))
        key = CommitLog.key_of("sell", name=".300 BLK TTV", qty=120, day=day, gen=1)
        log = CommitLog(self.store.root)
        op, _ = log.begin("sell", key, {"name": ".300 BLK TTV"})
        log.finish(op.op_id, "done", "listed")
        self.cfg["loop"]["auto_sell"] = True
        with patch("dfauto.custom_sell.load_list", return_value=[entry]):
            built = LP.build_entries(self.cfg, self.store, now=now,
                                     window_fn=no_window)
        self.assertEqual(len([e for e in built["entries"]
                              if e["action"] == "sell"]), 1)

    def test_sell_backoff_after_repeated_failures(self) -> None:
        """连败 3 次的目标要暂停，不能每轮都去试一遍（白烧界面时间）."""
        entry = SimpleNamespace(
            name=".300 BLK TTV", category="弹药", container="主仓库", node=4,
            row=0, col=1, qty=120, unit_price=0, note="",
            to_dict=lambda: {"name": ".300 BLK TTV", "category": "弹药"})
        sched = self.store.load_schedule()
        now = time.time()
        sched.items = [{"id": f"x{i}", "at": now, "action": "sell",
                        "params": {"name": ".300 BLK TTV"}, "state": "failed",
                        "done_at": now, "created_at": now, "note": ""}
                       for i in range(LP.FAIL_LIMIT)]
        self.store.save_schedule(sched)
        self.cfg["loop"]["auto_sell"] = True
        with patch("dfauto.custom_sell.load_list", return_value=[entry]):
            built = LP.build_entries(self.cfg, self.store, now=time.time(),
                                     window_fn=no_window)
        self.assertEqual([e for e in built["entries"] if e["action"] == "sell"], [])
        self.assertTrue(any("暂停" in n for n in built["notes"]))

    def test_fail_backoff_expires(self) -> None:
        """超过退避窗口后要重新尝试（不能永久停摆）."""
        entry = SimpleNamespace(
            name=".300 BLK TTV", category="弹药", container="主仓库", node=4,
            row=0, col=1, qty=120, unit_price=0, note="",
            to_dict=lambda: {"name": ".300 BLK TTV"})
        sched = self.store.load_schedule()
        now = time.time()
        sched.items = [{"id": f"y{i}", "at": now, "action": "sell",
                        "params": {"name": ".300 BLK TTV"}, "state": "failed",
                        "done_at": now - LP.FAIL_WINDOW - 60,      # 已经过了窗口
                        "created_at": now - LP.FAIL_WINDOW - 60, "note": ""}
                       for i in range(LP.FAIL_LIMIT)]
        self.store.save_schedule(sched)
        self.cfg["loop"]["auto_sell"] = True
        with patch("dfauto.custom_sell.load_list", return_value=[entry]):
            built = LP.build_entries(self.cfg, self.store, now=time.time(),
                                     window_fn=no_window)
        self.assertEqual(len([e for e in built["entries"] if e["action"] == "sell"]), 1)

    # ------------------------------------------------------------ 开工
    def test_craft_entry_with_material_gap(self) -> None:
        self.cfg["loop"]["keep_batches"] = {"防具台": 1}
        target = {"facility": "防具台", "output": "精英防弹背心（全新）", "qty": 1}
        cand = SimpleNamespace(facility="armory", facility_cn="防具台",
                               output="精英防弹背心（全新）", output_qty=1,
                               craft_seconds=28800, materials=[{"name": "原木木板", "qty": 1}],
                               leader_hits=0, source="oss")
        with patch("dfauto.custom_layer.load_input",
                   return_value=SimpleNamespace(targets=[target])), \
             patch("dfauto.custom_layer.load_candidates",
                   return_value={"防具台": [cand]}):
            built = LP.build_entries(self.cfg, self.store, now=time.time(),
                                     window_fn=no_window)
        crafts = [e for e in built["entries"] if e["action"] == "craft"]
        self.assertEqual(len(crafts), 1)
        p = crafts[0]["params"]
        self.assertEqual(p["facility"], "armory")
        self.assertEqual(p["craft_seconds"], 28800)
        # 2026-11-25 口径：3 倍备料（需要 1 → 目标 3，持有 0 → 买 3）
        self.assertEqual(p["buy"][0]["name"], "原木木板")
        self.assertEqual(p["buy"][0]["qty"], 3)

    def test_reserve_mult_from_config(self) -> None:
        """config.loop.reserve_mult 可改：=1 时退回「只备这一批」."""
        self.cfg["loop"]["keep_batches"] = {"防具台": 1}
        self.cfg["loop"]["reserve_mult"] = 1
        target = {"facility": "防具台", "output": "精英防弹背心（全新）", "qty": 1}
        cand = SimpleNamespace(facility="armory", facility_cn="防具台",
                               output="精英防弹背心（全新）", output_qty=1,
                               craft_seconds=28800, materials=[{"name": "原木木板", "qty": 1}],
                               leader_hits=0, source="oss")
        with patch("dfauto.custom_layer.load_input",
                   return_value=SimpleNamespace(targets=[target])), \
             patch("dfauto.custom_layer.load_candidates",
                   return_value={"防具台": [cand]}):
            built = LP.build_entries(self.cfg, self.store, now=time.time(),
                                     window_fn=no_window)
        crafts = [e for e in built["entries"] if e["action"] == "craft"]
        self.assertEqual(crafts[0]["params"]["buy"][0]["qty"], 1)

    def test_craft_skipped_when_already_working(self) -> None:
        self.cfg["loop"]["keep_batches"] = {"防具台": 1}
        target = {"facility": "防具台", "output": "精英防弹背心（全新）", "qty": 1}
        cand = SimpleNamespace(facility="armory", facility_cn="防具台",
                               output="精英防弹背心（全新）", output_qty=1,
                               craft_seconds=28800, materials=[],
                               leader_hits=0, source="oss")
        ledger = self.store.load_ledger()
        ledger.craft_started(facility="armory", output="精英防弹背心（全新）",
                             qty=1, seconds=28800)
        self.store.save_ledger(ledger)
        with patch("dfauto.custom_layer.load_input",
                   return_value=SimpleNamespace(targets=[target])), \
             patch("dfauto.custom_layer.load_candidates",
                   return_value={"防具台": [cand]}):
            built = LP.build_entries(self.cfg, self.store, now=time.time(),
                                     window_fn=no_window)
        self.assertEqual([e for e in built["entries"] if e["action"] == "craft"], [])

    def test_craft_respects_daily_cap(self) -> None:
        self.cfg["loop"]["keep_batches"] = {"防具台": 2}
        self.cfg["loop"]["max_batches_per_day"] = 1
        target = {"facility": "防具台", "output": "精英防弹背心（全新）", "qty": 1}
        cand = SimpleNamespace(facility="armory", facility_cn="防具台",
                               output="精英防弹背心（全新）", output_qty=1,
                               craft_seconds=28800, materials=[],
                               leader_hits=0, source="oss")
        ledger = self.store.load_ledger()
        ledger.craft_started(facility="armory", output="x", qty=1, seconds=60)
        ledger.craft_finished(ledger.crafts[0]["id"])      # 今天已开工 1 批（已领）
        self.store.save_ledger(ledger)
        with patch("dfauto.custom_layer.load_input",
                   return_value=SimpleNamespace(targets=[target])), \
             patch("dfauto.custom_layer.load_candidates",
                   return_value={"防具台": [cand]}):
            built = LP.build_entries(self.cfg, self.store, now=time.time(),
                                     window_fn=no_window)
        self.assertEqual([e for e in built["entries"] if e["action"] == "craft"], [])
        self.assertTrue(any("上限" in n for n in built["notes"]))

    # ------------------------------------------------------------ 窗口
    def test_window_pushes_entry_to_next_slot(self) -> None:
        now = time.time()

        def win(name: str, hours: float) -> dict:
            return {"available": True, "in_window": False, "next_start_in_hours": 2}

        at, w = LP.window_at("TTV", 8, now=now, window_fn=win)
        self.assertAlmostEqual(at, now + 7200, delta=1)

    def test_window_in_window_is_now(self) -> None:
        now = time.time()
        at, _ = LP.window_at("TTV", 8, now=now,
                             window_fn=lambda n, h: {"available": True, "in_window": True})
        self.assertAlmostEqual(at, now, delta=1)

    def test_window_unavailable_is_now(self) -> None:
        now = time.time()
        at, _ = LP.window_at("TTV", 8, now=now, window_fn=no_window)
        self.assertAlmostEqual(at, now, delta=1)

    # ------------------------------------------------------------ 卖窗开关
    def _sell_stub(self, name: str = ".300 BLK TTV"):
        return SimpleNamespace(
            name=name, category="弹药", container="主仓库", node=4,
            row=0, col=1, qty=120, unit_price=0, note="",
            to_dict=lambda: {"name": name, "category": "弹药", "container": "主仓库",
                             "node": 4, "row": 0, "col": 1, "qty": 120,
                             "unit_price": 0, "note": ""})

    @staticmethod
    def _win3h(name: str, hours: float) -> dict:
        return {"available": True, "in_window": False, "next_start_in_hours": 3}

    def _built(self, cfg: dict):
        now = time.time()
        with patch("dfauto.custom_sell.load_list", return_value=[self._sell_stub()]):
            return LP.build_entries(cfg, self.store, now=now, window_fn=self._win3h), now

    def test_sell_defaults_to_advise(self) -> None:
        """两个开关都不填 → 不等窗口，现在卖（老行为不变）."""
        cfg = {"loop": {"auto_sell": True, "keep_batches": {},
                        "check_interval_seconds": 3600}}
        built, now = self._built(cfg)
        sell = [e for e in built["entries"] if e["action"] == "sell"][0]
        self.assertAlmostEqual(sell["at"], now, delta=2)

    def test_sell_enforce_waits_for_window(self) -> None:
        cfg = {"loop": {"auto_sell": True, "keep_batches": {},
                        "check_interval_seconds": 3600},
               "custom_craft": {"respect_windows": "advise"},
               "custom_sell": {"respect_windows": "enforce"}}
        built, now = self._built(cfg)
        sell = [e for e in built["entries"] if e["action"] == "sell"][0]
        self.assertAlmostEqual(sell["at"], now + 3 * 3600, delta=5)
        self.assertIn("卖窗", sell["note"])

    def test_sell_enforce_does_not_delay_craft(self) -> None:
        """卖窗 enforce 不能把开工也推后（TTV 会被推到 19:14 那种坑）."""
        cfg = {"loop": {"auto_sell": True, "keep_batches": {"工作台": 1},
                        "check_interval_seconds": 3600},
               "custom_craft": {"respect_windows": "advise"},
               "custom_sell": {"respect_windows": "enforce"}}
        targets = [{"facility": "工作台", "output": ".300 BLK TTV", "qty": 1,
                    "holdings": {}}]
        now = time.time()
        with patch("dfauto.custom_sell.load_list", return_value=[]), \
             patch("dfauto.custom_layer.load_input",
                   return_value=SimpleNamespace(targets=targets)), \
             patch("dfauto.custom_layer.load_candidates", return_value={}):
            built = LP.build_entries(cfg, self.store, now=now, window_fn=self._win3h)
        crafts = [e for e in built["entries"] if e["action"] == "craft"]
        self.assertEqual(len(crafts), 1)
        self.assertAlmostEqual(crafts[0]["at"], now, delta=5)

    def test_craft_enforce_still_applies_to_sell_when_unset(self) -> None:
        """custom_sell 没填时跟随 custom_craft（向后兼容）."""
        cfg = {"loop": {"auto_sell": True, "keep_batches": {},
                        "check_interval_seconds": 3600},
               "custom_craft": {"respect_windows": "enforce"}}
        built, now = self._built(cfg)
        sell = [e for e in built["entries"] if e["action"] == "sell"][0]
        self.assertAlmostEqual(sell["at"], now + 3 * 3600, delta=5)

    # ------------------------------------------------------------ 落盘与唤醒
    def test_apply_is_idempotent(self) -> None:
        built = {"entries": [{"at": time.time() + 60, "action": "check",
                              "params": {}, "note": "t"}]}
        self.assertEqual(LP.apply_entries(self.store, built), 1)
        self.assertEqual(LP.apply_entries(self.store, built), 0)

    def test_replace_clears_pending(self) -> None:
        old = {"entries": [{"at": time.time() + 60, "action": "check",
                            "params": {"v": 1}, "note": ""}]}
        LP.apply_entries(self.store, old)
        new = {"entries": [{"at": time.time() + 120, "action": "check",
                            "params": {"v": 2}, "note": ""}]}
        LP.apply_entries(self.store, new, replace=True)
        pending = self.store.load_schedule().pending()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["params"], {"v": 2})

    def test_next_wake_prefers_due_item(self) -> None:
        now = time.time()
        built = {"entries": [{"at": now + 120, "action": "check", "params": {}, "note": ""}]}
        LP.apply_entries(self.store, built)
        at, why = LP.next_wake(self.store, now=now, idle_max=600)
        self.assertAlmostEqual(at, now + 120, delta=2)
        self.assertIn("到点", why)

    def test_next_wake_idle_when_nothing_due(self) -> None:
        now = time.time()
        at, why = LP.next_wake(self.store, now=now, idle_max=600)
        self.assertAlmostEqual(at, now + 600, delta=2)
        self.assertIn("空闲", why)

    def test_next_wake_retries_overdue_pending_soon(self) -> None:
        """到期却没执行（游戏不在前台被跳过）→ 5 分钟后重试，不睡 30 分钟."""
        now = time.time()
        built = {"entries": [{"at": now - 60, "action": "claim",
                              "params": {"facility": "workbench"}, "note": ""}]}
        LP.apply_entries(self.store, built)
        at, why = LP.next_wake(self.store, now=now, idle_max=600)
        self.assertAlmostEqual(at, now + 300, delta=3)
        self.assertIn("到期未执行", why)

    def test_next_wake_sleeps_straight_to_next_task(self) -> None:
        """有待办就睡到那件事：8 小时的制造周期不该每 10 分钟空醒一次."""
        now = time.time()
        built = {"entries": [{"at": now + 40000, "action": "check", "params": {}, "note": ""}]}
        LP.apply_entries(self.store, built)
        at, why = LP.next_wake(self.store, now=now, idle_max=600)
        self.assertAlmostEqual(at, now + 40000, delta=2)
        self.assertIn("直接睡到", why)

    def test_next_wake_can_cap_at_idle_for_backward_compat(self) -> None:
        now = time.time()
        built = {"entries": [{"at": now + 40000, "action": "check", "params": {}, "note": ""}]}
        LP.apply_entries(self.store, built)
        at, why = LP.next_wake(self.store, now=now, idle_max=600,
                               sleep_to_next=False)
        self.assertAlmostEqual(at, now + 600, delta=2)
        self.assertIn("空闲轮询", why)

    def test_entries_sorted_by_time(self) -> None:
        now = time.time()
        ledger = self.store.load_ledger()
        ledger.craft_started(facility="workbench", output="TTV", qty=1, seconds=60, now=now)
        self.store.save_ledger(ledger)
        built = LP.build_entries(self.cfg, self.store, now=now, window_fn=no_window)
        times = [e["at"] for e in built["entries"]]
        self.assertEqual(times, sorted(times))


if __name__ == "__main__":
    unittest.main(verbosity=2)
