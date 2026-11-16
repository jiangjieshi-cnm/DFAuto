# -*- coding: utf-8 -*-
"""FastAgentController：走提权 Agent（文件总线）的 Controller 实现（阶段 1 正式实现）。

职责边界（L0 执行层）：
  * 截图：`screen_cap` 整屏 PNG → 本地按游戏客户区裁剪 → BGR ndarray；
  * 点击：归一化坐标 → 客户区像素 → `screen_click`（不触发 Agent 内部 OCR）；
  * 按键/滚轮：`key` / `wheel` 命令（不触发 Agent 内部 OCR 的路径）；
  * 前台：本地 winio 尝试置前 → 失败回退 Agent `cap` 强制前台 → 用 `status` 复核；
  * 健康：只读 `agent_state.json` + 本地窗口枚举，**不发送命令**（无副作用）；
  * 度量：调用次数/耗时/最近错误。

与旧 `FastAgentIO` 的兼容约定（行为不变，见 ADR-0002）：
  * `click/key/wheel` 的命令、参数、超时与旧 `fastio.py` 完全一致；
  * 动作类命令失败时**不抛异常**（与旧 fastio 的静默行为一致），错误记入
    `last_error`/metrics，由 `health()` 暴露；`capture()` 失败抛 `ControllerError`
    （兼容层 `FastAgentIO.shot()` 捕获后返回 None，保持旧返回语义）；
  * `wait` 语义：动作完成后保证至少等待 `wait` 秒（Agent 侧命令自带等待时，
    两者叠加，与旧 fastio 行为一致）。
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable

import cv2

from .base import ControllerError
from .bus import DEFAULT_ROOT, BusClient

__all__ = ["FastAgentController"]

_DEFAULT_CAPTURE = DEFAULT_ROOT / "_shots" / "fast_cap.png"


def _default_window_probe() -> dict | None:
    """本地只读窗口探测：返回 {alive, foreground, client, _win}；无窗口返回 None。"""
    try:
        from dfauto import winio  # 延迟导入：测试可注入 probe，避免依赖桌面环境

        w = winio.find_game_window()
    except Exception:  # noqa: BLE001
        return None
    if w is None:
        return None
    try:
        return {"alive": bool(w.is_alive()), "foreground": bool(w.is_foreground()),
                "client": tuple(w.client_rect()), "_win": w}
    except Exception:  # noqa: BLE001
        return None


class FastAgentController:
    """Controller 的 Agent 后端实现（提权 live_agent + 文件总线）。"""

    def __init__(
        self,
        bus: BusClient | None = None,
        *,
        tag: str = "fast",
        window_probe: Callable[[], dict | None] | None = None,
        capture_path: str | Path | None = None,
    ) -> None:
        self.bus = bus if bus is not None else BusClient()
        self.tag = tag
        self.rect: tuple[int, int, int, int] | None = None
        self.rect_ts: float = 0.0
        self.last_shot: str | None = None
        self.capture_path = Path(capture_path) if capture_path is not None else _DEFAULT_CAPTURE
        self._probe = window_probe if window_probe is not None else _default_window_probe
        self.last_error: str | None = None
        self._counts = {"captures": 0, "clicks": 0, "keys": 0, "wheels": 0, "errors": 0}
        self._times: dict[str, list[float]] = {}
        self._timings: list[dict] = []

    # ---------------------------------------------------------------- 内部
    def _record(self, op: str, t0: float) -> None:
        ms = (time.time() - t0) * 1000
        self._times.setdefault(op, []).append(ms)
        self._timings.append({"op": op, "ms": round(ms)})

    def _fail(self, msg: str) -> None:
        self.last_error = msg
        self._counts["errors"] += 1

    def _send(self, cmd: str, args: dict, timeout: float) -> dict:
        try:
            return self.bus.send(cmd, args, timeout=timeout)
        except Exception as exc:  # noqa: BLE001  BusClient 本身不抛，但 Fake/自定义实现可能抛
            self._fail(f"{cmd} 发送异常: {exc}")
            return {"ok": False, "error": str(exc)}

    def _probe_window(self) -> dict | None:
        try:
            return self._probe()
        except Exception:  # noqa: BLE001
            return None

    # ---------------------------------------------------------------- 几何
    def refresh_rect(self) -> tuple[int, int, int, int] | None:
        """用 Agent `status` 刷新游戏客户区矩形；失败返回 None（不抛错）。"""
        t0 = time.time()
        r = self._send("status", {}, timeout=30)
        self._record("status", t0)
        g = r.get("game")
        if not r.get("ok") or not g:
            self.rect = None
            self._fail(f"status 未返回游戏窗口: {r.get('error') or r}")
            return None
        try:
            self.rect = tuple(int(v) for v in g["client"])  # l,t,r,b
        except (KeyError, TypeError, ValueError) as exc:
            self.rect = None
            self._fail(f"status 客户区格式错误: {exc}")
            return None
        self.rect_ts = time.time()
        return self.rect

    def ensure_rect(self, max_age: float = 8.0) -> tuple[int, int, int, int] | None:
        if self.rect is None or time.time() - self.rect_ts > max_age:
            return self.refresh_rect()
        return self.rect

    def _to_screen(self, nx: float, ny: float) -> tuple[int, int]:
        rect = self.ensure_rect()
        if rect is None:
            raise ControllerError("无法获取游戏客户区（Agent 未返回 status.game.client）")
        l, t, r, b = rect
        return int(round(l + nx * (r - l))), int(round(t + ny * (b - t)))

    # ---------------------------------------------------------------- Controller 协议
    def capture(self) -> "cv2.Mat":
        """整屏截图 → 客户区裁剪，返回 BGR ndarray；失败抛 ControllerError。"""
        t0 = time.time()
        r = self._send("screen_cap", {"path": str(self.capture_path)}, timeout=60)
        self._record("screen_cap", t0)
        self._counts["captures"] += 1
        if not r.get("ok"):
            self._fail(f"screen_cap 失败: {r.get('error') or r}")
            raise ControllerError(f"screen_cap 失败: {r.get('error') or r}")
        shot = r.get("shot") or str(self.capture_path)
        full = cv2.imread(str(shot))
        if full is None:
            self._fail(f"截图文件不可读: {shot}")
            raise ControllerError(f"截图文件不可读: {shot}")
        rect = self.ensure_rect()
        if rect is None:
            raise ControllerError("无法获取游戏客户区")
        l, t, rr, b = rect
        h, w = full.shape[:2]
        l, t = max(0, l), max(0, t)
        rr, b = min(w, rr), min(h, b)
        img = full[t:b, l:rr].copy()
        if img.size == 0:
            self._fail(f"客户区裁剪为空: clip=({l},{t},{rr},{b}) full=({w},{h})")
            raise ControllerError("客户区裁剪为空（窗口可能在屏幕外）")
        self.last_shot = str(shot)
        return img

    def click(self, nx: float, ny: float, *, wait: float = 0.0, human: bool = False) -> None:
        """在归一化坐标点击（screen_click，不触发 Agent OCR）；失败不抛错。"""
        t0 = time.time()
        try:
            x, y = self._to_screen(nx, ny)
        except ControllerError as exc:
            self._fail(str(exc))
            raise
        r = self._send("screen_click", {"x": x, "y": y, "wait": wait, "human": human}, timeout=30)
        self._record("click", t0)
        self._counts["clicks"] += 1
        if not r.get("ok"):
            self._fail(f"screen_click 失败: {r.get('error') or r}")
        time.sleep(max(0.0, wait))

    def key(self, name: str, *, wait: float = 0.0) -> None:
        t0 = time.time()
        r = self._send("key", {"key": str(name), "tag": f"{self.tag}_key", "wait": wait}, timeout=30)
        self._record("key", t0)
        self._counts["keys"] += 1
        if not r.get("ok"):
            self._fail(f"key 失败: {r.get('error') or r}")

    def wheel(self, notches: int, at: tuple[float, float] | None = None, *,
              wait: float = 0.0) -> None:
        t0 = time.time()
        r = self._send("wheel", {"n": int(notches), "at": at, "tag": f"{self.tag}_wheel",
                                 "wait": wait}, timeout=30)
        self._record("wheel", t0)
        self._counts["wheels"] += 1
        if not r.get("ok"):
            self._fail(f"wheel 失败: {r.get('error') or r}")

    def is_foreground(self) -> bool:
        """只读检查游戏是否在前台（status）；失败返回 False。"""
        r = self._send("status", {}, timeout=30)
        g = r.get("game")
        return bool(r.get("ok") and g and g.get("foreground"))

    def force_foreground(self) -> None:
        """让 Agent 执行一次 cap（其内部会强制前台）；慢，仅在必要时用。"""
        self._send("cap", {"tag": f"{self.tag}_focus"}, timeout=120)

    def foreground(self) -> bool:
        """尽量把游戏窗口切前台；返回是否确认在前台。"""
        info = self._probe_window()
        if info and info.get("foreground"):
            return True
        win = info.get("_win") if info else None
        if win is not None:
            try:
                if win.is_foreground():
                    return True
                win.foreground()
                time.sleep(0.25)
                if win.is_foreground():
                    return True
            except Exception:  # noqa: BLE001
                pass
        self.force_foreground()
        time.sleep(0.3)
        return self.is_foreground()

    def health(self) -> dict[str, Any]:
        """执行层健康状态（只读，不发送命令）。

        关键字段：`agent_alive`（agent_state.json 声明 alive 且 pid 存活）、
        `window_ok`（本地窗口枚举到游戏客户区）、`foreground`、`ok`（两者同时成立）、
        `last_error`、`bus_dir`。Agent 断连/不可用时 `agent_alive=False`、`ok=False`。
        """
        state = self.bus.read_state() if hasattr(self.bus, "read_state") else {}
        try:
            alive = self.bus.agent_alive()
        except Exception:  # noqa: BLE001
            alive = False
        age_fn = getattr(self.bus, "state_age", None)
        try:
            state_age = age_fn() if callable(age_fn) else None
        except Exception:  # noqa: BLE001
            state_age = None
        info = self._probe_window()
        window_ok = bool(info and info.get("alive"))
        return {
            "backend": "fast_agent",
            "ok": bool(alive and window_ok),
            "agent_alive": bool(alive),
            "agent_pid": state.get("pid"),
            "agent_alive_flag": bool(state.get("alive")),
            "state_age_s": round(state_age, 1) if state_age is not None else None,
            "window_ok": window_ok,
            "window": None if info is None else {
                "alive": bool(info.get("alive")),
                "foreground": bool(info.get("foreground")),
                "client": info.get("client"),
            },
            "foreground": bool(info.get("foreground")) if info else False,
            "bus_dir": str(getattr(self.bus, "bus_dir", "")),
            "last_error": self.last_error,
        }

    def metrics(self) -> dict[str, Any]:
        avg: dict[str, float] = {}
        for op, xs in self._times.items():
            avg[op] = round(sum(xs) / len(xs), 1) if xs else 0.0
        out = dict(self._counts)
        out.update({"backend": "fast_agent", "avg_ms": avg, "calls": len(self._timings),
                    "last_error": self.last_error})
        return out
