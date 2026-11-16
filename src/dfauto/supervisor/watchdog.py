"""阶段 5C：Watchdog（超时/失败/UNKNOWN/失联/窗口/急停）与证据 dump。

设计原则（PHASE_5_PLAN §5.3）：
* 触发后优先停止后续操作，不自动换路/重试任何提交；
* 区分 SAFETY_CRITICAL / HUMAN_REQUIRED / RECOVERABLE；
* 阈值可配置且默认值是"未实测假设"，实施后需人工只读校准；
* 本模块不直接读游戏/Controller：通过注入的 ``HealthProbe``/``EvidenceSource`` 工作；
* 证据 dump 只在给定 root 下写 JSON（离线测试用 tmp；不触游戏）。
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Protocol

__all__ = [
    "WatchdogAction", "WatchdogThresholds", "HealthSnapshot", "WatchdogVerdict",
    "HealthProbe", "CallableHealthProbe", "Watchdog", "StopController",
    "EvidenceDumper", "WatchdogMonitor",
]


class WatchdogAction(str, Enum):
    OK = "ok"
    PAUSE_TASK = "pause_task"
    HALT_SAFETY = "halt_safety"
    HALT_HUMAN = "halt_human"


@dataclass
class WatchdogThresholds:
    # 全部为"未实测假设"，实施/实机只读冒烟后需人工校准
    heartbeat_ms: int = 2000
    task_timeout_s: float = 300.0
    submit_marker_timeout_s: float = 30.0
    verify_timeout_s: float = 60.0
    max_consecutive_task_failures: int = 3
    max_unknown_screens: int = 3
    max_unknown_operations: int = 1
    agent_silence_s: float = 15.0
    window_lost_grace_s: float = 2.0
    journal_stall_s: float = 5.0
    disk_free_min_mb: int = 512


@dataclass
class HealthSnapshot:
    now: float = field(default_factory=time.time)
    executor_heartbeat_at: float | None = None
    task_started_at: float | None = None
    task_id: str = ""
    consecutive_failures: int = 0
    unknown_operations: int = 0
    unknown_screens: int = 0
    agent_last_seen_at: float | None = None
    window_alive: bool = True
    foreground_ok: bool = True
    journal_last_write_at: float | None = None
    disk_free_mb: float | None = None
    safety_stopped: bool = False
    manual_stop: bool = False
    submit_marker_age_s: float | None = None
    verify_age_s: float | None = None


class HealthProbe(Protocol):
    def snapshot(self) -> HealthSnapshot: ...


class CallableHealthProbe:
    """用可调用对象构造 probe（测试/集成均可）。"""

    def __init__(self, fn: Callable[[], HealthSnapshot]) -> None:
        self._fn = fn

    def snapshot(self) -> HealthSnapshot:
        return self._fn()


@dataclass
class WatchdogVerdict:
    action: WatchdogAction
    reason_code: str = ""
    reason_text: str = ""
    detail: dict = field(default_factory=dict)

    @property
    def stop(self) -> bool:
        return self.action is not WatchdogAction.OK

    def to_dict(self) -> dict:
        return {"action": self.action.value, "reason_code": self.reason_code,
                "reason_text": self.reason_text, "detail": self.detail}


class Watchdog:
    """纯函数式评估器（无副作用；监控线程/停止动作由调用方执行）。"""

    def __init__(self, thresholds: WatchdogThresholds | None = None) -> None:
        self.t = thresholds or WatchdogThresholds()

    def evaluate(self, s: HealthSnapshot) -> WatchdogVerdict:
        t = self.t
        # 1) 必须立即停止的安全异常
        if s.manual_stop:
            return WatchdogVerdict(WatchdogAction.HALT_SAFETY, "manual_stop",
                                   "人工急停")
        if s.safety_stopped:
            return WatchdogVerdict(WatchdogAction.HALT_SAFETY, "safety_stopped",
                                   "Safety 已停止")
        if not s.window_alive:
            if s.task_started_at is None or s.now - s.task_started_at >= t.window_lost_grace_s:
                return WatchdogVerdict(WatchdogAction.HALT_SAFETY, "window_lost",
                                       "游戏窗口丢失")
        if s.agent_last_seen_at is not None and s.now - s.agent_last_seen_at > t.agent_silence_s:
            return WatchdogVerdict(WatchdogAction.HALT_SAFETY, "agent_silent",
                                   "Agent 失联")
        if s.journal_last_write_at is not None and \
                s.now - s.journal_last_write_at > t.journal_stall_s:
            return WatchdogVerdict(WatchdogAction.HALT_SAFETY, "journal_stall",
                                   "检查点写入停滞")
        if s.disk_free_mb is not None and s.disk_free_mb < t.disk_free_min_mb:
            return WatchdogVerdict(WatchdogAction.HALT_SAFETY, "disk_low",
                                   "磁盘空闲不足")
        # 2) 需要人工确认
        if s.unknown_operations >= t.max_unknown_operations:
            return WatchdogVerdict(WatchdogAction.HALT_HUMAN, "unknown_operation",
                                   "存在未确认提交（UNKNOWN）")
        if s.unknown_screens >= t.max_unknown_screens:
            return WatchdogVerdict(WatchdogAction.HALT_HUMAN, "unknown_screen",
                                   "连续无法识别界面")
        if s.consecutive_failures >= t.max_consecutive_task_failures:
            return WatchdogVerdict(WatchdogAction.HALT_HUMAN, "consecutive_failures",
                                   "连续任务失败")
        if s.task_started_at is not None and s.task_id and \
                s.now - s.task_started_at > t.task_timeout_s:
            return WatchdogVerdict(WatchdogAction.HALT_HUMAN, "task_timeout",
                                   "单任务超时", {"task_id": s.task_id})
        if s.submit_marker_age_s is not None and \
                s.submit_marker_age_s > t.submit_marker_timeout_s:
            return WatchdogVerdict(WatchdogAction.HALT_HUMAN, "submit_marker_timeout",
                                   "提交标记超时未返回结果")
        if s.verify_age_s is not None and s.verify_age_s > t.verify_timeout_s:
            return WatchdogVerdict(WatchdogAction.HALT_HUMAN, "verify_timeout",
                                   "提交后验证超时")
        if s.executor_heartbeat_at is not None and \
                (s.now - s.executor_heartbeat_at) * 1000 > t.heartbeat_ms:
            return WatchdogVerdict(WatchdogAction.HALT_HUMAN, "executor_heartbeat",
                                   "executor 心跳超时")
        return WatchdogVerdict(WatchdogAction.OK)


class EvidenceDumper:
    """离线证据打包：summary JSON + 事件尾部；不截图、不触游戏。"""

    def __init__(self, root: str | Path, *, clock=time.time) -> None:
        self.root = Path(root)
        self._clock = clock

    def dump(self, *, run: Any, tasks: Any, operations: Any, events: list,
             health: HealthSnapshot | None, verdict: WatchdogVerdict,
             extra: dict | None = None, tail: int = 50) -> Path:
        stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(self._clock()))
        out = self.root / f"dump_{stamp}"
        out.mkdir(parents=True, exist_ok=True)
        summary = {
            "time": stamp,
            "run": getattr(run, "to_dict", lambda: run)() if run is not None else None,
            "tasks": [t.to_dict() if hasattr(t, "to_dict") else t for t in (tasks or [])],
            "operations": [o.to_dict() if hasattr(o, "to_dict") else o
                           for o in (operations or [])],
            "health": asdict(health) if health is not None else None,
            "verdict": verdict.to_dict(),
            "extra": extra or {},
        }
        (out / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=1, default=str),
            encoding="utf-8")
        tail_events = [e.to_dict() if hasattr(e, "to_dict") else e
                       for e in list(events or [])[-tail:]]
        (out / "events_tail.jsonl").write_text(
            "".join(json.dumps(e, ensure_ascii=False, default=str) + "\n"
                    for e in tail_events), encoding="utf-8")
        return out


class StopController:
    """把 Watchdog 判定转成停止动作并 dump 证据（由 runtime 在任务间调用）。"""

    def __init__(self, watchdog: Watchdog, probe: HealthProbe,
                 dumper: EvidenceDumper | None = None, *,
                 journal: Any = None, clock=time.time) -> None:
        self.watchdog = watchdog
        self.probe = probe
        self.dumper = dumper
        self.journal = journal
        self._clock = clock
        self._stopped_reason: str | None = None

    @property
    def stopped_reason(self) -> str | None:
        return self._stopped_reason

    def check(self) -> WatchdogVerdict:
        if self._stopped_reason:
            return WatchdogVerdict(WatchdogAction.HALT_SAFETY, self._stopped_reason,
                                   "已停止")
        snap = self.probe.snapshot()
        verdict = self.watchdog.evaluate(snap)
        if verdict.stop:
            self._stopped_reason = verdict.reason_code
            if self.journal is not None:
                try:
                    from .events import EventType  # noqa: PLC0415

                    self.journal.append(EventType.WATCHDOG_TRIGGERED,
                                        module="watchdog",
                                        result=verdict.action.value,
                                        reason_code=verdict.reason_code,
                                        reason_text=verdict.reason_text,
                                        payload=verdict.detail)
                except Exception:  # noqa: BLE001
                    pass
            if self.dumper is not None:
                try:
                    self.dumper.dump(run=None, tasks=None, operations=None,
                                     events=[], health=snap, verdict=verdict)
                except Exception:  # noqa: BLE001 - dump 失败不改变停止决策
                    pass
        return verdict

    def reset(self) -> None:
        self._stopped_reason = None


class WatchdogMonitor(threading.Thread):
    """可选后台轮询线程；测试通常直接调用 Watchdog.evaluate/StopController.check。"""

    def __init__(self, probe: HealthProbe, watchdog: Watchdog,
                 on_verdict: Callable[[WatchdogVerdict], None],
                 *, interval_s: float = 1.0, clock=time.time) -> None:
        super().__init__(name="dfauto-watchdog", daemon=True)
        self.probe = probe
        self.watchdog = watchdog
        self.on_verdict = on_verdict
        self.interval_s = max(0.05, float(interval_s))
        self._clock = clock
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self.last_verdict: WatchdogVerdict | None = None

    def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                verdict = self.watchdog.evaluate(self.probe.snapshot())
                with self._lock:
                    self.last_verdict = verdict
                if verdict.stop:
                    self.on_verdict(verdict)
                    return
            except Exception:  # noqa: BLE001 - 监控线程自身异常不静默退出
                return
            self._stop_event.wait(self.interval_s)

    def stop(self) -> None:
        self._stop_event.set()
