# -*- coding: utf-8 -*-
"""计划级兑换回归（2026-11-25 用户发现）.

现象：钛合金的兑换一直不执行，用户问「不是设定好就算买 0 也执行兑换吗」。

根因：兑换只挂在「本轮真的要开工的 craft 条目」上（``_attach_exchange`` 在
craft 循环内调用）。背心 19:23 已开工、本轮 ``working_cnt >= want`` 直接
continue → 没有背心 craft 条目 → 钛合金没人认领 → 兑换整段消失，
累计账里既没有 done 也没有 blocked。

修法：把没被任何 craft 认领的剩余组数补成独立 ``action="exchange"`` 条目
（先买兑换料再换）。

时刻口径（2026-11-25 夜用户明确）：「兑换是买的**附属**步骤，什么时候买就
什么时候兑换」。所以这条条目**不排自己的节奏**，到点时刻对齐同一批开工/买入；
本轮没有开工批次才落在 now。退避也走全局 ``fail_step``，不再有 20 分钟特例。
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
from dfauto.duty import LoopStore  # noqa: E402


def no_window(name: str, hours: float) -> dict:
    return {"available": False}


def later_window(name: str, hours: float) -> dict:
    """2 小时后才进开工窗口（用来验证兑换跟着批次走）."""
    return {"available": True, "in_window": False, "next_start_in_hours": 2.0}


class PlanLevelExchangeTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = LoopStore(Path(self._tmp.name))
        # 账本：防具台背心已在制（所以本轮不会有它的 craft 条目）
        ledger = self.store.load_ledger()
        ledger.craft_started(facility="armory", output="精英防弹背心（全新）",
                             qty=1, seconds=28800)
        self.store.save_ledger(ledger)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _plan(self) -> dict:
        return {
            "generated_at": time.time(),
            "buy": [], "craft": [],
            "exchange": [{"item": "钛合金", "need": 2, "hold": 0, "groups": 1,
                          "trigger": "low", "output_qty": 4,
                          "materials": [{"name": "可编程处理器", "qty": 1},
                                        {"name": "清新橘味能量凝胶", "qty": 1}]}],
            "risks": [],
        }

    def _built(self, cfg: dict | None = None, window_fn=no_window,
               keep: dict | None = None) -> dict:
        cfg = cfg or {"loop": {"fail_limit": 0,
                               "keep_batches": keep if keep is not None else {}}}
        cand = SimpleNamespace(output="精英防弹背心（全新）", output_qty=1,
                               craft_seconds=8 * 3600,
                               materials=[{"name": "原木木板", "qty": 4}])
        targets = [{"facility": "防具台", "output": "精英防弹背心（全新）",
                    "qty": 1}]
        if keep is not None:
            cfg = {"loop": {"fail_limit": 0, "keep_batches": keep,
                            "max_batches_per_day": 4},
                   "custom_craft": {"respect_windows": "enforce"}}
        with patch("dfauto.custom_layer_plan_path", create=True), \
             patch("dfauto.custom_sell.load_list", return_value=[]), \
             patch("dfauto.custom_layer.load_input",
                   return_value=SimpleNamespace(targets=targets)), \
             patch("dfauto.custom_layer.load_candidates",
                   return_value={"防具台": [cand]}), \
             patch("dfauto.loop_plan._load_exchange_plan",
                   return_value=[{"item": "钛合金", "groups": 1, "trigger": "low",
                                  "_taken": False}]):
            return LP.build_entries(cfg, self.store, now=time.time(),
                                    window_fn=window_fn)

    def test_exchange_entry_appears_without_craft(self):
        """宿主批次在制（没有 craft 条目）时，兑换仍要排出来."""
        built = self._built()
        ex = [e for e in built["entries"] if e["action"] == "exchange"]
        self.assertEqual(len(ex), 1, "背心在制也不该让钛合金兑换消失")
        self.assertEqual(ex[0]["params"]["exchange"][0]["item"], "钛合金")
        self.assertEqual([e for e in built["entries"] if e["action"] == "craft"], [])

    def test_exchange_entry_carries_material_buy(self):
        """兑换料（可编程处理器等）要跟着一起买，否则又是「一键补齐」."""
        built = self._built()
        ex = [e for e in built["entries"] if e["action"] == "exchange"][0]
        names = {b["name"] for b in ex["params"]["buy"]}
        self.assertIn("可编程处理器", names)
        self.assertIn("清新橘味能量凝胶", names)

    def test_exchange_waits_at_now_when_nothing_to_buy(self):
        """没有开工/买入批次时，兑换就在本轮做（买 0 也换）."""
        now = time.time()
        built = self._built()
        ex = [e for e in built["entries"] if e["action"] == "exchange"][0]
        self.assertAlmostEqual(ex["at"], now, delta=5)

    def test_exchange_follows_batch_time(self):
        """有开工批次时，兑换的到点时刻 = 那一批的时刻（买完即换）."""
        now = time.time()
        built = self._built(
            keep={"防具台": 2},
            window_fn=later_window)
        craft = [e for e in built["entries"] if e["action"] == "craft"]
        ex = [e for e in built["entries"] if e["action"] == "exchange"]
        self.assertEqual(len(craft), 1, "keep=2 但只 1 批在制 → 应排一批")
        self.assertEqual(len(ex), 1)
        self.assertAlmostEqual(craft[0]["at"], now + 2 * 3600, delta=60)
        self.assertAlmostEqual(ex[0]["at"], craft[0]["at"], delta=1,
                               msg="兑换必须跟着同一批买入，而不是自己排个时刻")

    def _seed_fail(self, n: int, *, ago: float) -> None:
        """造 n 条「兑换失败」记录（recent_failures 按 _item_key 统计）."""
        now = time.time()
        sched = self.store.load_schedule()
        sched.items = [{"id": f"ex{i}", "at": now - ago, "action": "exchange",
                        "params": {"item": "钛合金",
                                   "exchange": [{"item": "钛合金", "groups": 1}]},
                        "state": "failed", "done_at": now - ago,
                        "created_at": now - ago, "note": ""}
                       for i in range(n)]
        self.store.save_schedule(sched)

    def test_exchange_retry_uses_common_backoff(self):
        """退避走全局 fail_step（连败递增），不再有固定 20 分钟特例."""
        self._seed_fail(3, ago=300)          # 上次失败在 5 分钟前
        now = time.time()
        built = self._built()
        ex = [e for e in built["entries"] if e["action"] == "exchange"][0]
        self.assertTrue(ex.get("retry"))
        # 通用退避：第 3 次连败 = 3 × 10 分钟 = 30 分钟；5 分钟前失败 → 25 分钟后
        self.assertAlmostEqual(ex["at"], now + 25 * 60, delta=60)
        self.assertNotAlmostEqual(ex["at"], now + 15 * 60, delta=60,
                                  msg="旧的固定 20 分钟节奏应当已经删掉")

    def test_next_wake_is_not_now_for_exchange(self):
        """兑换失败后要退避，不能把 next_wake 拉到当下（否则循环空转忙跑）."""
        # 核对锚点设成刚刚核对过，避免「无锚点立即核对」本身把 wake 拉到 now
        ms = LP.MetaStore(self.store.root)
        meta = ms.load()
        meta.last_check_ok = time.time()
        ms.save(meta)
        self._seed_fail(1, ago=60)
        built = self._built()
        LP.apply_entries(self.store, built, replace=True)
        wake, _why = LP.next_wake(self.store, idle_max=6 * 3600,
                                  retry_window=6 * 3600, retry_poll=600)
        self.assertGreater(wake, time.time() + 5 * 60,
                           "兑换条目应带通用退避，而不是立刻到期")


if __name__ == "__main__":
    unittest.main()
