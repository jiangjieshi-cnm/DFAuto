# -*- coding: utf-8 -*-
"""制造「提交后验证失败」的槽位兜底回归（2026-11-22 防弹背心假失败）.

实跑现象：防具台 8h 配方提交后，生产页转场慢，``_verify_started`` 读不到
「中止/收货」按钮 → 判 failed（submitted=True）。但特勤处总览明明显示
``armory working 07:54:32 精英防弹背心``。误判会让队列以为没开工、重复下单，
也会让报告把成功写成失败。
"""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from dfauto.services.compat import GameFlowsCraftBackend


class _Flows:
    def __init__(self, slots, state=None):
        self.slots = slots
        self._state = state or {"state": "unknown"}

    def _verify_started(self, timeout=None):        # noqa: D401
        return False

    def _read_timer(self):                          # noqa: D401
        return 28800

    def read_state(self):                           # noqa: D401
        return self._state

    def open_facility(self, facility):              # noqa: D401
        return True

    def scan_home_slots(self):                      # noqa: D401
        return self.slots


def _slot(fac, state, text):
    return SimpleNamespace(facility=fac, state=state, seconds_left=None, text=text)


class CraftSlotFallbackTest(unittest.TestCase):
    def _run(self, slots, item="精英防弹背心（全新）", facility="防具台"):
        b = GameFlowsCraftBackend(_Flows(slots))
        b.open_facility(facility)
        with patch("dfauto.services.compat.time.sleep", lambda *_: None):
            return b.verify_started(0, item), b.slot_evidence()

    def test_slot_working_means_started(self):
        res, ev = self._run([_slot("armory", "working",
                                  "精英防弹背心 07:54:32 生产头盔、护甲")])
        self.assertEqual(res, "ok")
        self.assertIn("armory", ev)

    def test_other_facility_working_is_not_this_craft(self):
        res, ev = self._run([_slot("workbench", "working",
                                   "300BLKTTV 06:16:54 生产子弹")])
        self.assertEqual(res, "failed")
        self.assertEqual(ev, "")

    def test_other_item_on_same_facility_is_not_this_craft(self):
        res, _ = self._run([_slot("armory", "working",
                                  "GN重型头盔 01:02:03 生产头盔")])
        self.assertEqual(res, "failed")

    def test_idle_slot_is_not_started(self):
        res, _ = self._run([_slot("armory", "idle", "空闲中")])
        self.assertEqual(res, "failed")


if __name__ == "__main__":
    unittest.main()
