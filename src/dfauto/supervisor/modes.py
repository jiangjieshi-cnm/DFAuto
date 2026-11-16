"""阶段 5C：运行模式（OFF / OBSERVE / ENFORCE）与人工升级/降级。

安全规则（PHASE_5_PLAN §6.3）：
* 默认 OFF；真实提交只在 ENFORCE 且显式 real_enabled 时被允许（5E 才接线）；
* 启动只降不升：取配置与上次持久化模式的较低者；非正常停止/未解锁 → OBSERVE；
* 故障降级只降低权限；升级 ENFORCE 必须人工确认（operator+confirm+前置条件）；
* 降级不意味着允许旧入口绕过闸门（旧入口真实提交仍由 5E 守卫，未接线）。
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable

__all__ = ["SupervisorMode", "ModeError", "ModeState", "ModeController"]


class SupervisorMode(str, Enum):
    OFF = "off"
    OBSERVE = "observe"
    ENFORCE = "enforce"


_MODE_ORDER = {SupervisorMode.OFF: 0, SupervisorMode.OBSERVE: 1,
               SupervisorMode.ENFORCE: 2}


class ModeError(RuntimeError):
    """模式切换非法（权限/前置条件/状态不允许）。"""


@dataclass
class ModeState:
    mode: SupervisorMode = SupervisorMode.OFF
    dirty_shutdown: bool = False
    needs_unlock: bool = False
    operator: str = ""
    reason: str = ""
    changed_at: float = field(default_factory=time.time)
    last_clean_at: float | None = None

    def to_dict(self) -> dict:
        return {"mode": self.mode.value, "dirty_shutdown": self.dirty_shutdown,
                "needs_unlock": self.needs_unlock, "operator": self.operator,
                "reason": self.reason, "changed_at": self.changed_at,
                "last_clean_at": self.last_clean_at}

    @classmethod
    def from_dict(cls, d: dict) -> "ModeState":
        return cls(mode=SupervisorMode(d.get("mode", "off")),
                   dirty_shutdown=bool(d.get("dirty_shutdown", False)),
                   needs_unlock=bool(d.get("needs_unlock", False)),
                   operator=str(d.get("operator", "")),
                   reason=str(d.get("reason", "")),
                   changed_at=float(d.get("changed_at", time.time())),
                   last_clean_at=d.get("last_clean_at"))


class ModeController:
    """持久化模式控制器（本地 JSON；不涉及 GUI/真实执行）。"""

    def __init__(self, state_path: str | Path, *, journal: Any = None,
                 clock=time.time) -> None:
        self.path = Path(state_path)
        self.journal = journal
        self._clock = clock
        self.state = self._load()

    # ------------------------------------------------------------------ 持久化
    def _load(self) -> ModeState:
        if not self.path.exists():
            return ModeState()
        try:
            return ModeState.from_dict(json.loads(self.path.read_text(encoding="utf-8")))
        except Exception:  # noqa: BLE001 - 损坏：降级 OBSERVE 并标记需要人工
            return ModeState(mode=SupervisorMode.OBSERVE, dirty_shutdown=True,
                             needs_unlock=True, reason="mode_state_corrupt")

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.state.to_dict(), ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(self.path)

    # ------------------------------------------------------------------ 启动
    def startup_effective_mode(self, config_mode: str | SupervisorMode | None) -> SupervisorMode:
        """启动模式：只降不升；上次非正常停止/未解锁 → OBSERVE。"""
        try:
            configured = SupervisorMode(config_mode or "off")
        except ValueError:
            configured = SupervisorMode.OFF
        last = self.state.mode
        effective = configured if _MODE_ORDER[configured] <= _MODE_ORDER[last] else last
        if self.state.dirty_shutdown or self.state.needs_unlock:
            effective = SupervisorMode.OBSERVE
            self.state.needs_unlock = True
        self.state.mode = effective
        self.state.operator = ""
        self.state.reason = "startup_effective"
        self.state.changed_at = self._clock()
        self._save()
        self._emit("mode_effective", effective.value)
        return effective

    def mark_running(self) -> None:
        """开始一次运行：标记 dirty（正常结束必须 mark_clean）。"""
        self.state.dirty_shutdown = True
        self._save()

    def mark_clean(self) -> None:
        self.state.dirty_shutdown = False
        self.state.needs_unlock = False
        self.state.last_clean_at = self._clock()
        self._save()

    # ------------------------------------------------------------------ 切换
    def downgrade(self, reason: str, *, operator: str = "") -> SupervisorMode:
        prev = self.state.mode
        self.state.mode = (SupervisorMode.OFF if prev is SupervisorMode.OFF
                           else SupervisorMode.OBSERVE)
        self.state.reason = reason
        self.state.operator = operator
        self.state.changed_at = self._clock()
        self._save()
        self._emit("downgrade", f"{prev.value}->{self.state.mode.value}: {reason}")
        return self.state.mode

    def require_enforce(self, *, operator: str, confirm: bool,
                        preconditions: dict[str, bool]) -> SupervisorMode:
        """人工升级 ENFORCE：必须 confirm、操作者、未锁定、前置条件全真。"""
        if not confirm:
            raise ModeError("升级 ENFORCE 必须显式 confirm=True")
        if not operator:
            raise ModeError("升级 ENFORCE 必须提供 operator")
        if self.state.needs_unlock:
            raise ModeError("存在未解锁的中断/安全事件，需先 unlock")
        missing = [k for k, v in preconditions.items() if not v]
        if missing:
            self._emit("upgrade_rejected", f"前置条件不满足: {missing}")
            raise ModeError(f"前置条件不满足: {missing}")
        prev = self.state.mode
        self.state.mode = SupervisorMode.ENFORCE
        self.state.operator = operator
        self.state.reason = "explicit_enforce"
        self.state.changed_at = self._clock()
        self.state.needs_unlock = False
        self._save()
        self._emit("upgrade", f"{prev.value}->enforce by {operator}")
        return self.state.mode

    def unlock(self, *, operator: str, reason: str) -> None:
        if not operator or not reason:
            raise ModeError("unlock 需要 operator 与 reason")
        self.state.needs_unlock = False
        self.state.dirty_shutdown = False
        self.state.operator = operator
        self.state.reason = f"unlock: {reason}"
        self.state.changed_at = self._clock()
        self._save()
        self._emit("unlocked", reason)

    def trigger_safety_stop(self, reason: str) -> None:
        """故障/安全停止：降级 OBSERVE + needs_unlock（重启也不自动升级）。"""
        self.state.mode = SupervisorMode.OBSERVE
        self.state.needs_unlock = True
        self.state.dirty_shutdown = True
        self.state.reason = reason
        self.state.changed_at = self._clock()
        self._save()
        self._emit("safety_stop", reason)

    # ------------------------------------------------------------------ 权限
    def real_submit_allowed(self, *, real_enabled: bool = False) -> bool:
        """真实提交需要 ENFORCE + 未锁定 + 显式 real_enabled（5E 接线后使用）。"""
        return (self.state.mode is SupervisorMode.ENFORCE
                and not self.state.needs_unlock
                and bool(real_enabled))

    # ------------------------------------------------------------------ 事件
    def _emit(self, action: str, detail: str) -> None:
        if self.journal is None:
            return
        try:
            from .events import EventType  # noqa: PLC0415

            self.journal.append(EventType.MODE_CHANGED, module="modes",
                                result=action, reason_code=action,
                                reason_text=detail,
                                payload={"mode": self.state.mode.value,
                                         "detail": detail})
        except Exception:  # noqa: BLE001 - 事件失败不阻塞模式保存
            pass
