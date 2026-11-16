"""安全护栏：动作频率限制、花费上限、急停、干跑开关、全局热键.

本模块不碰游戏进程，只提供纯本地策略：
  * :class:`Safety` —— 滑动窗口动作限频 + 每小时/本次会话花费上限 + 急停标志 + 干跑开关。
  * :class:`GlobalHotkeys` —— 用 ``ctypes GetAsyncKeyState`` 轮询 F9/F12（默认），
    在后台 daemon 线程里触发回调；不注册系统热键、不挂钩子、不注入。

约定：
  * 任何可能"动钱"或"动游戏"的动作，自动化模块必须先调 :meth:`Safety.check_action`
    （或 :meth:`Safety.acquire`），被拒绝时抛 :class:`SafetyError`。
  * 错误消息是给最终用户看的中文，GUI 会原样写进日志。
"""
from __future__ import annotations

import ctypes
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Deque, Iterable, Optional

__all__ = [
    "SafetyError",
    "SafetyLimits",
    "Safety",
    "GlobalHotkeys",
    "VK_CODES",
    "is_key_down",
]


class SafetyError(RuntimeError):
    """触犯安全限制（限频 / 超预算 / 已急停 / 实跑未确认等）。"""


# ---------------------------------------------------------------- 虚拟键码
VK_CODES: dict[str, int] = {
    "F9": 0x78,
    "F10": 0x79,
    "F11": 0x7A,
    "F12": 0x7B,
    "F8": 0x77,
    "ESC": 0x1B,
    "PAUSE": 0x13,
}


def _resolve_vk(key: int | str) -> int:
    if isinstance(key, int):
        return key
    k = str(key).strip().upper()
    if k in VK_CODES:
        return VK_CODES[k]
    if len(k) == 1:
        return ord(k)
    if k.startswith("0X"):
        return int(k, 16)
    raise KeyError(f"未知按键: {key!r}（可用 F9/F12/ESC 或整数 VK 码）")


def is_key_down(key: int | str) -> bool:
    """按键当前是否被按住（GetAsyncKeyState 最高位）。"""
    vk = _resolve_vk(key)
    return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)


# ---------------------------------------------------------------- 限制参数
@dataclass
class SafetyLimits:
    """一组可持久化到 config.yaml 的限制。"""

    max_actions_per_minute: int = 24
    max_spend_per_hour: int = 3_000_000
    max_spend_per_session: int = 20_000_000
    dry_run: bool = True

    @classmethod
    def from_config(cls, cfg: dict[str, Any] | None) -> "SafetyLimits":
        cfg = cfg or {}
        auto = cfg.get("automation") or {}
        safe = cfg.get("safety") or {}
        return cls(
            max_actions_per_minute=int(auto.get("max_actions_per_minute", 24) or 0),
            max_spend_per_hour=int(safe.get("max_spend_per_hour", 3_000_000) or 0),
            max_spend_per_session=int(safe.get("max_spend_per_session", 20_000_000) or 0),
            dry_run=bool(auto.get("dry_run", True)),
        )

    def to_config(self, cfg: dict[str, Any]) -> dict[str, Any]:
        cfg.setdefault("automation", {})["max_actions_per_minute"] = int(self.max_actions_per_minute)
        cfg.setdefault("automation", {})["dry_run"] = bool(self.dry_run)
        cfg.setdefault("safety", {})["max_spend_per_hour"] = int(self.max_spend_per_hour)
        cfg.setdefault("safety", {})["max_spend_per_session"] = int(self.max_spend_per_session)
        return cfg


@dataclass
class _Spend:
    ts: float
    amount: int
    label: str = ""


