"""阶段 5A：Supervisor 基础数据模型与状态机（离线；不包含真实执行）。

范围（与 PHASE_5_PLAN 5A 对齐）：
* Run / Task / Operation 基础数据模型；
* TaskState / OperationState / RunState 枚举；
* 统一状态迁移校验器（非法迁移抛 ``InvalidTransition``，由上层记录审计事件）。
本模块**不包含**持久化（5B 的 JSONL WAL/fsync/快照/崩溃恢复）、不包含真实提交。
"""
from __future__ import annotations

import secrets
import time
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any

__all__ = [
    "SUPERVISOR_VERSION", "RUN_SCHEMA_VERSION",
    "SupervisorScopeError", "InvalidTransition", "ModelValidationError",
    "TaskState", "OperationState", "RunState", "RiskLevel", "TaskKind",
    "TASK_TRANSITIONS", "OPERATION_TRANSITIONS", "TASK_TERMINAL_STATES",
    "OPERATION_TERMINAL_STATES", "can_transition_task", "can_transition_operation",
    "transition_task", "transition_operation", "new_id",
    "Task", "Operation", "Run",
]

SUPERVISOR_VERSION = "5a.1"
RUN_SCHEMA_VERSION = "5a.1"


class SupervisorScopeError(RuntimeError):
    """5A 范围外操作（例如试图启用真实提交/5B 能力）。"""


class InvalidTransition(ValueError):
    """非法状态迁移。"""


class ModelValidationError(ValueError):
    """模型字段校验失败。"""


class TaskState(str, Enum):
    PENDING = "pending"
    QUEUED = "queued"
    READY = "ready"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    BLOCKED = "blocked"
    CANCELLED = "cancelled"
    UNKNOWN_HOLD = "unknown_hold"
    PAUSED = "paused"


class OperationState(str, Enum):
    INTENT = "intent"
    SUBMITTING = "submitting"
    SUBMITTED = "submitted"
    VERIFIED_OK = "verified_ok"
    VERIFIED_FAILED = "verified_failed"
    UNKNOWN = "unknown"
    ABORTED = "aborted"
    NOT_EXECUTED_RESOLVED = "not_executed_resolved"
    CANCELLED_PRE_SUBMIT = "cancelled_pre_submit"


class RunState(str, Enum):
    RUNNING = "running"
    STOPPED = "stopped"
    FAILED = "failed"


class RiskLevel(str, Enum):
    NORMAL = "normal"
    SUBMIT = "submit"
    HIGH = "high"


class TaskKind(str, Enum):
    CRAFT = "craft"
    BUY = "buy"
    SELL = "sell"
    EXCHANGE = "exchange"
    CLAIM = "claim"
    RECONCILE = "reconcile"


# 合法 Task 状态迁移（5A 串行执行实际使用其中的子集）
TASK_TRANSITIONS: dict[TaskState, frozenset[TaskState]] = {
    TaskState.PENDING: frozenset({TaskState.QUEUED, TaskState.CANCELLED}),
    TaskState.QUEUED: frozenset({TaskState.READY, TaskState.PAUSED,
                                 TaskState.BLOCKED, TaskState.CANCELLED}),
    TaskState.READY: frozenset({TaskState.RUNNING, TaskState.BLOCKED,
                                TaskState.CANCELLED}),
    TaskState.RUNNING: frozenset({TaskState.DONE, TaskState.FAILED,
                                  TaskState.BLOCKED, TaskState.UNKNOWN_HOLD}),
    TaskState.PAUSED: frozenset({TaskState.QUEUED, TaskState.CANCELLED}),
    TaskState.DONE: frozenset(),
    TaskState.FAILED: frozenset(),
    TaskState.BLOCKED: frozenset(),
    TaskState.CANCELLED: frozenset(),
    TaskState.UNKNOWN_HOLD: frozenset(),
}

