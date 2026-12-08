# -*- coding: utf-8 -*-
"""挂单核对的「固定锚点」测试（2026-11-25 修复）.

背景：核对时刻原来是 ``now + check_interval``，而 build_entries 每轮重排都会重算，
于是它永远停在"6 小时后"——11-22 到 11-25 一次都没执行过（日志里 20:28→02:28、
22:38→04:38、00:39→06:39 一路往后飘）。

修复后：以「上次核对成功」为锚 + 周期；**到期就写 now（本轮立刻做）**。
第二版的关键：不能写 ``now + 600``，因为常驻循环的睡醒周期正好是 600 秒——
每轮重排都会再推 10 分钟，永远差一步（13:14→13:23→13:33 的实证）。
本文件锁住这些行为，防止以后又被改回滚动。
"""
from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import loop_plan as LP  # noqa: E402
from dfauto.duty import LoopStore  # noqa: E402


def no_window(name: str, hours: float) -> dict:
    return {"available": False}


class TestCheckAnchor(unittest.TestCase):
    INTERVAL = 3600.0

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.store = LoopStore(self.root)
        self.cfg = {"loop": {"auto_sell": False, "keep_batches": {},
                             "check_interval_seconds": self.INTERVAL}}

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # ------------------------------------------------------------------ helpers
    def _checks(self, now: float) -> list[dict]:
        built = LP.build_entries(self.cfg, self.store, now=now, window_fn=no_window)
        return [e for e in built["entries"] if e["action"] == "check"]

    def _set_anchor(self, ts: float) -> None:
        ms = LP.MetaStore(self.root)
        meta = ms.load()
        meta.last_check_ok = ts
        ms.save(meta)

    # ------------------------------------------------------------------ cases
    def test_no_anchor_checks_now(self) -> None:
        """从没核对过：本轮立刻核对（不能是 now+600，否则永远到不了）."""
        now = time.time()
        got = self._checks(now)
        self.assertEqual(len(got), 1)
        self.assertAlmostEqual(got[0]["at"], now, delta=5)

    def test_no_anchor_does_not_drift_on_replan(self) -> None:
        """没有锚点时反复重排，目标时刻必须一直在"现在"，不能被推着往后跑."""
        now = time.time()
        for i in range(6):
            got = self._checks(now + 600 * i)[0]
            self.assertAlmostEqual(got["at"], now + 600 * i, delta=5)

    def test_anchor_plus_interval_not_now_plus_interval(self) -> None:
        """有锚点：下一次 = 锚点 + 周期。半小时前核对过 → 半小时后就该再核对."""
        now = time.time()
        self._set_anchor(now - 1800.0)
        got = self._checks(now)[0]
        self.assertAlmostEqual(got["at"], now + 1800.0, delta=5)
        # 关键回归：绝不能是 now + 一个完整周期
        self.assertLess(got["at"], now + self.INTERVAL - 60)

    def test_overdue_anchor_fires_now(self) -> None:
        """睡过头（锚点已过期）：立刻补一次，别又睡一个周期."""
        now = time.time()
        self._set_anchor(now - 3 * self.INTERVAL)
        got = self._checks(now)[0]
        self.assertAlmostEqual(got["at"], now, delta=5)

    def test_replan_does_not_drift(self) -> None:
        """连续重排（同一分钟里跑 5 次）不能让核对时刻往后跑."""
        now = time.time()
        self._set_anchor(now - 1800.0)
        first = self._checks(now)[0]["at"]
        later = [self._checks(now + 30 * i)[0]["at"] for i in range(1, 5)]
        # 锚点没变 → 目标时刻恒定（允许 1 秒浮点误差）
        for at in later:
            self.assertAlmostEqual(at, first, delta=1.0)

    def test_anchor_persists_across_restart(self) -> None:
        """锚点落盘：换一个 LoopStore 实例（模拟重启）仍然记得上次核对时刻."""
        ts = time.time() - 900.0
        self._set_anchor(ts)
        again = LoopStore(self.root)
        self.assertAlmostEqual(again.load_ledger() is not None and
                               LP.MetaStore(again.root).load().last_check_ok, ts, delta=1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