# ---------------------------------------------------------------- 核心
class Safety:
    """一次运行会话的风控状态机.

    典型用法::

        safety = Safety.from_config(cfg)
        safety.check_action("点击制造")      # 被限频/急停时抛 SafetyError
        while not safety.dry_run:
            safety.note_spend(35_000, "材料")
    """

    WINDOW_SECONDS = 60.0

    def __init__(self, limits: SafetyLimits | None = None, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.limits = limits or SafetyLimits()
        self._clock = clock
        self._lock = threading.RLock()
        self._actions: Deque[float] = deque()
        self._spends: Deque[_Spend] = deque()
        self._session_spend = 0
        self._session_started = time.time()
        self._stop = threading.Event()
        self._stop_reason = ""
        self._last_action_label = ""
        self._last_action_at = 0.0
        self._action_count = 0

    # -- 构造 -------------------------------------------------------------
    @classmethod
    def from_config(cls, cfg: dict[str, Any] | None) -> "Safety":
        return cls(SafetyLimits.from_config(cfg))

    # -- 干跑 -------------------------------------------------------------
    @property
    def dry_run(self) -> bool:
        return bool(self.limits.dry_run)

    @dry_run.setter
    def dry_run(self, value: bool) -> None:
        self.limits.dry_run = bool(value)

    def toggle_dry_run(self) -> bool:
        self.dry_run = not self.dry_run
        return self.dry_run

    # -- 急停 -------------------------------------------------------------
    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    @property
    def stop_reason(self) -> str:
        return self._stop_reason

    def emergency_stop(self, reason: str = "用户急停") -> None:
        """设置急停标志；已停止时保留第一个原因。自动化循环应周期检查。"""
        with self._lock:
            if not self._stop.is_set():
                self._stop_reason = reason
            self._stop.set()

    def reset(self) -> None:
        """解除急停（开始新一次运行前调用）。"""
        with self._lock:
            self._stop.clear()
            self._stop_reason = ""

    def raise_if_stopped(self) -> None:
        if self.stopped:
            raise SafetyError(f"已急停：{self.stop_reason or '用户停止'}")

    # -- 频率 -------------------------------------------------------------
    def _prune(self, now: float) -> None:
        cutoff = now - self.WINDOW_SECONDS
        while self._actions and self._actions[0] < cutoff:
            self._actions.popleft()

    def actions_in_window(self) -> int:
        with self._lock:
            now = self._clock()
            self._prune(now)
            return len(self._actions)

    def next_action_delay(self) -> float:
        """距离可以执行下一个动作还需等待的秒数（0 = 现在就可以）。"""
        limit = self.limits.max_actions_per_minute
        if limit <= 0:
            return 0.0
        with self._lock:
            now = self._clock()
            self._prune(now)
            if len(self._actions) < limit:
                return 0.0
            # 窗口内已有 limit 个动作，等最早那个滑出窗口
            return max(0.0, self._actions[0] + self.WINDOW_SECONDS - now)

    def check_action(self, label: str = "", *, cost: int = 0, count: int = 1) -> None:
        """在动作**执行前**校验；不通过抛 :class:`SafetyError`（不记录动作）。"""
        self.raise_if_stopped()
        with self._lock:
            now = self._clock()
            self._prune(now)
            limit = self.limits.max_actions_per_minute
            if limit > 0 and len(self._actions) + count > limit:
                wait = max(0.0, self._actions[0] + self.WINDOW_SECONDS - now) if self._actions else 0.0
                raise SafetyError(
                    f"动作频率超限：{limit}/分钟（{label or '动作'}），请等待 {wait:.1f}s"
                )
            if cost > 0 and not self.dry_run:
                self._check_spend_locked(cost, label)

    def note_action(self, label: str = "", *, count: int = 1) -> int:
        """在动作**完成后**记账，返回当前 60s 窗口内动作数。"""
        with self._lock:
            now = self._clock()
            stamp = now
            for _ in range(max(1, int(count))):
                self._actions.append(stamp)
            self._last_action_label = label
            self._last_action_at = time.time()
            self._action_count += count
            self._prune(now)
            return len(self._actions)

    def acquire(self, label: str = "", *, cost: int = 0, block: bool = False,
                timeout: float = 30.0, poll: float = 0.2) -> float:
        """校验 + 记账（语法糖）。block=True 时把限频等待掉；返回实际等待秒数。

        注意：block 循环期间仍会响应急停（抛 SafetyError）。
        """
        waited = 0.0
        start = time.monotonic()
        while True:
            self.raise_if_stopped()
            delay = self.next_action_delay()
            if delay <= 0:
                self.check_action(label, cost=cost)
                self.note_action(label)
                return waited
            if not block:
                raise SafetyError(f"动作频率超限：{label or '动作'} 需等待 {delay:.1f}s")
            if time.monotonic() - start + delay > timeout:
                raise SafetyError(f"动作频率超限：等待 {delay:.1f}s 超出 timeout")
            step = min(delay, poll)
            time.sleep(step)
            waited += step

    # -- 花费 -------------------------------------------------------------
    def _prune_spends(self, now: float) -> None:
        cutoff = now - 3600.0
        while self._spends and self._spends[0].ts < cutoff:
            self._spends.popleft()

    def _hour_spend_locked(self, now: float) -> int:
        self._prune_spends(now)
        return sum(s.amount for s in self._spends)

    def _check_spend_locked(self, amount: int, label: str = "") -> None:
        now = self._clock()
        hour = self._hour_spend_locked(now)
        cap_h = self.limits.max_spend_per_hour
        if cap_h > 0 and hour + amount > cap_h:
            raise SafetyError(
                f"超出每小时花费上限：已花 {hour:,} + 本次 {amount:,} > 上限 {cap_h:,} 哈夫币（{label}）"
            )
        cap_s = self.limits.max_spend_per_session
        if cap_s > 0 and self._session_spend + amount > cap_s:
            raise SafetyError(
                f"超出本次会话花费上限：已花 {self._session_spend:,} + 本次 {amount:,} > 上限 {cap_s:,} 哈夫币（{label}）"
            )

    def check_spend(self, amount: int, label: str = "") -> None:
        """只校验花费（不记账）；干跑时仍然校验，方便提前发现计划超预算。"""
        if amount <= 0:
            return
        with self._lock:
            self._check_spend_locked(int(amount), label)

    def note_spend(self, amount: int, label: str = "") -> None:
        """记录实际花费；干跑模式拒绝记账（防误统计）。"""
        if int(amount) <= 0:
            return
        with self._lock:
            self._check_spend_locked(int(amount), label)
            self._session_spend += int(amount)
            self._spends.append(_Spend(self._clock(), int(amount), label))

    @property
    def session_spend(self) -> int:
        return self._session_spend

    def hour_spend(self) -> int:
        with self._lock:
            return self._hour_spend_locked(self._clock())

    # -- 统计 -------------------------------------------------------------
    def stats(self) -> dict[str, Any]:
        with self._lock:
            now = self._clock()
            self._prune(now)
            hour = self._hour_spend_locked(now)
            return {
                "stopped": self.stopped,
                "stop_reason": self.stop_reason,
                "dry_run": self.dry_run,
                "actions_window": len(self._actions),
                "actions_total": self._action_count,
                "max_actions_per_minute": self.limits.max_actions_per_minute,
                "hour_spend": hour,
                "max_spend_per_hour": self.limits.max_spend_per_hour,
                "session_spend": self._session_spend,
                "max_spend_per_session": self.limits.max_spend_per_session,
                "session_minutes": (time.time() - self._session_started) / 60.0,
                "last_action": self._last_action_label,
            }

    def summary_line(self) -> str:
        st = self.stats()
        return (
            f"动作 {st['actions_window']}/{st['max_actions_per_minute']} 次/分 · "
            f"本小时花费 {st['hour_spend']:,} · 本次 {st['session_spend']:,}"
        )


# ---------------------------------------------------------------- 全局热键
class GlobalHotkeys:
    """轮询式全局热键（F9 开始 / F12 急停）。

    不用 ``RegisterHotKey``，避免占用系统热键、也不会因为焦点问题失效；
    代价是 ~50ms 的检测延迟。线程为 daemon，:meth:`stop` 后会自行退出。
    """

    def __init__(
        self,
        on_start: Callable[[], None] | None = None,
        on_stop: Callable[[], None] | None = None,
        *,
        start_key: int | str = "F9",
        stop_key: int | str = "F12",
        poll_interval: float = 0.05,
        enabled: bool = True,
        logger: Callable[[str], None] | None = None,
    ) -> None:
        self.on_start = on_start
        self.on_stop = on_stop
        self.start_key = _resolve_vk(start_key)
        self.stop_key = _resolve_vk(stop_key)
        self.poll_interval = max(0.02, float(poll_interval))
        self.enabled = bool(enabled)
        self._logger = logger
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._down: set[int] = set()

    # -- 生命周期 ---------------------------------------------------------
    def start(self) -> "GlobalHotkeys":
        if self._thread and self._thread.is_alive():
            return self
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="dfauto-hotkeys", daemon=True)
        self._thread.start()
        return self

    def stop(self, timeout: float = 1.0) -> None:
        self._stop_event.set()
        t = self._thread
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=timeout)
        self._thread = None

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def __enter__(self) -> "GlobalHotkeys":
        return self.start()

    def __exit__(self, *exc: Any) -> None:
        self.stop()

    # -- 内部 -------------------------------------------------------------
    def _log(self, msg: str) -> None:
        if self._logger:
            try:
                self._logger(msg)
            except Exception:  # noqa: BLE001 - 日志回调绝不能拖垮轮询线程
                pass

    def _fire(self, cb: Callable[[], None] | None, name: str) -> None:
        if cb is None:
            return
        try:
            cb()
        except Exception as exc:  # noqa: BLE001
            self._log(f"热键回调 {name} 异常：{exc!r}")

    def poll_once(self) -> None:
        """检测一次按键状态（便于无线程测试）。"""
        if not self.enabled:
            return
        for vk, cb, name in ((self.start_key, self.on_start, "start"),
                             (self.stop_key, self.on_stop, "stop")):
            down = is_key_down(vk)
            if down and vk not in self._down:
                self._down.add(vk)
                self._fire(cb, name)
            elif not down and vk in self._down:
                self._down.discard(vk)

    def _loop(self) -> None:
        self._log(f"全局热键已启动：{self.start_key:#x} 开始 / {self.stop_key:#x} 急停")
        while not self._stop_event.is_set():
            try:
                self.poll_once()
            except Exception as exc:  # noqa: BLE001
                self._log(f"热键轮询异常：{exc!r}")
                time.sleep(0.5)
            self._stop_event.wait(self.poll_interval)
        self._log("全局热键已停止")


if __name__ == "__main__":  # 手工自检：限频/花费/热键
    s = Safety(SafetyLimits(max_actions_per_minute=3, max_spend_per_hour=1000, max_spend_per_session=2000))
    for i in range(3):
        s.check_action("测试")
        s.note_action("测试")
    print("窗口内:", s.actions_in_window(), "窗口:", s.stats())
    try:
        s.check_action("第4次")
    except SafetyError as e:
        print("限频 OK:", e)
    s.dry_run = False
    s.note_spend(600, "材料")
    try:
        s.note_spend(600, "材料")
    except SafetyError as e:
        print("预算 OK:", e)
    hk = GlobalHotkeys(on_start=lambda: print("start"), on_stop=lambda: print("stop"), logger=print)
    hk.start()
    print("热键线程:", hk.running)
    time.sleep(0.3)
    hk.stop()
    print("热键已停:", not hk.running)
