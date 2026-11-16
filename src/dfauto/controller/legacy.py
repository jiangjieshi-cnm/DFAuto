# -*- coding: utf-8 -*-
"""LegacySessionController：把旧 `session.GameSession`（winio 直连）适配为 Controller（阶段 1）。

目的：旧 GUI / 旧 flows 继续直接使用 `GameSession`（阶段 1 不改它们），
新代码可以通过 Controller 协议驱动同一套旧执行路径，逐步迁移而不重写。

映射（与 Controller 协议语义对齐）：
  capture()      <- session.shot().img（BGR，客户区）
  click(nx,ny)   <- session.click_norm(nx,ny)（含旧栈的限频/抖动/前台/干跑逻辑）
  key(name)      <- session.press(name)
  wheel(n,at)    <- session.scroll(n, at)
  foreground()   <- session.win.foreground()/is_foreground()（必要时 ensure_window）
  health()       <- 窗口存活/前台/干跑状态（旧栈无 Agent 概念，agent_alive=None）
  metrics()      <- 本适配器调用计数（旧栈自身的行为不变）

错误语义（ADR-0003）：
  * capture 失败统一抛 ControllerError（其他后端一致）；
  * click/key/wheel 的 SessionError 原样透传（与旧 flows 的异常处理约定一致），
    同时记入 last_error/metrics.errors。
"""
from __future__ import annotations

import time
from typing import Any

import numpy as np

from .base import ControllerError

__all__ = ["LegacySessionController"]


class LegacySessionController:
    """旧 GameSession 的 Controller 适配器（不修改旧栈代码）。"""

    def __init__(self, session: Any = None, *, cfg: dict | None = None,
                 win: Any = None, dry_run: bool | None = None) -> None:
        if session is None:
            from ..session import GameSession  # 延迟导入：测试可注入假 session，避免依赖桌面窗口

            session = GameSession(cfg, win=win, dry_run=dry_run)
        self.session = session
        self.last_error: str | None = None
        self._counts = {"captures": 0, "clicks": 0, "keys": 0, "wheels": 0, "errors": 0}
        self._times: dict[str, list[float]] = {}

    # ---------------------------------------------------------------- 内部
    def _record(self, op: str, t0: float) -> None:
        self._times.setdefault(op, []).append((time.time() - t0) * 1000)

    def _fail(self, msg: str) -> None:
        self.last_error = msg
        self._counts["errors"] += 1

    def _window(self):
        win = getattr(self.session, "win", None)
        if win is None:
            try:
                if self.session.ensure_window():
                    win = getattr(self.session, "win", None)
            except Exception:  # noqa: BLE001
                win = None
        return win

    # ---------------------------------------------------------------- Controller 协议
    def capture(self) -> np.ndarray:
        t0 = time.time()
        try:
            frame = self.session.shot()
            img = getattr(frame, "img", frame)
            if not isinstance(img, np.ndarray) or img.size == 0:
                raise ValueError("session.shot() 未返回有效图像")
        except Exception as exc:  # noqa: BLE001
            self._record("capture", t0)
            self._counts["captures"] += 1
            self._fail(f"capture 失败: {exc}")
            raise ControllerError(f"capture 失败: {exc}") from exc
        self._record("capture", t0)
        self._counts["captures"] += 1
        return img

    def click(self, nx: float, ny: float, *, wait: float = 0.0) -> None:
        t0 = time.time()
        try:
            self.session.click_norm(float(nx), float(ny))
        except Exception as exc:  # noqa: BLE001
            self._record("click", t0)
            self._counts["clicks"] += 1
            self._fail(f"click 失败: {exc}")
            raise
        self._record("click", t0)
        self._counts["clicks"] += 1
        if wait:
            time.sleep(wait)

    def key(self, name: str, *, wait: float = 0.0) -> None:
        t0 = time.time()
        try:
            self.session.press(str(name))
        except Exception as exc:  # noqa: BLE001
            self._record("key", t0)
            self._counts["keys"] += 1
            self._fail(f"key 失败: {exc}")
            raise
        self._record("key", t0)
        self._counts["keys"] += 1
        if wait:
            time.sleep(wait)

    def wheel(self, notches: int, at: tuple[float, float] | None = None, *,
              wait: float = 0.0) -> None:
        t0 = time.time()
        try:
            self.session.scroll(int(notches), at)
        except Exception as exc:  # noqa: BLE001
            self._record("wheel", t0)
            self._counts["wheels"] += 1
            self._fail(f"wheel 失败: {exc}")
            raise
        self._record("wheel", t0)
        self._counts["wheels"] += 1
        if wait:
            time.sleep(wait)

    def foreground(self) -> bool:
        win = self._window()
        if win is None:
            return False
        try:
            if win.is_foreground():
                return True
            win.foreground()
            time.sleep(0.2)
            return bool(win.is_foreground())
        except Exception:  # noqa: BLE001
            return False

    def health(self) -> dict[str, Any]:
        """旧栈健康状态：窗口存活/前台/干跑；旧栈无 Agent，agent_alive=None。"""
        win = self._window()
        window_alive = False
        foreground = False
        if win is not None:
            try:
                window_alive = bool(win.is_alive())
                foreground = bool(win.is_foreground()) if window_alive else False
            except Exception:  # noqa: BLE001
                window_alive, foreground = False, False
        return {
            "backend": "legacy_session",
            "ok": bool(window_alive),
            "agent_alive": None,
            "session_alive": self.session is not None,
            "dry_run": bool(getattr(self.session, "dry_run", False)),
            "window_ok": window_alive,
            "window": None if win is None else {
                "alive": window_alive, "foreground": foreground,
                "hwnd": getattr(win, "hwnd", None),
            },
            "foreground": foreground,
            "last_error": self.last_error,
        }

    def metrics(self) -> dict[str, Any]:
        avg: dict[str, float] = {}
        for op, xs in self._times.items():
            avg[op] = round(sum(xs) / len(xs), 1) if xs else 0.0
        out = dict(self._counts)
        out.update({"backend": "legacy_session", "avg_ms": avg,
                    "calls": sum(len(v) for v in self._times.values()),
                    "last_error": self.last_error})
        return out
