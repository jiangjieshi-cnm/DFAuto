# -*- coding: utf-8 -*-
"""售卖窗口闸 + 失败退避（2026-11-24 用户要求的三件事）.

1. enforce 的窗口判定要**接进常驻循环**：排程时排到窗口时刻，真上架前再判一次；
2. 冷却不再是"3 次静默 6 小时"，默认 6 小时内持续尝试（间隔递增）；
3. 有待办就睡到那件事，不按 10 分钟切碎（见 test_loop_plan.test_next_wake_*）。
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


def window_in_2h(name: str, hours: float) -> dict:
    return {"available": True, "in_window": False, "next_start_in_hours": 2.0,
            "best_start_hours": [3], "best_sell_hours": [3]}


def window_now(name: str, hours: float) -> dict:
    return {"available": True, "in_window": True, "next_start_in_hours": 0.0,
            "best_start_hours": [3], "best_sell_hours": [3]}


def no_window(name: str, hours: float) -> dict:
    return {"available": False}


class TestSellGate(unittest.TestCase):
    def test_advise_never_blocks(self) -> None:
        ok, at, why = LP.sell_gate({"custom_sell": {"respect_windows": "advise"}},
                                   "TTV", window_fn=window_in_2h)
        self.assertTrue(ok)
        self.assertIn("advise", why)

    def test_enforce_blocks_outside_window(self) -> None:
        now = time.time()
        ok, at, why = LP.sell_gate({"custom_sell": {"respect_windows": "enforce"}},
                                   "TTV", now=now, window_fn=window_in_2h)
        self.assertFalse(ok)
        self.assertAlmostEqual(at, now + 2 * 3600, delta=5)
        self.assertIn("不在卖窗", why)

    def test_enforce_allows_inside_window(self) -> None:
        ok, _at, why = LP.sell_gate({"custom_sell": {"respect_windows": "enforce"}},
                                    "TTV", window_fn=window_now)
        self.assertTrue(ok)
        self.assertIn("卖窗内", why)

    def test_enforce_follows_craft_switch_when_unset(self) -> None:
        """custom_sell 不填时沿用 custom_craft 的老行为（向后兼容）."""
        ok, _at, _why = LP.sell_gate({"custom_craft": {"respect_windows": "enforce"}},
                                     "TTV", window_fn=window_in_2h)
        self.assertFalse(ok)

    def test_gate_is_consulted_before_listing(self) -> None:
        """执行层真的会问窗口闸：拿一个到期 sell，enforce + 不在窗口 → 不点."""
        with tempfile.TemporaryDirectory() as tmp:
            store = LoopStore(Path(tmp))
            sched = store.load_schedule()
            it = sched.add(time.time() - 1, "sell", {"name": "TTV", "qty": 1},
                           note="test")
            store.save_schedule(sched)
            ctx = SimpleNamespace(cfg={"custom_sell": {"respect_windows": "enforce"}},
                                  store=store, rehearse=False,
                                  window_fn=window_in_2h, ensure_flows=lambda: None)
            called = []
            with patch.object(RS, "_sell_one", lambda c, p: called.append(p) or (True, "listed")), \
                    patch.object(RS, "log", lambda *a, **k: None):
                RS.execute_due(ctx, [dict(it)])
            self.assertEqual(called, [])
            rec = next(x for x in store.load_schedule().items if x["id"] == it["id"])
            self.assertEqual(rec["state"], "pending")     # 推迟，不是 failed
            self.assertGreater(rec["at"], time.time() + 3600)


class TestFailBackoff(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = LoopStore(Path(self._tmp.name))
        self.entry = SimpleNamespace(
            name=".300 BLK TTV", category="弹药", container="主仓库", node=4,
            row=0, col=1, qty=120, unit_price=0, note="",
            to_dict=lambda: {"name": ".300 BLK TTV", "category": "弹药"})

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _seed(self, n: int, *, ago: float) -> None:
        now = time.time()
        sched = self.store.load_schedule()
        sched.items = [{"id": f"f{i}", "at": now - ago, "action": "sell",
                        "params": {"name": ".300 BLK TTV"}, "state": "failed",
                        "done_at": now - ago, "created_at": now - ago, "note": ""}
                       for i in range(n)]
        self.store.save_schedule(sched)

    def _built(self, cfg: dict):
        # 本文件专测「卖窗 + 退避」，把计划级兑换（2026-11-25 新增，at=now
        # 会把 next_wake 拉到现在）屏蔽掉，否则会盖住要验的卖单重试时刻。
        with patch("dfauto.custom_sell.load_list", return_value=[self.entry]), \
             patch("dfauto.loop_plan._load_exchange_plan", return_value=[]):
            return LP.build_entries(cfg, self.store, now=time.time(),
                                    window_fn=no_window)

    def test_zero_limit_keeps_retrying_instead_of_pausing(self) -> None:
        """fail_limit=0：连败 5 次也不跳过，只是把下次尝试往后挪.

        2026-11-25 用户口径（Q5=A）：**卖单**改成固定 10 分钟重试，不随连败递增
        ——卖窗通常只有 1–2 小时，递增到 60 分钟等于一个窗口只能试两次。
        """
        self._seed(5, ago=60)
        built = self._built({"loop": {"auto_sell": True, "fail_limit": 0,
                                      "keep_batches": {}}})
        sells = [e for e in built["entries"] if e["action"] == "sell"]
        self.assertEqual(len(sells), 1)
        # 5 次连败仍然只等 ~10 分钟（不是 50 分钟）
        self.assertGreater(sells[0]["at"], time.time() + 7 * 60)
        self.assertLess(sells[0]["at"], time.time() + 13 * 60)
        self.assertFalse(any("暂停" in n for n in built["notes"]))

    def test_positive_limit_still_pauses(self) -> None:
        self._seed(3, ago=600)
        built = self._built({"loop": {"auto_sell": True, "fail_limit": 3,
                                      "keep_batches": {}}})
        self.assertEqual([e for e in built["entries"] if e["action"] == "sell"], [])
        self.assertTrue(any("暂停" in n for n in built["notes"]))

    def test_backoff_grows_with_failures(self) -> None:
        self._seed(1, ago=60)
        built = self._built({"loop": {"auto_sell": True, "fail_limit": 0,
                                      "keep_batches": {}}})
        one = [e for e in built["entries"] if e["action"] == "sell"][0]["at"]
        self.store.load_schedule().items.clear()
        self.store.save_schedule(self.store.load_schedule())
        self._seed(3, ago=60)
        built = self._built({"loop": {"auto_sell": True, "fail_limit": 0,
                                      "keep_batches": {}}})
        three = [e for e in built["entries"] if e["action"] == "sell"][0]["at"]
        self.assertGreater(three, one)


    def test_scheduled_retry_is_slept_to_directly(self) -> None:
        """排好重试时刻后直接睡到那条，不再每 10 分钟空醒一遍.

        这里先写一个"刚核对过"的锚点：核对条目已接通「到期即 now」，
        没有锚点时它会立刻到期、把 next_wake 拉到 5 分钟后，掩盖本用例要验的
        「卖单重试优先于核对」。
        """
        ms = LP.MetaStore(self.store.root)
        meta = ms.load()
        meta.last_check_ok = time.time() - 60
        ms.save(meta)
        self._seed(1, ago=60)
        built = self._built({"loop": {"auto_sell": True, "fail_limit": 0,
                                      "keep_batches": {}}})
        sells = [e for e in built["entries"] if e["action"] == "sell"]
        self.assertTrue(sells[0].get("retry"))
        LP.apply_entries(self.store, built, replace=True)
        at, _why = LP.next_wake(self.store, idle_max=1800,
                                retry_window=6 * 3600, retry_poll=600)
        # 上次失败在 60 秒前 → 下一次尝试约在 9 分钟后，而不是 6 小时后的核对
        self.assertAlmostEqual(at, time.time() + 540, delta=20)

    def test_next_wake_does_not_sleep_past_retry(self) -> None:
        """有失败记录时不能一觉睡到 6 小时外的核对，否则退避重试永远不发生；
        醒来的节奏是 fail_backoff_minutes（默认 10 分钟），不是 idle 的 30 分钟."""
        self._seed(1, ago=60)
        sched = self.store.load_schedule()
        sched.add(time.time() + 6 * 3600, "check", {})
        self.store.save_schedule(sched)
        at, why = LP.next_wake(self.store, idle_max=1800, retry_window=6 * 3600,
                               retry_poll=600)
        self.assertAlmostEqual(at, time.time() + 600, delta=5)
        self.assertIn("重试", why)


if __name__ == "__main__":
    unittest.main()
