"""阶段 5A：结构化事件模型与校验（基础 JSONL 记录，不是 5B 的安全 WAL）。

设计依据：PHASE_5_PLAN §5.5 字段表；用户 5A 要求至少包含 schema_version/event_id/
seq/timestamp/run_id/task_id/operation_id/event_type/module/previous_state/
current_state/result/reason_code/reason_text/mode/submitted/duration_ms/evidence_refs。

边界说明：5A 只提供事件模型与基础文件追加（flush），**不提供** fsync/hash chain/
快照/崩溃恢复/跨重启幂等；这些属于 5B，不得在报告/文档中宣称已具备。
"""
from __future__ import annotations

import json
import secrets
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

__all__ = [
    "SCHEMA_VERSION", "EventValidationError", "EventType", "Event",
    "validate_event_dict", "new_event_id",
]

SCHEMA_VERSION = "5a.1"
VALID_MODES = ("dry_run", "real", "observe")
REQUIRED_EVENT_FIELDS = (
    "schema_version", "event_id", "seq", "timestamp", "run_id", "event_type",
    "module", "mode", "submitted", "duration_ms", "evidence_refs",
)


class EventValidationError(ValueError):
    """事件字段/语义非法。"""


class EventType:
    """5A 事件类型常量（集中管理，避免拼写漂移）。"""

    RUN_STARTED = "run_started"
    RUN_STOPPED = "run_stopped"
    TASK_CREATED = "task_created"
    TASK_QUEUED = "task_queued"
    TASK_DUPLICATE_REJECTED = "task_duplicate_rejected"
    TASK_QUEUE_FULL = "task_queue_full"
    CIRCULAR_DEPENDENCY_REJECTED = "circular_dependency_rejected"
    DEPENDENCY_MISSING = "dependency_missing"
    DEPENDENCY_FAILED = "dependency_failed"
    TASK_READY = "task_ready"
    TASK_STARTED = "task_started"
    TASK_DONE = "task_done"
    TASK_FAILED = "task_failed"
    TASK_BLOCKED = "task_blocked"
    TASK_CANCELLED = "task_cancelled"
    TASK_CANCEL_REJECTED = "task_cancel_rejected"
    TASK_PAUSED = "task_paused"
    TASK_RESUMED = "task_resumed"
    TASK_PAUSE_REJECTED = "task_pause_rejected"
    TASK_STATE_REJECTED = "task_state_rejected"
    OPERATION_CREATED = "operation_created"
    OPERATION_STATE_CHANGED = "operation_state_changed"
    ADAPTER_CALLED = "adapter_called"
    ADAPTER_RESULT = "adapter_result"
    REAL_SUBMIT_BLOCKED = "real_submit_blocked"
    QUEUE_INVARIANT_VIOLATION = "queue_invariant_violation"
    EXECUTOR_BUSY = "executor_busy"
    SUPERVISOR_ERROR = "supervisor_error"
    # 5B：检查点/WAL/恢复/幂等/预算
    CHECKPOINT_CREATED = "checkpoint_created"
    WAL_REPAIRED = "wal_repaired"
    JOURNAL_CORRUPTION = "journal_corruption"
    RECOVERY_STARTED = "recovery_started"
    RECOVERY_DECISION = "recovery_decision"
    RECOVERY_COMPLETED = "recovery_completed"
    RECOVERY_TASK_REQUEUED = "recovery_task_requeued"
    RECOVERY_UNKNOWN_HOLD = "recovery_unknown_hold"
    BUDGET_RESERVED = "budget_reserved"
    BUDGET_COMMITTED = "budget_committed"
    BUDGET_RELEASED = "budget_released"
    IDEMPOTENCY_REJECTED = "idempotency_rejected"
    # 5C：模式/看门狗/停止/证据
    MODE_CHANGED = "mode_changed"
    MODE_UPGRADE_REJECTED = "mode_upgrade_rejected"
    WATCHDOG_TRIGGERED = "watchdog_triggered"
    RUN_STOPPED_SAFETY = "run_stopped_safety"
    RUN_STOPPED_UNKNOWN = "run_stopped_unknown"
    EVIDENCE_DUMPED = "evidence_dumped"
    UNLOCKED = "unlocked"
    # 5D：对账
    RECON_RESULT = "recon_result"
    RECON_MISMATCH = "recon_mismatch"
    MANUAL_REVIEW_OPENED = "manual_review_opened"
    # 5E：提交授权（离线准备，未接线）
    SUBMIT_AUTHORITY_ISSUED = "submit_authority_issued"
    SUBMIT_AUTHORITY_REJECTED = "submit_authority_rejected"
    LEGACY_BYPASS_BLOCKED = "legacy_bypass_blocked"
    # 5E：统一 SafetyLedger
    BUDGET_RESERVED_LEDGER = "budget_reserved_ledger"
    BUDGET_HOLD_UNKNOWN = "budget_hold_unknown"
    SAFETY_LOCKED = "safety_locked"
    SAFETY_UNLOCKED = "safety_unlocked"


