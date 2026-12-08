# -*- coding: utf-8 -*-
"""「跑到某个钟点」的收工时刻与开工截止（2026-11-23 用户要求：跑到明天 12 点）.

两个容易搞错的点：

* ``--until 12:00`` 指**下一个** 12:00：23:00 启动是明天，09:00 启动是今天；
* 收工前不足「一批工时 + 领取余量」时**不该再开新批次**——开了也赶不上领，
  白占材料、白花钱（材料是买了才造的）。
"""
from __future__ import annotations

import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from dfauto import resident as CL  # noqa: E402
from dfauto import loop_plan as LP  # noqa: E402
from dfauto.duty import LoopStore  # noqa: E402


def _ts(text: str) -> float:
    return datetime.strptime(text, "%Y-%m-%d %H:%M").timestamp()


def no_window(name: str, hours: float) -> dict:
    return {"available": False}


class TestResolveDeadline(unittest.TestCase):
    def test_no_limit_means_inf(self) -> None:
        self.assertEqual(CL.resolve_deadline(None, 0, now=_ts("2026-11-23 23:00")),
                         float("inf"))

    def test_until_same_day_when_not_reached(self) -> None:
        got = CL.resolve_deadline("12:00", 0, now=_ts("2026-11-23 09:00"))
        self.assertEqual(got, _ts("2026-11-23 12:00"))

    def test_until_rolls_to_tomorrow_when_passed(self) -> None:
        # 用户场景：23:00 启动，次日 12:00 收工
        got = CL.resolve_deadline("12:00", 0, now=_ts("2026-11-23 23:00"))
        self.assertEqual(got, _ts("2026-11-24 12:00"))

    def test_until_exact_now_rolls_to_next_day(self) -> None:
        got = CL.resolve_deadline("12:00", 0, now=_ts("2026-11-23 12:00"))
        self.assertEqual(got, _ts("2026-11-24 12:00"))

    def test_minutes_and_until_take_earlier(self) -> None:
        now = _ts("2026-11-23 23:00")
        got = CL.resolve_deadline("12:00", 60, now=now)
        self.assertAlmostEqual(got, now + 3600, delta=1)

    def test_minutes_alone(self) -> None:
        now = _ts("2026-11-23 23:00")
        self.assertAlmostEqual(CL.resolve_deadline(None, 90, now=now), now + 5400, delta=1)

    def test_bad_format_rejected(self) -> None:
        for bad in ("12", "12:0x", "", "25:00", "12:61", ":30"):
            with self.assertRaises(ValueError, msg=bad):
                CL.resolve_deadline(bad, 0, now=time.time())

    def test_craft_cutoff_leaves_batch_lead(self) -> None:
        deadline = _ts("2026-11-24 12:00")
        cut = CL.craft_cutoff_for(deadline)
        self.assertIsNotNone(cut)
        self.assertAlmostEqual(cut, deadline - CL.CRAFT_LEAD_HOURS * 3600, delta=1)
        # 8.5 小时余量：04:30 之前还能开，之后不能
        self.assertEqual(datetime.fromtimestamp(cut).strftime("%H:%M"), "03:30")

    def test_craft_cutoff_none_without_deadline(self) -> None:
        self.assertIsNone(CL.craft_cutoff_for(float("inf")))


class TestCraftCutoffInPlan(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = LoopStore(Path(self._tmp.name))
        self.cfg = {"loop": {"auto_sell": False, "keep_batches": {"防具台": 1},
                             "check_interval_seconds": 3600}}
        self.target = {"facility": "防具台", "output": "精英防弹背心（全新）", "qty": 1}
        self.cand = SimpleNamespace(facility="armory", facility_cn="防具台",
                                    output="精英防弹背心（全新）", output_qty=1,
                                    craft_seconds=28800, materials=[],
                                    leader_hits=0, source="oss")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _build(self, now: float, cutoff: float | None):
        with patch("dfauto.custom_layer.load_input",
                   return_value=SimpleNamespace(targets=[self.target])), \
             patch("dfauto.custom_layer.load_candidates",
                   return_value={"防具台": [self.cand]}):
            return LP.build_entries(self.cfg, self.store, now=now,
                                    window_fn=no_window, craft_cutoff=cutoff)

    def test_crafts_before_cutoff(self) -> None:
        now = _ts("2026-11-23 23:00")
        built = self._build(now, _ts("2026-11-24 03:30"))
        self.assertEqual(len([e for e in built["entries"] if e["action"] == "craft"]), 1)

    def test_no_craft_after_cutoff(self) -> None:
        # 07:10 领完想再开一批 → 已过 03:30，不能再开（12:00 收工领不到）
        now = _ts("2026-11-24 07:10")
        built = self._build(now, _ts("2026-11-24 03:30"))
        self.assertEqual([e for e in built["entries"] if e["action"] == "craft"], [])
        self.assertTrue(any("开工截止" in n for n in built["notes"]),
                        f"缺截止说明：{built['notes']}")

    def test_cutoff_does_not_block_claim(self) -> None:
        # 截止只管「开工」：已完工的在制批次照样排领取
        now = _ts("2026-11-24 07:10")
        ledger = self.store.load_ledger()
        ledger.craft_started(facility="armory", output="精英防弹背心（全新）",
                             qty=1, seconds=60, now=now - 600)
        self.store.save_ledger(ledger)
        built = self._build(now, _ts("2026-11-24 03:30"))
        self.assertEqual(len([e for e in built["entries"] if e["action"] == "claim"]), 1)

    def test_no_cutoff_keeps_old_behaviour(self) -> None:
        now = _ts("2026-11-24 07:10")
        built = self._build(now, None)
        self.assertEqual(len([e for e in built["entries"] if e["action"] == "craft"]), 1)


if __name__ == "__main__":
    unittest.main()
