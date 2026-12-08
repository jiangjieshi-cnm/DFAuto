# -*- coding: utf-8 -*-
"""单实例锁与提交幂等日志的离线测试（不碰游戏）."""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.duty import _atomic_write  # noqa: E402
from dfauto.loop_lock import CommitLog, OwnerLock  # noqa: E402


class TestOwnerLock(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.lock = OwnerLock(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _fake_holder(self, owner: str, pid: int, age: float = 0.0) -> None:
        now = time.time() - age
        _atomic_write(self.lock.path, {"owner": owner, "pid": pid, "since": now,
                                       "updated_at": now, "note": ""})

    def test_acquire_when_free(self) -> None:
        ok, why = self.lock.acquire("loop")
        self.assertTrue(ok)
        self.assertEqual(why, "acquired")
        h = self.lock.holder()
        self.assertEqual(h.owner, "loop")
        self.assertEqual(h.pid, os.getpid())

    def test_reentrant_same_owner(self) -> None:
        self.lock.acquire("loop")
        ok, why = self.lock.acquire("loop")
        self.assertTrue(ok)
        self.assertEqual(why, "reentrant")

    def test_other_owner_live_blocks(self) -> None:
        # 同 pid 但 owner 不同：视为别的"角色"占着（模拟 GUI 在跑）
        self._fake_holder("gui", os.getpid())
        ok, why = self.lock.acquire("loop", wait=0.1)
        self.assertFalse(ok)
        self.assertIn("gui", why)

    def test_takeover_dead_pid(self) -> None:
        self._fake_holder("gui", 999_999_999)
        ok, why = self.lock.acquire("loop")
        self.assertTrue(ok)
        self.assertEqual(why, "took_over_from:gui")
        self.assertIn("接管自", self.lock.holder().note)

    def test_takeover_stale_heartbeat(self) -> None:
        self._fake_holder("loop", os.getpid(), age=600)
        ok, why = self.lock.acquire("other")
        self.assertTrue(ok)
        self.assertEqual(why, "took_over_from:loop")

    def test_release_only_own(self) -> None:
        self._fake_holder("gui", 999_999_999)
        self.lock.release()
        self.assertIsNotNone(self.lock.holder(), "不能删掉别人持有的锁")

    def test_beat_ignored_when_not_holder(self) -> None:
        self._fake_holder("gui", 999_999_999)
        before = self.lock.holder().updated_at
        self.lock.beat("loop")
        self.assertEqual(self.lock.holder().updated_at, before)


class TestCommitLog(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.clog = CommitLog(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_key_stable_regardless_of_order(self) -> None:
        a = CommitLog.key_of("buy", name="原木木板", qty=1)
        b = CommitLog.key_of("buy", qty=1, name="原木木板")
        self.assertEqual(a, b)
        self.assertNotEqual(a, CommitLog.key_of("buy", name="原木木板", qty=2))

    def test_begin_then_done_blocks_duplicate(self) -> None:
        op, why = self.clog.begin("buy", "k1", {"name": "x"})
        self.assertIsNotNone(op)
        self.assertEqual(why, "begun")
        self.clog.finish(op.op_id, "done", "ok")
        again, why2 = self.clog.begin("buy", "k1")
        self.assertIsNone(again)
        self.assertEqual(why2, "duplicate")

    def test_failed_allows_retry(self) -> None:
        op, _ = self.clog.begin("buy", "k2")
        self.clog.finish(op.op_id, "failed", "网络")
        again, why = self.clog.begin("buy", "k2")
        self.assertIsNotNone(again, why)

    def test_unknown_blocks_replay(self) -> None:
        op, _ = self.clog.begin("sell", "k3")
        self.clog.finish(op.op_id, "unknown", "断电")
        again, why = self.clog.begin("sell", "k3")
        self.assertIsNone(again)
        self.assertEqual(why, "unknown")

    def test_busy_when_other_live_process(self) -> None:
        # 用"父进程 pid"当另一个活着的提交者（比真起子进程稳，沙箱里起进程会被拦）
        from dfauto.duty import pid_alive
        from dfauto.loop_lock import Commit
        ppid = os.getppid()
        if not ppid or not pid_alive(ppid):
            self.skipTest("拿不到存活的父进程 pid")
        self.clog.save([Commit(op_id="opX", action="buy", key="k4", state="doing",
                               pid=ppid, created_at=time.time(),
                               updated_at=time.time())])
        op, why = self.clog.begin("buy", "k4")
        self.assertIsNone(op)
        self.assertEqual(why, "busy")

    def test_migrate_stale_doing(self) -> None:
        from dfauto.loop_lock import Commit
        self.clog.save([Commit(op_id="opY", action="buy", key="k5", state="doing",
                               pid=999_999_999, created_at=time.time(),
                               updated_at=time.time())])
        moved = self.clog.migrate_stale()
        self.assertEqual(len(moved), 1)
        self.assertEqual(self.clog.unknown()[0].key, "k5")

    def test_resolve_unknown(self) -> None:
        op, _ = self.clog.begin("craft", "k6")
        self.clog.finish(op.op_id, "unknown", "重启")
        self.clog.resolve(op.op_id, "done", "对账确认已开工")
        self.assertEqual(self.clog.begin("craft", "k6")[1], "duplicate")

    def test_prune_keeps_unknown(self) -> None:
        from dfauto.loop_lock import Commit
        old = time.time() - 30 * 86400
        self.clog.save([
            Commit(op_id="op1", action="buy", key="a", state="done", created_at=old),
            Commit(op_id="op2", action="buy", key="b", state="unknown", created_at=old),
        ])
        self.clog.prune()
        keys = [c.key for c in self.clog.load()]
        self.assertEqual(keys, ["b"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
