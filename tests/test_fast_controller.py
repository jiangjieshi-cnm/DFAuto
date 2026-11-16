"""FastAgentController 离线单测（阶段 1）.

全部基于 FakeBus + 临时截图文件 + 注入 window_probe，不触碰真实 Agent/游戏/桌面。
覆盖：capture 客户区裁剪、失败传播、click 像素换算、key/wheel 参数、foreground、
health（agent 存活/窗口状态）、metrics、协议一致性、错误记录。

用法: python tests/test_fast_controller.py
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.controller import Controller, ControllerError, FakeBus  # noqa: E402
from dfauto.controller.fast import FastAgentController  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if (detail and not ok) else ""))


def make_controller(tmp: Path, *, rect=(10, 20, 110, 80), shape=(200, 200),
                    status_game=True, screen_ok=True, probe=None, tag="fast"):
    bus = FakeBus()
    full = np.zeros((shape[0], shape[1], 3), dtype=np.uint8)
    full[:] = (11, 22, 33)  # BGR 标记色，便于断言裁剪后的像素
    full[20, 10] = (1, 2, 3)

    def _screen_cap(rec):
        out = Path(rec["args"]["path"])
        out.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(out), full)
        return {"ok": True, "shot": str(out)}

    if screen_ok:
        bus.respond("screen_cap", responder=_screen_cap)
    else:
        bus.respond("screen_cap", {"ok": False, "error": "shot failed"})
    bus.respond("status", {"ok": True, "game": {"client": list(rect), "foreground": True} if status_game else None})
    bus.respond("screen_click", {"ok": True, "clicked": [0, 0]})
    bus.respond("key", {"ok": True})
    bus.respond("wheel", {"ok": True})
    bus.respond("cap", {"ok": True, "shot": ""})
    default_probe = lambda: {"alive": True, "foreground": True, "client": list(rect)}  # noqa: E731
    ctl = FastAgentController(bus, tag=tag, window_probe=probe or default_probe,
                              capture_path=tmp / "cap.png")
    return bus, ctl


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        bus, ctl = make_controller(tmp)

        # ---------------- 协议
        check("FastAgentController 实现 Controller 协议", isinstance(ctl, Controller))
        check("health 是只读的（调用前无命令）", len(bus.commands) == 0)

        # ---------------- capture
        img = ctl.capture()
        check("capture 返回客户区裁剪尺寸", img.shape == (60, 100, 3), str(img.shape))
        check("capture 像素来自客户区左上", tuple(int(v) for v in img[0, 0]) == (1, 2, 3), str(img[0, 0]))
        check("capture 记录截图路径", bool(ctl.last_shot and Path(ctl.last_shot).exists()), str(ctl.last_shot))
        n_before = len(bus.commands)
        ctl.capture()
        cmds = [c["cmd"] for c in bus.commands[n_before:]]
        check("rect 缓存后 capture 只发 screen_cap", cmds == ["screen_cap"], str(cmds))
        check("capture 计数", ctl.metrics()["captures"] == 2, str(ctl.metrics()))

        # ---------------- click 坐标换算
        ctl.click(0.5, 0.5, wait=0.0)
        rec = [c for c in bus.commands if c["cmd"] == "screen_click"][-1]
        check("click 归一化→像素换算", rec["args"]["x"] == 60 and rec["args"]["y"] == 50, str(rec["args"]))
        check("click 传递 wait/human", rec["args"]["wait"] == 0.0 and rec["args"]["human"] is False)
        ctl.click(0.0, 1.0, wait=0.0)
        rec = [c for c in bus.commands if c["cmd"] == "screen_click"][-1]
        check("click 边界坐标换算", rec["args"]["x"] == 10 and rec["args"]["y"] == 80, str(rec["args"]))

        # ---------------- key / wheel
        ctl.key("esc", wait=0.0)
        rec = [c for c in bus.commands if c["cmd"] == "key"][-1]
        check("key 命令参数", rec["args"] == {"key": "esc", "tag": "fast_key", "wait": 0.0}, str(rec["args"]))
        ctl.wheel(-3, at=None, wait=0.0)
        rec = [c for c in bus.commands if c["cmd"] == "wheel"][-1]
        check("wheel 命令参数（at=None）", rec["args"] == {"n": -3, "at": None, "tag": "fast_wheel", "wait": 0.0},
              str(rec["args"]))
        ctl.wheel(2, (0.3, 0.4), wait=0.0)
        rec = [c for c in bus.commands if c["cmd"] == "wheel"][-1]
        check("wheel 传递归一化位置", rec["args"]["at"] == (0.3, 0.4), str(rec["args"]["at"]))

        # ---------------- foreground
        n_before = len(bus.commands)
        check("foreground 窗口已在前台=True", ctl.foreground() is True)
        check("foreground 已在前台时不发命令", len(bus.commands) == n_before,
              str([c["cmd"] for c in bus.commands[n_before:]]))
        bus2, ctl2 = make_controller(tmp / "fg", probe=lambda: None)
        check("foreground 回退 agent cap+status", ctl2.foreground() is True)
        names = [c["cmd"] for c in bus2.commands]
        check("foreground 回退命令顺序", names == ["cap", "status"], str(names))

        # ---------------- health
        h = ctl.health()
        check("health agent_alive=True + 窗口存在 → ok", h["agent_alive"] is True and h["window_ok"] is True
              and h["ok"] is True, str(h))
        check("health 字段齐全", {"backend", "ok", "agent_alive", "window_ok", "foreground", "last_error"} <= set(h))
        bus.set_agent_alive(False)
        h2 = ctl.health()
        check("health agent 断连 → ok=False", h2["agent_alive"] is False and h2["ok"] is False, str(h2))
        bus.set_agent_alive(True)
        _bus3, ctl3 = make_controller(tmp / "nowin", probe=lambda: None)
        h3 = ctl3.health()
        check("health 窗口不可用 → window_ok=False", h3["window_ok"] is False and h3["foreground"] is False, str(h3))

        # ---------------- 失败传播 / 错误记录
        _bus4, ctl4 = make_controller(tmp / "failcap", screen_ok=False)
        try:
            ctl4.capture()
            check("capture 失败抛 ControllerError", False, "未抛异常")
        except ControllerError as exc:
            check("capture 失败抛 ControllerError", "shot failed" in str(exc), str(exc))
        check("capture 失败记入 last_error", "shot failed" in str(ctl4.last_error), str(ctl4.last_error))
        _bus5, ctl5 = make_controller(tmp / "norect", status_game=False)
        try:
            ctl5.capture()
            check("无客户区时 capture 抛 ControllerError", False, "未抛异常")
        except ControllerError as exc:
            check("无客户区时 capture 抛 ControllerError", "客户区" in str(exc), str(exc))
        try:
            ctl5.click(0.5, 0.5, wait=0.0)
            check("无客户区时 click 抛 ControllerError", False, "未抛异常")
        except ControllerError:
            check("无客户区时 click 抛 ControllerError", True)

        # ---------------- metrics
        m = ctl.metrics()
        check("metrics 计数字段", m["clicks"] >= 2 and m["keys"] == 1 and m["wheels"] == 2,
              str({k: m[k] for k in ("clicks", "keys", "wheels")}))
        check("metrics 平均耗时与后端", "avg_ms" in m and m["backend"] == "fast_agent")

    failed = [c for c in CHECKS if not c[1]]
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    if failed:
        print("FAILED:", [c[0] for c in failed])
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
