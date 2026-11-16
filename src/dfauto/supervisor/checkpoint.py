"""阶段 5B：Checkpoint 持久化（JSONL WAL + 快照 + 恢复）与幂等操作账本。

实现范围（离线）：
* append-only WAL：每行带 ``seq``/``crc32``/``prev_hash``，可选 fsync；
* 末尾半行/CRC 错误 → 截断修复并记录；中段损坏 → ``CorruptionError``（不猜测修复）；
* 快照：原子写（temp + os.replace）+ checksum，恢复时快照 + WAL 回放；
* operation 幂等：idempotency_key + operation_id，SUBMITTING 后禁止重复创建/提交；
* 恢复分析：INTENT 未提交→ABORTED 可安全重试；SUBMITTING/SUBMITTED→UNKNOWN_HOLD
  + 需人工（**禁止自动重放提交**）；
* 单实例锁（基础；陈旧锁人工处理，5C/5E 完善）。
不包含：真实提交、真实 Agent/游戏、Windows 断电/文件锁语义实测（BLOCKED）。
"""
from __future__ import annotations

import json
import os
import time
import zlib
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Any

from .events import Event, EventType, new_event_id
from .models import (
    InvalidTransition,
    Operation,
    OperationState,
    Run,
    Task,
    TaskState,
    transition_operation,
)

__all__ = [
    "CheckpointError", "JournalLockedError", "CorruptionError", "IdempotencyError",
    "RepairInfo", "RecoveryDecision", "RecoveryReport", "JournalWAL",
    "CheckpointStore",
]


class CheckpointError(RuntimeError):
    """检查点/WAL 错误。"""


class JournalLockedError(CheckpointError):
    """同一 run 已有写者（单实例锁）。"""


class CorruptionError(CheckpointError):
    """WAL 中段损坏（不能安全自动恢复）。"""


class IdempotencyError(CheckpointError):
    """同一幂等键/operation 重复提交。"""


@dataclass
class RepairInfo:
    repaired: bool = False
    truncated_bytes: int = 0
    last_seq: int = 0
    detail: str = ""


@dataclass
class RecoveryDecision:
    task_id: str
    operation_id: str
    action: str
    reason_code: str
    detail: str = ""

    def to_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class RecoveryReport:
    needs_human: bool = False
    repaired: bool = False
    decisions: list[dict] = field(default_factory=list)
    event_count: int = 0
    last_seq: int = 0
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return dict(self.__dict__)


