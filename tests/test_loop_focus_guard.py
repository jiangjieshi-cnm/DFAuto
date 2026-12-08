"""执行前「游戏必须在最前台」守卫的回归测试.

背景（2026-11-23 夜班准备）：截图走屏幕 DC、点击按窗口客户区换算成屏幕坐标。
窗口不在前台时，OCR 拍到的是别的窗口、点击会打在别人家的窗口上。所以执行前
必须先把游戏切前台；**抢不到就这一轮什么都不点**，而不是硬着头皮点。
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from dfauto import resident as CL  # noqa: E402


class _FakeWin:
    def __init__(self, fg=False, can_raise=True):
        self._fg = fg
        self._can_raise = can_raise
        self.tries = 0

    def is_foreground(self):
        return self._fg

    def foreground(self):
        self.tries += 1
        if self._can_raise:
            self._fg = True
        return self._fg


class EnsureForegroundTest(unittest.TestCase):
    def setUp(self):
        import dfauto.winio as W
        self.W = W
        self._orig = W.find_game_window
        self._log = CL.log
        CL.log = lambda *a, **k: None

    def tearDown(self):
        self.W.find_game_window = self._orig
        CL.log = self._log

    def test_no_window_blocks(self):
        self.W.find_game_window = lambda: None
        self.assertFalse(CL.ensure_foreground(1.0))

    def test_already_foreground_is_fast(self):
        w = _FakeWin(fg=True)
        self.W.find_game_window = lambda: w
        self.assertTrue(CL.ensure_foreground(1.0))
        self.assertEqual(w.tries, 0)          # 已在前台不该多按一次 ALT

    def test_steals_foreground(self):
        w = _FakeWin(fg=False)
        self.W.find_game_window = lambda: w
        self.assertTrue(CL.ensure_foreground(3.0))
        self.assertGreaterEqual(w.tries, 1)

    def test_cannot_steal_blocks(self):
        w = _FakeWin(fg=False, can_raise=False)
        self.W.find_game_window = lambda: w
        self.assertFalse(CL.ensure_foreground(1.2))

    def test_probe_error_does_not_block(self):
        """探测异常不该导致停工（沿用 game_in_foreground 的口径）。"""
        def boom():
            raise RuntimeError("probe failed")
        self.W.find_game_window = boom
        self.assertTrue(CL.ensure_foreground(1.0))


class ExecuteDueGuardTest(unittest.TestCase):
    def setUp(self):
        self._log = CL.log
        CL.log = lambda *a, **k: None
        self._fg = CL.ensure_foreground
        self._sell = CL._sell_one

    def tearDown(self):
        CL.log = self._log
        CL.ensure_foreground = self._fg
        CL._sell_one = self._sell

    def test_not_foreground_skips_all_actions(self):
        called = []
        CL.ensure_foreground = lambda *a, **k: False
        CL._sell_one = lambda *a, **k: called.append("sell") or (True, "x")

        class _Ctx:
            rehearse = False
            cfg = {}

        due = [{"id": "s1", "action": "sell", "params": {"name": "战地医疗箱"}}]
        CL.execute_due(_Ctx(), due)
        self.assertEqual(called, [])          # 一下都没点

    def test_rehearse_bypasses_guard(self):
        called = []
        CL.ensure_foreground = lambda *a, **k: self.fail("演练不该抢前台")
        CL._sell_one = lambda *a, **k: called.append("sell") or (False, "演练未提交")

        class _Sched:
            def mark(self, *a, **k):
                pass

        class _Store:
            def load_schedule(self):
                return _Sched()

            def save_schedule(self, sched):
                pass

        class _Ctx:
            rehearse = True
            cfg = {}
            store = _Store()

        due = [{"id": "s1", "action": "sell", "params": {"name": "战地医疗箱"}}]
        CL.execute_due(_Ctx(), due)
        self.assertEqual(called, ["sell"])


if __name__ == "__main__":
    unittest.main()
