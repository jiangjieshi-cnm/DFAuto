# -*- coding: utf-8 -*-
"""GUI「常驻循环」按钮与 :mod:`dfauto.resident` 的接线（2026-11-23 新增）.

用户的要求是：**在客户端里填数据，点一下就一直跑，点停止才停**。所以这里守三件事：

1. 循环本体只有一份（``dfauto.resident``），命令行与 GUI 都指向它；
2. GUI 侧有开启/停止/收尾三个入口，且 F9 与循环互斥；
3. ``_stop`` 是模块级 Event，GUI 停止时 set、启动前 clear（漏了 clear 会一进循环就退出）。
"""
from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from dfauto import resident as RS  # noqa: E402


class TestResidentStopControl(unittest.TestCase):
    def tearDown(self) -> None:
        RS.clear_stop()

    def test_start_clean(self) -> None:
        RS.clear_stop()
        self.assertFalse(RS.stop_requested())

    def test_request_stop_visible(self) -> None:
        RS.clear_stop()
        RS.request_stop()
        self.assertTrue(RS.stop_requested())

    def test_clear_stop_resets(self) -> None:
        RS.request_stop()
        RS.clear_stop()
        self.assertFalse(RS.stop_requested())

    def test_stop_is_cross_thread(self) -> None:
        """GUI 的停止按钮在主线程 set，循环在后台线程 wait —— 必须能唤醒。"""
        RS.clear_stop()
        woke = threading.Event()

        def waiter() -> None:
            while not RS.stop_requested():
                if RS._stop.wait(0.05):      # noqa: SLF001 - 就是要测这个 Event
                    break
            woke.set()

        t = threading.Thread(target=waiter, daemon=True)
        t.start()
        RS.request_stop()
        self.assertTrue(woke.wait(3.0), "停止信号没有唤醒后台线程")
        t.join(timeout=2)

    def test_log_sink_receives_lines(self) -> None:
        got: list[tuple[str, str]] = []
        RS.set_log_sink(lambda msg, level: got.append((msg, level)))
        try:
            RS.log("面板测试", "ok")
        finally:
            RS.set_log_sink(None)
        self.assertTrue(any("面板测试" in m for m, _ in got), got)

    def test_log_sink_error_does_not_kill_loop(self) -> None:
        def boom(msg: str, level: str) -> None:
            raise RuntimeError("GUI 已关闭")

        RS.set_log_sink(boom)
        try:
            RS.log("不该抛出", "info")     # 回调异常必须被吞掉，否则整个循环崩
        finally:
            RS.set_log_sink(None)


class TestGuiWiring(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from dfauto.gui import DFAutoApp
        cls.app = DFAutoApp

    def test_loop_entries_exist(self) -> None:
        for name in ("on_toggle_loop", "_start_loop", "_stop_loop", "_on_loop_stopped"):
            self.assertTrue(callable(getattr(self.app, name, None)), name)

    def test_loop_stopped_event_registered(self) -> None:
        import inspect
        src = inspect.getsource(self.app._handle_event)
        self.assertIn('"loop_stopped"', src)

    def test_f9_refuses_while_loop_runs(self) -> None:
        import inspect
        src = inspect.getsource(self.app.on_start_automation)
        self.assertIn("_loop_running", src)

    def test_stop_button_also_stops_loop(self) -> None:
        import inspect
        src = inspect.getsource(self.app.on_stop_automation)
        self.assertIn("_stop_loop", src)

    def test_loop_uses_resident_module(self) -> None:
        import inspect
        src = inspect.getsource(self.app._start_loop)
        self.assertIn("resident", src)
        self.assertIn("clear_stop", src)     # 不 clear 就会一进循环立刻退出
        self.assertIn("set_log_sink", src)


class TestEntryParity(unittest.TestCase):
    def test_cli_shell_delegates_to_resident(self) -> None:
        """tools/custom_loop.py 必须是薄壳：只解析参数，循环在 resident 里。"""
        src = (ROOT / "tools" / "custom_loop.py").read_text(encoding="utf-8")
        self.assertIn("from dfauto.resident import main", src)
        self.assertNotIn("def execute_due", src, "循环逻辑不该留在命令行薄壳里")


if __name__ == "__main__":
    unittest.main()
