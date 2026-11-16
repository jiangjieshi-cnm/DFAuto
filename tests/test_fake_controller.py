"""Controller 协议 / Fake 替身离线单测（M1 建立，阶段 1 更新导出边界）.

覆盖：FakeController 的 capture/click/key/wheel/foreground/health/metrics、
空帧错误、协议 isinstance、FakeBus 响应与记录、__init__ 导出（阶段 1 起
FastAgentController / LegacySessionController 已实现，必须导出）。

用法: python tests/test_fake_controller.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import dfauto.controller as controller  # noqa: E402
from dfauto.controller import Controller, ControllerError, FakeBus, FakeController  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if (detail and not ok) else ""))


def test_protocol() -> None:
    fc = FakeController()
    check("FakeController 实现 Controller 协议", isinstance(fc, Controller))
    check("FakeController 具备全部协议方法",
          all(callable(getattr(fc, m, None)) for m in
              ("capture", "click", "key", "wheel", "foreground", "health", "metrics")))


def test_capture() -> None:
    f0 = np.zeros((4, 6, 3), dtype=np.uint8)
    f1 = np.full((4, 6, 3), 255, dtype=np.uint8)
    fc = FakeController([f0, f1])
    a = fc.capture()
    b = fc.capture()
    c = fc.capture()
    check("capture 依次返回预设帧", a is f0 and b is f1)
    check("capture 帧耗尽后复用最后一帧", c is f1)
    check("capture 统计次数", fc.metrics().get("captures") == 3, str(fc.metrics()))
    try:
        FakeController().capture()
        check("无帧 capture 抛 ControllerError", False, "未抛异常")
    except ControllerError:
        check("无帧 capture 抛 ControllerError", True)


def test_actions() -> None:
    fc = FakeController()
    fc.click(0.5, 0.25, wait=0.3)
    fc.key("esc", wait=0.1)
    fc.wheel(-3, at=(0.2, 0.6))
    acts = fc.actions
    check("click 记录坐标/wait", acts[0] == {"type": "click", "x": 0.5, "y": 0.25, "wait": 0.3}, str(acts[0]))
    check("key 记录名称", acts[1] == {"type": "key", "name": "esc", "wait": 0.1}, str(acts[1]))
    check("wheel 记录刻度/位置", acts[2] == {"type": "wheel", "notches": -3, "at": (0.2, 0.6)}, str(acts[2]))
    check("metrics 动作计数", fc.metrics().get("actions") == 3, str(fc.metrics()))
    fc.reset_actions()
    check("reset_actions 清空", fc.actions == [])


def test_foreground_health() -> None:
    fc = FakeController(foreground=False, health={"ok": False, "why": "test"})
    check("foreground 可配置 False", fc.foreground() is False)
    fc.set_foreground(True)
    check("foreground 可配置 True", fc.foreground() is True)
    h = fc.health()
    check("health 返回配置内容", h.get("why") == "test", str(h))
    h["ok"] = True
    check("health 返回副本", fc.health().get("ok") is False)


def test_fake_bus() -> None:
    fb = FakeBus()
    check("FakeBus 默认在线", fb.agent_alive() is True)
    fb.set_agent_alive(False)
    check("FakeBus 可设离线", fb.agent_alive() is False)
    fb.set_agent_alive(True)
    check("FakeBus next_id 递增", (fb.next_id(), fb.next_id()) == (1, 2))
    fb.respond("cap", {"ok": True, "shot": "x.png"})
    res = fb.send("cap", {"tag": "t"}, timeout=1.0)
    check("FakeBus 返回注册响应", res.get("ok") is True and res.get("shot") == "x.png", str(res))
    check("FakeBus 记录命令", fb.commands and fb.commands[-1]["cmd"] == "cap"
          and fb.commands[-1]["args"] == {"tag": "t"}, str(fb.commands[-1:]))
    check("FakeBus 结果带 id", int(res.get("id", -1)) == fb.commands[-1]["id"], str(res))
    miss = fb.send("unknown", {}, timeout=1.0)
    check("FakeBus 未注册命令返回 ok=False", miss.get("ok") is False)


def test_exports() -> None:
    check("导出 ControllerError", hasattr(controller, "ControllerError"))
    check("导出 FakeBus/FakeController", hasattr(controller, "FakeBus") and hasattr(controller, "FakeController"))
    check("导出 FastAgentController（阶段 1 已实现）", hasattr(controller, "FastAgentController"))
    check("导出 LegacySessionController（阶段 1 已实现）", hasattr(controller, "LegacySessionController"))
    check("__all__ 含已实现后端",
          "FastAgentController" in controller.__all__ and "LegacySessionController" in controller.__all__)


def main() -> int:
    test_protocol()
    test_capture()
    test_actions()
    test_foreground_health()
    test_fake_bus()
    test_exports()
    failed = [c for c in CHECKS if not c[1]]
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    if failed:
        print("FAILED:", [c[0] for c in failed])
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