def _canonical(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _crc(obj: Any) -> str:
    return f"{zlib.crc32(_canonical(obj).encode('utf-8')) & 0xFFFFFFFF:08x}"


class JournalWAL:
    """带完整性信息的 JSONL WAL（5B 离线实现；fsync 默认开启）。"""

    def __init__(self, path: str | Path, run_id: str, *, fsync: bool = True,
                 lock: bool = True, clock=time.time, id_factory=new_event_id) -> None:
        self.path = Path(path)
        self.run_id = run_id
        self.fsync_enabled = bool(fsync)
        self._clock = clock
        self._id_factory = id_factory
        self._seq = 0
        self._prev_hash = ""
        self._fp = None
        self.fsync_count = 0
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock_path = self.path.parent / "lock"
        self._owns_lock = False
        if lock:
            self._acquire_lock()
        try:
            self._fp = self.path.open("a", encoding="utf-8")
        except OSError as exc:
            self._release_lock()
            raise CheckpointError(f"无法打开 WAL: {exc}") from exc

    # ------------------------------------------------------------------ 锁
    def _acquire_lock(self) -> None:
        try:
            fd = os.open(str(self._lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError as exc:
            raise JournalLockedError(
                f"run 已被其他写者锁定: {self._lock_path}（陈旧锁需人工确认）") from exc
        try:
            os.write(fd, f"pid={os.getpid()}\nat={time.time()}\nrun={self.run_id}\n"
                     .encode("utf-8"))
        finally:
            os.close(fd)
        self._owns_lock = True

    def _release_lock(self) -> None:
        if self._owns_lock:
            try:
                self._lock_path.unlink()
            except FileNotFoundError:
                pass
            self._owns_lock = False

    # ------------------------------------------------------------------ 写
    def append(self, event_type: str, *, module: str, **kwargs: Any) -> Event:
        if self._fp is None:
            raise CheckpointError("WAL 已关闭")
        seq = self._seq + 1
        ev = Event.create(seq=seq, run_id=self.run_id, event_type=event_type,
                          module=module, event_id=self._id_factory(),
                          timestamp_epoch=self._clock(), **kwargs)
        event_dict = ev.to_dict()
        envelope = {
            "event": event_dict,
            "crc": _crc(event_dict),
            "prev_hash": self._prev_hash,
        }
        line = _canonical(envelope)
        try:
            self._fp.write(line + "\n")
            self._fp.flush()
            if self.fsync_enabled:
                os.fsync(self._fp.fileno())
                self.fsync_count += 1
        except OSError as exc:
            raise CheckpointError(f"WAL 写入失败: {exc}") from exc
        self._seq = seq
        self._prev_hash = sha256(_canonical(event_dict).encode("utf-8")).hexdigest()
        return ev

    # ------------------------------------------------------------------ 读/修复
    def replay(self, *, repair: bool = True) -> tuple[list[Event], RepairInfo]:
        if not self.path.exists():
            return [], RepairInfo()
        raw = self.path.read_bytes()
        lines = raw.splitlines(keepends=True)
        events: list[Event] = []
        good_bytes = 0
        prev_hash = ""
        info = RepairInfo()
        for idx, line in enumerate(lines):
            stripped = line.strip()
            if not stripped:
                good_bytes += len(line)
                continue
            try:
                envelope = json.loads(stripped.decode("utf-8"))
                event_dict = envelope["event"]
                if _crc(event_dict) != envelope.get("crc"):
                    raise ValueError("CRC 不匹配")
                if envelope.get("prev_hash", "") != prev_hash:
                    raise ValueError("hash chain 不匹配")
                event = Event.from_dict(event_dict)
            except Exception as exc:  # noqa: BLE001 - 需要区分末尾/中段
                is_last = idx == len(lines) - 1
                if is_last and repair:
                    info.repaired = True
                    info.truncated_bytes = len(line)
                    info.detail = f"末尾行损坏，已截断: {exc}"
                    break
                raise CorruptionError(f"WAL 第 {idx + 1} 行损坏（不自动修复）: {exc}") from exc
            events.append(event)
            prev_hash = sha256(_canonical(event_dict).encode("utf-8")).hexdigest()
            good_bytes += len(line)
        if info.repaired:
            try:
                with self.path.open("r+b") as fh:
                    fh.truncate(good_bytes)
                    fh.flush()
                    os.fsync(fh.fileno())
            except OSError as exc:
                raise CheckpointError(f"WAL 截断修复失败: {exc}") from exc
        info.last_seq = events[-1].seq if events else 0
        return events, info

    def resume(self, *, repair: bool = True) -> RepairInfo:
        events, info = self.replay(repair=repair)
        self._seq = info.last_seq
        if events:
            last = events[-1].to_dict()
            self._prev_hash = sha256(_canonical(last).encode("utf-8")).hexdigest()
        return info

    # ------------------------------------------------------------------ 快照
    def save_snapshot(self, state: dict) -> Path:
        snap = self.path.parent / "snapshot.json"
        payload = {"state": state, "last_seq": self._seq,
                   "checksum": _crc(state)}
        tmp = snap.with_suffix(".json.tmp")
        try:
            tmp.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                      indent=1), encoding="utf-8")
            os.replace(tmp, snap)
        except OSError as exc:
            raise CheckpointError(f"快照写入失败: {exc}") from exc
        return snap

    def load_snapshot(self) -> dict | None:
        snap = self.path.parent / "snapshot.json"
        if not snap.exists():
            return None
        try:
            payload = json.loads(snap.read_text(encoding="utf-8"))
            if _crc(payload["state"]) != payload.get("checksum"):
                raise ValueError("snapshot checksum 不匹配")
            return payload
        except Exception as exc:  # noqa: BLE001
            raise CorruptionError(f"快照损坏，不能自动恢复: {exc}") from exc

    def close(self) -> None:
        if self._fp is not None:
            try:
                self._fp.close()
            finally:
                self._fp = None
        self._release_lock()

    def __enter__(self) -> "JournalWAL":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


class CheckpointStore:
    """Task/Operation 检查点账本：WAL 为事实源，快照加速恢复。"""

    def __init__(self, run: Run, dir_path: str | Path, *, fsync: bool = True,
                 lock: bool = True, clock=time.time) -> None:
        self.run = run
        self.dir = Path(dir_path)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.wal = JournalWAL(self.dir / "journal.wal.jsonl", run.run_id,
                              fsync=fsync, lock=lock, clock=clock)
        self._clock = clock
        self.tasks: dict[str, Task] = {}
        self.operations: dict[str, Operation] = {}
        self.idempotency: dict[str, str] = {}
        self.budgets: dict[str, int] = {"reserved": 0, "spent": 0}
        self.reservations: dict[str, int] = {}
        self.last_seq = 0
        self.closed = False

    # ------------------------------------------------------------------ 基础
    def append(self, event_type: str, *, module: str, **kwargs: Any) -> Event:
        ev = self.wal.append(event_type, module=module, **kwargs)
        self.last_seq = ev.seq
        return ev

    def _record_task(self, task: Task, event_type: str, *, module: str = "checkpoint",
                     **kwargs: Any) -> None:
        self.tasks[task.task_id] = task
        extra = dict(kwargs.pop("payload", {}) or {})
        self.append(event_type, module=module, task_id=task.task_id,
                    payload={"task": task.to_dict(), **extra}, **kwargs)

    def _record_operation(self, op: Operation, event_type: str, *,
                          module: str = "checkpoint", **kwargs: Any) -> None:
        self.operations[op.operation_id] = op
        extra = dict(kwargs.pop("payload", {}) or {})
        self.append(event_type, module=module, task_id=op.task_id,
                    operation_id=op.operation_id,
                    payload={"operation": op.to_dict(), **extra}, **kwargs)

    # ------------------------------------------------------------------ 公共记录
    def record_task(self, task: Task, event_type: str, *, module: str = "checkpoint",
                    **kwargs: Any) -> None:
        self._record_task(task, event_type, module=module, **kwargs)

    def record_operation(self, op: Operation, event_type: str, *,
                         module: str = "checkpoint", **kwargs: Any) -> None:
        self._record_operation(op, event_type, module=module, **kwargs)

    # ------------------------------------------------------------------ Operation
    def begin_operation(self, task: Task, *, business: str, action: str,
                        payload: dict, cost: int) -> Operation:
        key = f"{task.task_id}:{task.attempts}:{business}:{action}:{_crc(payload)}"
        existing_id = self.idempotency.get(key)
        if existing_id:
            existing = self.operations.get(existing_id)
            if existing is not None and existing.state not in (
                    OperationState.ABORTED, OperationState.CANCELLED_PRE_SUBMIT,
                    OperationState.VERIFIED_FAILED, OperationState.NOT_EXECUTED_RESOLVED):
                self.append(EventType.IDEMPOTENCY_REJECTED, module="checkpoint",
                            task_id=task.task_id, operation_id=existing_id,
                            result="rejected", reason_code="duplicate_operation",
                            reason_text="同一幂等键已有未结案 operation")
                raise IdempotencyError(f"重复 operation（幂等键）: {existing_id}")
        op = Operation(operation_id=new_event_id().replace("evt_", "op_"),
                       task_id=task.task_id, attempt=max(1, task.attempts),
                       business=business, action=action, idempotency_key=key,
                       payload=dict(payload), cost=int(cost),
                       state=OperationState.INTENT)
        self.idempotency[key] = op.operation_id
        self._record_operation(op, EventType.OPERATION_CREATED,
                               current_state=op.state.value,
                               payload={"operation": op.to_dict(),
                                        "business": business, "action": action,
                                        "dry_run": bool(self.run.dry_run)})
        return op

    def finish_operation_after_adapter(self, op: Operation, outcome: Any,
                                       *, dry_run: bool) -> None:
        current = self.operations.get(op.operation_id, op)
        if current.state in self._terminal_operation_states():
            return
        if dry_run:
            self._safe_transition(current, OperationState.CANCELLED_PRE_SUBMIT,
                                  "dry_run", "dry-run 未提交")
        elif outcome.submitted:
            self._safe_transition(current, OperationState.UNKNOWN,
                                  "adapter_submitted_unverified",
                                  "适配器报告已提交但无 hooks 记录")
        else:
            self._safe_transition(current, OperationState.ABORTED,
                                  outcome.status, outcome.reason)

    def finish_operation(self, op: Operation, state: OperationState, *,
                         reason_code: str = "", reason_text: str = "") -> None:
        current = self.operations.get(op.operation_id, op)
        if current.state in self._terminal_operation_states():
            return
        self._safe_transition(current, state, reason_code, reason_text)

    def _safe_transition(self, op: Operation, dst: OperationState,
                         reason_code: str, reason_text: str) -> None:
        try:
            prev, new = transition_operation(op, dst, reason_code=reason_code,
                                             reason_text=reason_text)
        except InvalidTransition as exc:
            self.append(EventType.SUPERVISOR_ERROR, module="checkpoint",
                        task_id=op.task_id, operation_id=op.operation_id,
                        reason_code="operation_transition_rejected",
                        reason_text=str(exc))
            return
        self._record_operation(op, EventType.OPERATION_STATE_CHANGED,
                               previous_state=prev.value, current_state=new.value,
                               result=dst.value, reason_code=reason_code,
                               reason_text=reason_text)

    @staticmethod
    def _terminal_operation_states() -> frozenset[OperationState]:
        return frozenset({
            OperationState.VERIFIED_OK, OperationState.VERIFIED_FAILED,
            OperationState.ABORTED, OperationState.NOT_EXECUTED_RESOLVED,
            OperationState.CANCELLED_PRE_SUBMIT,
        })

    # ------------------------------------------------------------------ 预算（5B 基础）
    def reserve_budget(self, op: Operation, cost: int) -> None:
        cost = max(0, int(cost))
        self.reservations[op.operation_id] = cost
        self.budgets["reserved"] += cost
        self.append(EventType.BUDGET_RESERVED, module="checkpoint",
                    task_id=op.task_id, operation_id=op.operation_id,
                    payload={"cost": cost, "reserved_total": self.budgets["reserved"]})

    def commit_budget(self, op: Operation) -> None:
        cost = self.reservations.pop(op.operation_id, 0)
        self.budgets["reserved"] = max(0, self.budgets["reserved"] - cost)
        self.budgets["spent"] += cost
        self.append(EventType.BUDGET_COMMITTED, module="checkpoint",
                    task_id=op.task_id, operation_id=op.operation_id,
                    payload={"cost": cost, "spent_total": self.budgets["spent"]})

    def release_budget(self, op: Operation) -> None:
        cost = self.reservations.pop(op.operation_id, 0)
        self.budgets["reserved"] = max(0, self.budgets["reserved"] - cost)
        self.append(EventType.BUDGET_RELEASED, module="checkpoint",
                    task_id=op.task_id, operation_id=op.operation_id,
                    payload={"cost": cost, "reserved_total": self.budgets["reserved"]})

    # ------------------------------------------------------------------ 快照/恢复
    def save_snapshot(self) -> Path:
        state = {
            "run": self.run.to_dict(),
            "tasks": [t.to_dict() for t in self.tasks.values()],
            "operations": [o.to_dict() for o in self.operations.values()],
            "idempotency": dict(self.idempotency),
            "budgets": dict(self.budgets),
            "reservations": dict(self.reservations),
            "last_seq": self.last_seq,
        }
        return self.wal.save_snapshot(state)

    def recover(self) -> RecoveryReport:
        report = RecoveryReport()
        try:
            info = self.wal.resume(repair=True)
        except CorruptionError as exc:
            report.needs_human = True
            report.errors.append(str(exc))
            self.append(EventType.JOURNAL_CORRUPTION, module="checkpoint",
                        reason_code="corruption", reason_text=str(exc))
            return report
        report.repaired = info.repaired
        if info.repaired:
            self.append(EventType.WAL_REPAIRED, module="checkpoint",
                        reason_code="tail_truncated", reason_text=info.detail)
        snapshot = self.wal.load_snapshot()
        snap_seq = 0
        if snapshot:
            self._load_snapshot_state(snapshot["state"])
            snap_seq = int(snapshot.get("last_seq", 0))
        events, _ = self.wal.replay(repair=False)
        for ev in events:
            if ev.seq <= snap_seq:
                continue
            self._apply_event(ev)
        report.event_count = len(events)
        self.last_seq = events[-1].seq if events else self.last_seq
        self.append(EventType.RECOVERY_STARTED, module="checkpoint",
                    payload={"needs_human": False, "event_count": len(events)})
        decisions = self._analyze_running()
        report.decisions = [d.to_dict() for d in decisions]
        report.needs_human = any(d.action in ("hold_unknown",) for d in decisions)
        self.append(EventType.RECOVERY_COMPLETED, module="checkpoint",
                    payload={"decisions": report.decisions,
                             "needs_human": report.needs_human})
        self.last_seq = self.wal._seq
        self.save_snapshot()
        return report

    def _load_snapshot_state(self, state: dict) -> None:
        try:
            self.tasks = {t["task_id"]: Task.from_dict(t) for t in state.get("tasks", [])}
            self.operations = {o["operation_id"]: Operation.from_dict(o)
                               for o in state.get("operations", [])}
            self.idempotency = dict(state.get("idempotency", {}))
            self.budgets = dict(state.get("budgets", {"reserved": 0, "spent": 0}))
            self.reservations = dict(state.get("reservations", {}))
            if "run" in state:
                self.run = Run.from_dict(state["run"])
        except Exception as exc:  # noqa: BLE001
            raise CorruptionError(f"快照状态非法: {exc}") from exc

    def _apply_event(self, ev: Event) -> None:
        payload = ev.payload or {}
        task_data = payload.get("task")
        if isinstance(task_data, dict):
            try:
                self.tasks[task_data["task_id"]] = Task.from_dict(task_data)
            except Exception:  # noqa: BLE001 - 旧/坏事件忽略（已记 corruption 另处理）
                pass
        op_data = payload.get("operation")
        if isinstance(op_data, dict):
            try:
                self.operations[op_data["operation_id"]] = Operation.from_dict(op_data)
                self.idempotency[op_data["idempotency_key"]] = op_data["operation_id"]
            except Exception:  # noqa: BLE001
                pass
        if ev.event_type == EventType.BUDGET_RESERVED:
            self.budgets["reserved"] = int(payload.get("reserved_total",
                                                        self.budgets["reserved"]))
            if ev.operation_id:
                self.reservations[ev.operation_id] = int(payload.get("cost", 0))
        elif ev.event_type == EventType.BUDGET_COMMITTED:
            self.budgets["spent"] = int(payload.get("spent_total", self.budgets["spent"]))
            if ev.operation_id:
                self.reservations.pop(ev.operation_id, None)
        elif ev.event_type == EventType.BUDGET_RELEASED:
            self.budgets["reserved"] = int(payload.get("reserved_total",
                                                        self.budgets["reserved"]))
            if ev.operation_id:
                self.reservations.pop(ev.operation_id, None)

    def _latest_operation(self, task_id: str) -> Operation | None:
        ops = [o for o in self.operations.values() if o.task_id == task_id]
        if not ops:
            return None
        return sorted(ops, key=lambda o: o.created_at)[-1]

    def _analyze_running(self) -> list[RecoveryDecision]:
        decisions: list[RecoveryDecision] = []
        for task in list(self.tasks.values()):
            if task.state is not TaskState.RUNNING:
                continue
            op = self._latest_operation(task.task_id)
            if op is None:
                task.state = TaskState.READY
                decision = RecoveryDecision(task.task_id, "", "requeue",
                                            "crash_before_operation",
                                            "未创建 operation，可安全重试")
            elif op.state is OperationState.INTENT:
                self._safe_transition(op, OperationState.ABORTED,
                                      "crash_before_submit",
                                      "INTENT 后未写 SUBMITTING，证明未提交")
                task.state = TaskState.READY
                decision = RecoveryDecision(task.task_id, op.operation_id, "requeue",
                                            "aborted_before_submit",
                                            "无 SUBMITTING 标记，可安全重试")
            elif op.state in (OperationState.SUBMITTING, OperationState.SUBMITTED,
                              OperationState.UNKNOWN):
                task.state = TaskState.UNKNOWN_HOLD
                decision = RecoveryDecision(task.task_id, op.operation_id,
                                            "hold_unknown", "unknown_operation",
                                            "提交结果不确定，禁止自动重放")
            elif op.state is OperationState.VERIFIED_OK:
                task.state = TaskState.DONE
                decision = RecoveryDecision(task.task_id, op.operation_id, "done",
                                            "verified_ok", "恢复后确认成功")
            elif op.state is OperationState.VERIFIED_FAILED:
                task.state = TaskState.FAILED
                decision = RecoveryDecision(task.task_id, op.operation_id, "failed",
                                            "verified_failed", "恢复后确认失败")
            elif op.state in (OperationState.ABORTED,
                              OperationState.CANCELLED_PRE_SUBMIT,
                              OperationState.NOT_EXECUTED_RESOLVED):
                task.state = TaskState.READY
                decision = RecoveryDecision(task.task_id, op.operation_id, "requeue",
                                            "not_executed", "确认未执行，可安全重试")
            else:
                task.state = TaskState.UNKNOWN_HOLD
                decision = RecoveryDecision(task.task_id, op.operation_id,
                                            "hold_unknown", "unknown_state",
                                            "operation 状态无法判定")
            self._record_task(task, EventType.RECOVERY_DECISION,
                              previous_state="running",
                              current_state=task.state.value,
                              result=decision.action,
                              reason_code=decision.reason_code,
                              reason_text=decision.detail)
            decisions.append(decision)
        return decisions

    def close(self) -> None:
        if self.closed:
            return
        try:
            self.save_snapshot()
        except Exception:  # noqa: BLE001
            pass
        self.wal.close()
        self.closed = True

    def __enter__(self) -> "CheckpointStore":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()
