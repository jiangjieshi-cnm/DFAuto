"""主界面「打开调试窗口」入口：不弹真实 GUI、不发输入，只验证启动契约。"""
from __future__ import annotations

import inspect
import os
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.gui import DFAutoApp  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))


class FakeApp:
    def __init__(self) -> None:
        self.logs: list[tuple[str, str]] = []

    def _log(self, msg: str, level: str = "info") -> None:
        self.logs.append((msg, level))


def main() -> int:
    src = inspect.getsource(DFAutoApp._build_log_pane)
    check("日志栏包含调试窗口按钮", "打开调试窗口" in src)
    check("调试窗口按钮绑定入口", "on_open_debug_console" in src)
    check("按钮位于清空之前", src.index("on_open_debug_console") < src.index("on_clear_log"))

    app = FakeApp()
    with mock.patch("dfauto.gui.subprocess.Popen") as popen:
        popen.return_value = mock.Mock()
        DFAutoApp.on_open_debug_console(app)
    check("Popen 被调用一次", popen.call_count == 1)
    args, kwargs = popen.call_args
    cmd = args[0]
    check("启动模块 dfauto.debug_console", cmd[-2:] == ["-m", "dfauto.debug_console"], str(cmd))
    check("使用当前解释器", cmd[0] == sys.executable)
    check("工作目录为项目根", Path(kwargs["cwd"]).resolve() == ROOT.resolve(), str(kwargs.get("cwd")))
    env = kwargs["env"]
    check("PYTHONPATH 含 src", str(ROOT / "src") in env.get("PYTHONPATH", ""))
    check("UTF-8 环境", env.get("PYTHONUTF8") == "1" and env.get("PYTHONIOENCODING") == "utf-8")
    check("不捕获输出到管道", kwargs.get("stdout") is not None and kwargs.get("stderr") is not None)
    check("成功日志", any("已启动只读调试窗口" in m for m, _ in app.logs), str(app.logs))

    frozen = FakeApp()
    with mock.patch.object(sys, "frozen", True, create=True), \
            mock.patch("dfauto.gui.subprocess.Popen") as popen2:
        DFAutoApp.on_open_debug_console(frozen)
    check("EXE 模式不启动源码模块", popen2.call_count == 0)
    check("EXE 模式提示 bat", any("启动DebugConsole.bat" in m for m, _ in frozen.logs), str(frozen.logs))

    failed = [c for c in CHECKS if not c[1]]
    print(f"[test_gui_debug_entry] {len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