# 合法 Operation 状态迁移（5A 只创建/结案，真实提交生命周期在 5B）
OPERATION_TRANSITIONS: dict[OperationState, frozenset[OperationState]] = {
    OperationState.INTENT: frozenset({OperationState.SUBMITTING,
                                      OperationState.ABORTED,
                                      OperationState.CANCELLED_PRE_SUBMIT}),
    OperationState.SUBMITTING: frozenset({OperationState.SUBMITTED,
                                          OperationState.UNKNOWN}),
    OperationState.SUBMITTED: frozenset({OperationState.VERIFIED_OK,
                                         OperationState.VERIFIED_FAILED,
                                         OperationState.UNKNOWN}),
    OperationState.UNKNOWN: frozenset({OperationState.VERIFIED_OK,
                                       OperationState.VERIFIED_FAILED,
                                       OperationState.NOT_EXECUTED_RESOLVED}),
    OperationState.VERIFIED_OK: frozenset(),
    OperationState.VERIFIED_FAILED: frozenset(),
    OperationState.ABORTED: frozenset(),
    OperationState.NOT_EXECUTED_RESOLVED: frozenset(),
    OperationState.CANCELLED_PRE_SUBMIT: frozenset(),
}

TASK_TERMINAL_STATES = frozenset({
    TaskState.DONE, TaskState.FAILED, TaskState.BLOCKED, TaskState.CANCELLED,
})
OPERATION_TERMINAL_STATES = frozenset({
    OperationState.VERIFIED_OK, OperationState.VERIFIED_FAILED,
    OperationState.ABORTED, OperationState.NOT_EXECUTED_RESOLVED,
    OperationState.CANCELLED_PRE_SUBMIT,
})


def new_id(prefix: str) -> str:
    """生成带前缀的稳定唯一 ID（非 ULID；5A 不承诺跨进程全局有序）。"""
    return f"{prefix}_{int(time.time() * 1000):x}_{secrets.token_hex(6)}"


def can_transition_task(src: TaskState | str, dst: TaskState | str) -> bool:
    return dst in TASK_TRANSITIONS.get(TaskState(src), frozenset())


def can_transition_operation(src: OperationState | str,
                             dst: OperationState | str) -> bool:
    return dst in OPERATION_TRANSITIONS.get(OperationState(src), frozenset())


def transition_task(task: "Task", dst: TaskState | str,
                    *, reason_code: str = "", reason_text: str = "") -> tuple[TaskState, TaskState]:
    """校验并执行 Task 状态迁移；非法迁移抛 InvalidTransition（不修改任务）。"""
    dst = TaskState(dst)
    prev = task.state
    if not can_transition_task(prev, dst):
        raise InvalidTransition(f"非法 Task 迁移: {prev.value} -> {dst.value}")
    task.state = dst
    task.updated_at = time.time()
    if reason_code:
        task.last_reason_code = reason_code
    if reason_text:
        task.last_reason_text = reason_text
    return prev, dst


def transition_operation(op: "Operation", dst: OperationState | str,
                         *, reason_code: str = "",
                         reason_text: str = "") -> tuple[OperationState, OperationState]:
    dst = OperationState(dst)
    prev = op.state
    if not can_transition_operation(prev, dst):
        raise InvalidTransition(f"非法 Operation 迁移: {prev.value} -> {dst.value}")
    op.state = dst
    op.updated_at = time.time()
    if reason_code:
        op.last_reason_code = reason_code
    if reason_text:
        op.last_reason_text = reason_text
    return prev, dst


def _enum(enum_cls, value, what: str):
    try:
        return enum_cls(value)
    except ValueError as exc:
        raise ModelValidationError(f"非法 {what}: {value!r}") from exc


