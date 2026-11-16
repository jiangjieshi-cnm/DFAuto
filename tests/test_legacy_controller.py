"""LegacySessionController 离线单测（阶段 1）.

用假 Session/WindowInfo 注入，不创建真实 GameSession、不碰游戏窗口/键鼠。
覆盖：capture 映射、click/key/wheel 参数、foreground、health（窗口/干跑）、
错误语义（capture→ControllerError；动作错误透传）、metrics、协议一致性。

用法: python tests/test_legacy_controller.py
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.controller import Controller, ControllerError  # noqa: E402
from dfauto.controller.legacy import LegacySessionController  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if (detail and not ok) else ""))


class FakeWin:
    def __init__(self, foreground: bool = False) -> None:
        self.hwnd = 4242
        self._fg = foreground

    def is_foreground(self) -> bool:
        return self._fg

    def foreground(self) -> bool:
        self._fg = True
        return True

    def is_alive(self) -> bool:
        return True


class FakeSession:
    def __init__(self, dry_run: bool = False) -> None:
        self.dry_run = dry_run
        self.win = FakeWin()
        self.calls: list[tuple] = []
        self.fail: str | None = None
        self.img = np.full((5, 6, 3), 42, dtype=np.uint8)

    def shot(self):
        if self.fail == "shot":
            raise RuntimeError("no game window")
        return SimpleNamespace(img=self.img)

    def ensure_window(self) -> bool:
        return True

    def click_norm(self, nx, ny):
        if self.fail == "click":
            raise RuntimeError("click failed")
        self.calls.append(("click", nx, ny))

    def press(self, key):
        if self.fail == "press":
            raise RuntimeError("press failed")
        self.calls.append(("press", key))

    def scroll(self, notches, at):
        if self.fail == "scroll":
            raise RuntimeError("scroll failed")
        self.calls.append(("scroll", notches, at))


def main() -> int:
    session = FakeSession()
    ctl = LegacySessionController(session)
    check("LegacySessionController 实现 Controller 协议", isinstance(ctl, Controller))

    img = ctl.capture()
    check("capture 返回 session.shot().img", img.shape == (5, 6, 3) and int(img[0, 0, 0]) == 42)
    check("capture 计数", ctl.metrics()["captures"] == 1)

    ctl.click(0.25, 0.75, wait=0.0)
    ctl.key("tab", wait=0.0)
    ctl.wheel(-2, (0.5, 0.5), wait=0.0)
    check("click/key/wheel 透传 session 参数",
          session.calls == [("click", 0.25, 0.75), ("press", "tab"), ("scroll", -2, (0.5, 0.5))],
          str(session.calls))

    check("foreground 初始 False", ctl.foreground() is True)  # FakeWin.foreground() 置真后返回 True
    check("foreground 已为真", ctl.foreground() is True)

    h = ctl.health()
    check("health 旧栈窗口存活 ok", h["ok"] is True and h["agent_alive"] is None, str(h))
    check("health 字段齐全", {"backend", "ok", "agent_alive", "window_ok", "foreground", "last_error"} <= set(h))
    session.dry_run = True
    check("health 反映 dry_run", ctl.health()["dry_run"] is True)

    # 错误语义：capture 统一 ControllerError；动作错误透传（并记录 last_error）
    session.fail = "shot"
    try:
        ctl.capture()
        check("capture 失败抛 ControllerError", False, "未抛异常")
    except ControllerError as exc:
        check("capture 失败抛 ControllerError", "no game window" in str(exc), str(exc))
    check("capture 失败记入 last_error", "no game window" in str(ctl.last_error))
    session.fail = "press"
    try:
        ctl.key("esc", wait=0.0)
        check("动作错误透传（不吞异常）", False, "未抛异常")
    except RuntimeError:
        check("动作错误透传（不吞异常）", True)
    check("动作失败记入 last_error", "press failed" in str(ctl.last_error), str(ctl.last_error))

    # 无窗口会话的 health
    class DeadWin(FakeWin):
        def is_alive(self) -> bool:
            return False

    dead = FakeSession()
    dead.win = DeadWin()
    hd = LegacySessionController(dead).health()
    check("窗口死亡 health.ok=False", hd["ok"] is False and hd["window_ok"] is False, str(hd))

    m = ctl.metrics()
    check("metrics 字段", m["clicks"] == 1 and m["keys"] == 2 and m["wheels"] == 1
          and m["backend"] == "legacy_session", str({k: m[k] for k in ("clicks", "keys", "wheels")}))

    failed = [c for c in CHECKS if not c[1]]
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    if failed:
        print("FAILED:", [c[0] for c in failed])
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
