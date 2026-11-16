# -*- coding: utf-8 -*-
"""离线测试替身：FakeBus + FakeController。

只依赖标准库 + numpy，不读写真实 `_shots/live_bus`、不触碰游戏、不启动 agent。

FakeBus 与 BusClient 保持同形接口（send/next_id/agent_alive），
供 controller/bus 的调用方在测试中替换；FakeController 实现 base.Controller 协议。
"""
from __future__ import annotations

import time
from typing import Any, Callable

import numpy as np

from .base import ControllerError

__all__ = ["FakeBus", "FakeController"]


class FakeBus:
    """内存版总线：记录命令，按注册的响应返回结果。"""

    def __init__(self) -> None:
        self.commands: list[dict[str, Any]] = []
        self._responses: list[tuple[str, Callable[[dict], dict]]] = []
        self._alive = True
        self._next = 1

    # ------------------------------------------------------------ 配置
    def agent_alive(self) -> bool:
        return self._alive

    def set_agent_alive(self, alive: bool) -> None:
        self._alive = bool(alive)

    def respond(self, cmd: str, result: dict | None = None, *, delay: float = 0.0,
                responder: Callable[[dict], dict] | None = None) -> "FakeBus":
        """注册对某命令的响应（可链式）。

        result 为 dict 时原样返回；responder 为可调用对象时按其返回值返回
        （用于需要按记录生成结果的场景，例如把截图文件路径回填给调用方）。
        两者都为 None 时返回 {"ok": True, "cmd": cmd}。
        """
        if responder is not None:
            fn: Callable[[dict], dict] = responder
        else:
            payload = dict(result) if result is not None else {"ok": True, "cmd": cmd}

            def fn(_rec: dict) -> dict:
                return dict(payload)

        def _respond(rec: dict) -> dict:
            if delay:
                time.sleep(delay)
            return dict(fn(rec))

        self._responses.append((cmd, _respond))
        return self

    # ------------------------------------------------------------ 兼容 BusClient 接口
    def next_id(self) -> int:
        rid = self._next
        self._next += 1
        return rid

    def send(self, cmd: str, args: dict, timeout: float = 90.0) -> dict:
        rec = {"id": self.next_id(), "ts": time.time(), "cmd": cmd, "args": args}
        self.commands.append(rec)
        for name, responder in self._responses:
            if name == cmd:
                res = responder(rec)
                res.setdefault("id", rec["id"])
                return res
        return {"ok": False, "error": f"FakeBus 未注册命令响应: {cmd}"}


class FakeController:
    """内存版 Controller：预设帧队列 + 动作记录，不产生任何真实输入。"""

    def __init__(
        self,
        frames: list[np.ndarray] | None = None,
        *,
        foreground: bool = True,
        health: dict | None = None,
    ) -> None:
        self.frames = list(frames or [])
        self.actions: list[dict[str, Any]] = []
        self._foreground = bool(foreground)
        self._health = dict(health or {"ok": True, "source": "FakeController"})
        self._capture_count = 0
        self._errors: list[str] = []

    # ------------------------------------------------------------ 配置
    def set_foreground(self, value: bool) -> None:
        self._foreground = bool(value)

    def push_frame(self, frame: np.ndarray) -> None:
        self.frames.append(frame)

    # ------------------------------------------------------------ Controller 协议
    def capture(self) -> np.ndarray:
        self._capture_count += 1
        if not self.frames:
            self._errors.append("capture: 无可用帧")
            raise ControllerError("FakeController 没有可用的测试帧")
        return self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]

    def click(self, nx: float, ny: float, *, wait: float = 0.0) -> None:
        self.actions.append({"type": "click", "x": float(nx), "y": float(ny), "wait": float(wait)})

    def key(self, name: str, *, wait: float = 0.0) -> None:
        self.actions.append({"type": "key", "name": str(name), "wait": float(wait)})

    def wheel(self, notches: int, at: tuple[float, float] | None = None) -> None:
        self.actions.append({"type": "wheel", "notches": int(notches), "at": at})

    def foreground(self) -> bool:
        return self._foreground

    def health(self) -> dict[str, Any]:
        out = {"backend": "fake", "ok": True, "agent_alive": None,
               "window_ok": True, "foreground": self._foreground, "last_error": None}
        out.update(self._health)
        return out

    def metrics(self) -> dict[str, Any]:
        counts = {"click": 0, "key": 0, "wheel": 0}
        for a in self.actions:
            if a.get("type") in counts:
                counts[a["type"]] += 1
        return {
            "backend": "fake",
            "captures": self._capture_count,
            "actions": len(self.actions),
            "clicks": counts["click"],
            "keys": counts["key"],
            "wheels": counts["wheel"],
            "errors": len(self._errors),
        }

    # ------------------------------------------------------------ 测试辅助
    def reset_actions(self) -> None:
        self.actions.clear()