@dataclass
class Task:
    """5A 任务模型：保留业务类型/数量/材料/预算/优先级/依赖/去重键。"""

    task_id: str
    run_id: str
    kind: TaskKind | str
    payload: dict = field(default_factory=dict)
    priority: int = 0
    depends_on: list[str] = field(default_factory=list)
    mutex_group: str = ""
    risk_level: RiskLevel | str = RiskLevel.NORMAL
    budget_cost: int = 0
    deadline_at: float | None = None
    dedupe_key: str = ""
    state: TaskState = TaskState.PENDING
    attempts: int = 0
    cancel_requested: bool = False
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    last_reason_code: str = ""
    last_reason_text: str = ""

    def __post_init__(self) -> None:
        if not self.task_id or not self.run_id:
            raise ModelValidationError("task_id/run_id 不能为空")
        self.kind = _enum(TaskKind, self.kind, "task kind")
        self.risk_level = _enum(RiskLevel, self.risk_level, "risk_level")
        self.state = _enum(TaskState, self.state, "task state")
        if not isinstance(self.payload, dict):
            raise ModelValidationError("payload 必须是 dict")
        self.payload = dict(self.payload)
        self.depends_on = [str(x) for x in (self.depends_on or [])]
        if self.task_id in self.depends_on:
            raise ModelValidationError("任务不能依赖自身")
        try:
            self.priority = int(self.priority)
            self.budget_cost = int(self.budget_cost)
            self.attempts = int(self.attempts)
        except (TypeError, ValueError) as exc:
            raise ModelValidationError("priority/budget_cost/attempts 必须为整数") from exc
        if self.budget_cost < 0:
            raise ModelValidationError("budget_cost 不能为负")

    def to_dict(self) -> dict:
        d = asdict(self)
        d["kind"] = self.kind.value
        d["risk_level"] = self.risk_level.value
        d["state"] = self.state.value
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Task":
        return cls(**dict(d))


@dataclass
class Operation:
    """5A Operation 记录（真实提交生命周期在 5B；此处仅建模/结案，不触发提交）。"""

    operation_id: str
    task_id: str
    attempt: int = 1
    business: str = ""
    action: str = ""
    idempotency_key: str = ""
    payload: dict = field(default_factory=dict)
    cost: int = 0
    state: OperationState = OperationState.INTENT
    submit_returned: bool = False
    verify_status: str = "not_run"
    evidence_refs: list = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    last_reason_code: str = ""
    last_reason_text: str = ""

    def __post_init__(self) -> None:
        if not self.operation_id or not self.task_id:
            raise ModelValidationError("operation_id/task_id 不能为空")
        self.state = _enum(OperationState, self.state, "operation state")
        if not isinstance(self.payload, dict):
            raise ModelValidationError("payload 必须是 dict")
        self.payload = dict(self.payload)
        self.evidence_refs = list(self.evidence_refs or [])
        try:
            self.attempt = int(self.attempt)
            self.cost = int(self.cost)
        except (TypeError, ValueError) as exc:
            raise ModelValidationError("attempt/cost 必须为整数") from exc
        if self.attempt < 1 or self.cost < 0:
            raise ModelValidationError("attempt 必须 >=1 且 cost >=0")

    def to_dict(self) -> dict:
        d = asdict(self)
        d["state"] = self.state.value
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Operation":
        return cls(**dict(d))


@dataclass
class Run:
    """一次受监督运行（5A 仅 dry-run）。"""

    run_id: str
    started_at: float = field(default_factory=time.time)
    mode: str = "dry_run"
    dry_run: bool = True
    operator: str = ""
    plan_fingerprint: str = ""
    schema_version: str = RUN_SCHEMA_VERSION
    supervisor_version: str = SUPERVISOR_VERSION
    state: RunState = RunState.RUNNING
    stopped_at: float | None = None

    def __post_init__(self) -> None:
        if not self.run_id:
            raise ModelValidationError("run_id 不能为空")
        if self.mode not in ("dry_run", "real", "observe"):
            raise ModelValidationError(f"非法 mode: {self.mode!r}")
        if self.mode == "real" and self.dry_run:
            raise ModelValidationError("mode=real 与 dry_run=True 矛盾")
        self.state = _enum(RunState, self.state, "run state")

    def to_dict(self) -> dict:
        d = asdict(self)
        d["state"] = self.state.value
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Run":
        return cls(**dict(d))