EVENT_TYPES = frozenset(
    v for k, v in vars(EventType).items()
    if k.isupper() and isinstance(v, str)
)


def new_event_id() -> str:
    return f"evt_{int(time.time() * 1000):x}_{secrets.token_hex(8)}"


def _now_iso(ts: float | None = None) -> str:
    dt = datetime.fromtimestamp(ts if ts is not None else time.time(), tz=timezone.utc)
    return dt.isoformat(timespec="milliseconds")


def _ensure_json_value(value: Any, what: str) -> None:
    try:
        json.dumps(value, ensure_ascii=False)
    except TypeError as exc:
        raise EventValidationError(f"{what} 不可 JSON 序列化: {value!r}") from exc


@dataclass
class Event:
    """统一事件（JSONL 一行）。"""

    schema_version: str
    event_id: str
    seq: int
    timestamp: str
    run_id: str
    event_type: str
    module: str
    task_id: str | None = None
    operation_id: str | None = None
    previous_state: str | None = None
    current_state: str | None = None
    result: str = ""
    reason_code: str = ""
    reason_text: str = ""
    mode: str = "dry_run"
    submitted: bool = False
    duration_ms: int = 0
    evidence_refs: list = field(default_factory=list)
    payload: dict = field(default_factory=dict)
    timestamp_epoch: float = field(default_factory=time.time)

    def validate(self) -> "Event":
        self.schema_version = str(self.schema_version or "")
        if not self.schema_version:
            raise EventValidationError("schema_version 不能为空")
        if not self.event_id:
            raise EventValidationError("event_id 不能为空")
        try:
            self.seq = int(self.seq)
        except (TypeError, ValueError) as exc:
            raise EventValidationError("seq 必须为整数") from exc
        if self.seq <= 0:
            raise EventValidationError("seq 必须 > 0")
        if not self.run_id:
            raise EventValidationError("run_id 不能为空")
        if not self.event_type:
            raise EventValidationError("event_type 不能为空")
        if self.event_type not in EVENT_TYPES:
            raise EventValidationError(f"未知 event_type: {self.event_type!r}")
        if not self.module:
            raise EventValidationError("module 不能为空")
        if self.mode not in VALID_MODES:
            raise EventValidationError(f"非法 mode: {self.mode!r}")
        for name in ("timestamp",):
            val = getattr(self, name)
            if not isinstance(val, str) or not val:
                raise EventValidationError(f"{name} 不能为空")
            try:
                datetime.fromisoformat(val)
            except ValueError as exc:
                raise EventValidationError(f"{name} 不是 ISO8601: {val!r}") from exc
        for name in ("task_id", "operation_id", "previous_state", "current_state"):
            val = getattr(self, name)
            if val is not None and not isinstance(val, str):
                raise EventValidationError(f"{name} 必须为 str 或 None")
        if not isinstance(self.submitted, bool):
            raise EventValidationError("submitted 必须为 bool")
        if self.submitted:
            if self.mode != "real":
                raise EventValidationError("submitted=True 必须 mode=real")
            if not self.operation_id:
                raise EventValidationError("submitted=True 必须带 operation_id")
        try:
            self.duration_ms = int(self.duration_ms)
        except (TypeError, ValueError) as exc:
            raise EventValidationError("duration_ms 必须为整数") from exc
        if self.duration_ms < 0:
            raise EventValidationError("duration_ms 不能为负")
        if not isinstance(self.evidence_refs, list):
            raise EventValidationError("evidence_refs 必须为 list")
        if not isinstance(self.payload, dict):
            raise EventValidationError("payload 必须为 dict")
        _ensure_json_value(self.evidence_refs, "evidence_refs")
        _ensure_json_value(self.payload, "payload")
        return self

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Event":
        if not isinstance(d, dict):
            raise EventValidationError("事件行必须是 JSON object")
        obj = cls(**dict(d))
        return obj.validate()

    @classmethod
    def create(
        cls,
        *,
        seq: int,
        run_id: str,
        event_type: str,
        module: str,
        event_id: str | None = None,
        timestamp: str | None = None,
        timestamp_epoch: float | None = None,
        **kwargs: Any,
    ) -> "Event":
        epoch = time.time() if timestamp_epoch is None else float(timestamp_epoch)
        return cls(
            schema_version=SCHEMA_VERSION,
            event_id=event_id or new_event_id(),
            seq=seq,
            timestamp=timestamp or _now_iso(epoch),
            run_id=run_id,
            event_type=event_type,
            module=module,
            timestamp_epoch=epoch,
            **kwargs,
        ).validate()


def validate_event_dict(d: dict) -> dict:
    """校验事件 dict；返回原 dict（便于 external 调用方）。"""
    Event.from_dict(d)
    return d
