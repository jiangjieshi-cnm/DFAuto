# -*- coding: utf-8 -*-
"""看护脚本判活口径的回归测试（2026-12-01 两次静默死亡后新增）."""
from __future__ import annotations

import importlib.util
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.duty import LoopStore, Status  # noqa: E402

spec = importlib.util.spec_from_file_location("dfauto_watchdog", ROOT / "_watchdog.py")
WD = importlib.util.module_from_spec(spec)
spec.loader.exec_module(WD)


class WatchdogCheckTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = LoopStore(self.tmp.name)
        self._orig_alive = WD.pid_alive

    def tearDown(self) -> None:
        WD.pid_alive = self._orig_alive
        self.tmp.cleanup()

    def _status(self, **kw) -> None:
        base = dict(pid=4321, started_at=time.time() - 600,
                    updated_at=time.time(), phase="reconcile",
                    clean=False, stop_reason="")
        base.update(kw)
        self.store.save_status(Status(**base))

    def test_alive_when_pid_alive_and_heartbeat_fresh(self) -> None:
        WD.pid_alive = lambda pid: True
        self._status()
        state, why = WD.check(self.store, stall=420)
        self.assertEqual(state, "alive", why)

    def test_dead_when_process_gone(self) -> None:
        WD.pid_alive = lambda pid: False
        self._status(updated_at=time.time() - 300)
        state, why = WD.check(self.store, stall=420)
        self.assertEqual(state, "dead", why)
        self.assertIn("4321", why)

    def test_stalled_when_process_alive_but_heartbeat_stale(self) -> None:
        WD.pid_alive = lambda pid: True
        self._status(updated_at=time.time() - 900)
        state, why = WD.check(self.store, stall=420)
        self.assertEqual(state, "stalled", why)

    def test_stopped_manual_is_not_restarted(self) -> None:
        WD.pid_alive = lambda pid: False
        self._status(clean=True, stop_reason="manual", updated_at=time.time() - 900)
        state, why = WD.check(self.store, stall=420)
        self.assertEqual(state, "stopped", why)

    def test_missing_status_counts_as_dead(self) -> None:
        WD.pid_alive = lambda pid: False
        state, why = WD.check(self.store, stall=420)
        self.assertEqual(state, "dead", why)


class WatchdogBudgetTest(unittest.TestCase):
    def test_hour_limit(self) -> None:
        now = time.time()
        ok, why = WD.budget_ok([now - 60, now - 120, now - 180, now - 240], 4, 12)
        self.assertFalse(ok)
        self.assertIn("1 小时", why)

    def test_day_limit(self) -> None:
        now = time.time()
        attempts = [now - 7200 - i * 600 for i in range(12)]
        ok, why = WD.budget_ok(attempts, 4, 12)
        self.assertFalse(ok)
        self.assertIn("24 小时", why)

    def test_ok_when_within_budget(self) -> None:
        now = time.time()
        ok, why = WD.budget_ok([now - 7200], 4, 12)
        self.assertTrue(ok, why)


if __name__ == "__main__":
    unittest.main()
