"""阶段 5A/5B：TaskExecutor（串行执行、状态传播、可选检查点钩子）。

* 5A：fake backend + dry-run；adapter 结果映射到 Task 终态并记录事件；
* 5B：可选 ``CheckpointStore`` + ``hooks_factory``（检查点/WAL/幂等）；
* 运行时 ``SupervisorRun`` 强制 dry_run=True 且 allow_real=False；
  真实路径仅用于 5B 的离线 fake-backend 测试（不触游戏）。
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .adapter import AdapterError, ServiceAdapter
from .events import EventType
from .models import (
    Operation,
    OperationState,
    SupervisorScopeError,
    Task,
    TaskKind,
    TaskState,
    new_id,
)
from .queue import QueueBusyError, TaskQueue

__all__ = ["ExecutorError", "ExecutorBusyError", "ExecutionRecord", "DrainResult",
           "TaskExecutor", "TASK_STATUS_MAP"]

# Adapter status -> (Task 终态, 是否视为成功)
TASK_STATUS_MAP = {
    "ok": TaskState.DONE,
    "dry_run": TaskState.DONE,
    # assist：流程走到了提交点但未提交，现场保留给人；算「已处理」，不算失败。
    "assist": TaskState.DONE,
    "blocked": TaskState.BLOCKED,
    "unknown": TaskState.UNKNOWN_HOLD,
    "failed": TaskState.FAILED,
    "unsupported": TaskState.BLOCKED,
}


class ExecutorError(RuntimeError):
    """执行器错误。"""


class ExecutorBusyError(ExecutorError):
    """串行保护：执行器正忙。"""


@dataclass
class ExecutionRecord:
    task_id: str
    operation_id: str
    task_state: str
    adapter_status: str
    submitted: bool
    reason: str = ""
    skipped_real_submit: bool = False
    # 任务类型（craft/buy/exchange/sell/claim）。2026-11-25 新增：
    # 原来只有 task_state，调用方无法区分「买入成功」和「开工成功」——
    # 11-25 11:31 背心就是买了料、craft 被 blocked，却被判成整批成功，
    # 账本挂了一条 8 小时在制，防具台白白空转 1 小时 23 分。
    kind: str = ""
    # 任务对象名（物品名）。2026-11-25：兑换累计账要按"哪个兑换品"分组计数，
    # 光有 kind 只能知道"这是一条兑换"，不知道是钛合金还是高级燃料。
    subject: str = ""
    # 机器可读的拦截原因（2026-11-28）：目前只有 ``price_cap``（单价/总价超上限）。
    # 批次状态机靠它把"价格拦截"和"识别失败"分开：前者不再重买、不占对账次数，
    # 后者才允许补买。**不要**用 reason 的中文文案去判断，文案一改就全错。
    block_code: str = ""

    def to_dict(self) -> dict:
        return dict(self.__dict__)


def _kind_of(task: Task) -> str:
    """Task.kind 可能来自枚举或已序列化的字符串，统一成 "craft"/"buy" 这种小写串."""
    kind = getattr(task, "kind", "")
    return str(getattr(kind, "value", kind) or "")


def _subject_of(task: Task) -> str:
    """从 payload 里取物品名（buy/exchange 用 name，craft 用 output/craft_name）."""
    payload = getattr(task, "payload", None) or {}
    try:
        for key in ("name", "item", "output", "craft_name", "facility"):
            val = payload.get(key)
            if val:
                return str(val)
    except AttributeError:
        return ""
    return ""


@dataclass
class DrainResult:
    executed: int = 0
    done: int = 0
    failed: int = 0
    blocked: int = 0
    unknown_hold: int = 0
    stopped_reason: str = ""
    records: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"executed": self.executed, "done": self.done, "failed": self.failed,
                "blocked": self.blocked, "unknown_hold": self.unknown_hold,
                "stopped_reason": self.stopped_reason, "records": self.records}


class TaskExecutor:
    """单任务串行执行器。"""

    def __init__(
        self,
        queue: TaskQueue,
        adapter: ServiceAdapter,
        journal: Any,
        run: Any,
        *,
        dry_run: bool = True,
        allow_real: bool = False,
        store: Any = None,
        hooks_factory: Callable[[Operation], Any] | None = None,
        clock=time.time,
    ) -> None:
        self.queue = queue
        self.adapter = adapter
        self.journal = journal
        self.run = run
        self.dry_run = bool(dry_run)
        self.allow_real = bool(allow_real)
        if self.allow_real and self.dry_run:
            raise SupervisorScopeError("allow_real=True 与 dry_run=True 矛盾")
        if self.allow_real:
            # 仅允许 5B 离线 fake-backend 测试使用；运行时不会构造此组合
            pass
        self.store = store
        self.hooks_factory = hooks_factory
        self._clock = clock
        self._lock = threading.Lock()
        self._executing = False

    # ------------------------------------------------------------------ 执行
    def execute_next(self, *, confirm_real: bool = False) -> ExecutionRecord | None:
        with self._lock:
            if self._executing:
                self.journal.append(EventType.EXECUTOR_BUSY, module="executor",
                                    reason_code="executor_busy",
                                    reason_text="串行执行器正忙")
                raise ExecutorBusyError("执行器正忙（禁止并发）")
            self._executing = True
        try:
            task = self.queue.claim_next()
            if task is None:
                return None
            if self.store is not None:
                self.store.record_task(task, EventType.TASK_STARTED,
                                       module="executor",
                                       current_state=task.state.value,
                                       payload={"attempt": task.attempts})
            return self._execute_task(task, confirm_real=confirm_real)
        finally:
            with self._lock:
                self._executing = False

    def _execute_task(self, task: Task, *, confirm_real: bool) -> ExecutionRecord:
        started = self._clock()
        business, action = self._business(task)
        operation = self._begin_operation(task, business, action)
        hooks = self.hooks_factory(operation) if self.hooks_factory else None
        adapter_dry = self.dry_run or not self.allow_real
        self.journal.append(EventType.ADAPTER_CALLED, module="executor",
                            task_id=task.task_id, operation_id=operation.operation_id,
                            payload={"business": business, "action": action,
                                     "dry_run": adapter_dry})
        try:
            outcome = self.adapter.run(
                task, dry_run=adapter_dry, hooks=hooks,
                confirm=(confirm_real and self.allow_real),
            )
        except AdapterError as exc:
            self._fail_task(task, operation, "adapter_error", str(exc), started)
            return ExecutionRecord(task.task_id, operation.operation_id,
                                   TaskState.FAILED.value, "adapter_error",
                                   False, str(exc), kind=_kind_of(task),
                                   subject=_subject_of(task))
        except Exception as exc:  # noqa: BLE001 - 适配器意外异常
            self._fail_task(task, operation, "executor_exception", str(exc), started)
            return ExecutionRecord(task.task_id, operation.operation_id,
                                   TaskState.FAILED.value, "executor_exception",
                                   False, str(exc), kind=_kind_of(task),
                                   subject=_subject_of(task))

        duration = int((self._clock() - started) * 1000)
        self.journal.append(EventType.ADAPTER_RESULT, module="executor",
                            task_id=task.task_id, operation_id=operation.operation_id,
                            result=outcome.status, reason_code="adapter_result",
                            duration_ms=duration,
                            payload={"submitted": outcome.submitted,
                                     "dry_run": adapter_dry,
                                     "reason": outcome.reason})
        if outcome.submitted and not self.allow_real:
            self.journal.append(EventType.REAL_SUBMIT_BLOCKED, module="executor",
                                task_id=task.task_id,
                                operation_id=operation.operation_id,
                                result="unknown", reason_code="real_submit_blocked",
                                reason_text="5A-5D 运行时不允许真实提交")
            self.queue.hold_unknown(task.task_id,
                                    reason_code="real_submit_blocked",
                                    reason_text="运行时禁止真实提交")
            record = ExecutionRecord(task.task_id, operation.operation_id,
                                     TaskState.UNKNOWN_HOLD.value, outcome.status,
                                     True, "real_submit_blocked",
                                     skipped_real_submit=True, kind=_kind_of(task),
                                     subject=_subject_of(task))
            self._finalize_operation(operation, outcome, dry_run=adapter_dry)
            return record
        return self._complete_task(task, operation, outcome, duration, adapter_dry)

    # ------------------------------------------------------------------ 结果
    def _complete_task(self, task: Task, operation: Operation, outcome: Any,
                       duration: int, adapter_dry: bool) -> ExecutionRecord:
        final_state = TASK_STATUS_MAP.get(outcome.status, TaskState.FAILED)
        reason_code = outcome.status if outcome.status in TASK_STATUS_MAP else "unknown_status"
        try:
            self.queue.complete(task.task_id, final_state, reason_code=reason_code,
                                reason_text=outcome.reason,
                                result="dry_run" if adapter_dry else outcome.status)
        except Exception as exc:  # noqa: BLE001 - 状态迁移失败必须显式记录
            self.journal.append(EventType.SUPERVISOR_ERROR, module="executor",
                                task_id=task.task_id,
                                operation_id=operation.operation_id,
                                reason_code="task_complete_failed",
                                reason_text=str(exc))
            raise ExecutorError(f"任务终态写入失败: {exc}") from exc
        if self.store is not None:
            ev_map = {TaskState.DONE: EventType.TASK_DONE,
                      TaskState.FAILED: EventType.TASK_FAILED,
                      TaskState.BLOCKED: EventType.TASK_BLOCKED,
                      TaskState.UNKNOWN_HOLD: EventType.RECOVERY_UNKNOWN_HOLD}
            self.store.record_task(task, ev_map.get(final_state, EventType.TASK_DONE),
                                   module="executor", current_state=task.state.value,
                                   result=final_state.value,
                                   reason_code=reason_code, reason_text=outcome.reason)
        self._finalize_operation(operation, outcome, dry_run=adapter_dry)
        return ExecutionRecord(
            task.task_id, operation.operation_id, final_state.value,
            outcome.status, bool(outcome.submitted), outcome.reason,
            skipped_real_submit=adapter_dry, kind=_kind_of(task),
            subject=_subject_of(task),
            block_code=str((getattr(outcome, "data", None) or {}).get("block_code") or ""),
        )

    def _fail_task(self, task: Task, operation: Operation, code: str,
                   text: str, started: float) -> None:
        try:
            self.queue.complete(task.task_id, TaskState.FAILED, reason_code=code,
                                reason_text=text)
        except Exception as exc:  # noqa: BLE001
            self.journal.append(EventType.SUPERVISOR_ERROR, module="executor",
                                task_id=task.task_id,
                                operation_id=operation.operation_id,
                                reason_code="task_fail_complete_failed",
                                reason_text=str(exc))
        duration = int((self._clock() - started) * 1000)
        self.journal.append(EventType.TASK_FAILED, module="executor",
                            task_id=task.task_id,
                            operation_id=operation.operation_id,
                            result="failed", reason_code=code, reason_text=text,
                            duration_ms=duration)
        if self.store is not None:
            self._finish_operation(operation, OperationState.ABORTED,
                                   reason_code=code, reason_text=text)

    def _begin_operation(self, task: Task, business: str, action: str) -> Operation:
        if self.store is not None:
            return self.store.begin_operation(
                task, business=business, action=action,
                payload=task.payload, cost=task.budget_cost)
        operation = Operation(
            operation_id=new_id("op"), task_id=task.task_id,
            business=business, action=action,
            idempotency_key=f"{task.task_id}:1:{business}:{action}",
            payload=dict(task.payload), cost=task.budget_cost,
        )
        self.journal.append(EventType.OPERATION_CREATED, module="executor",
                            task_id=task.task_id,
                            operation_id=operation.operation_id,
                            current_state=OperationState.INTENT.value,
                            payload={"business": business, "action": action,
                                     "cost": task.budget_cost,
                                     "dry_run": self.dry_run})
        return operation

    def _finalize_operation(self, operation: Operation, outcome: Any,
                            *, dry_run: bool) -> None:
        if self.store is not None:
            # 真实钩子已把 operation 推进到 VERIFIED_*/UNKNOWN；
            # dry-run 或未注入 hooks 时在此结案（未提交）。
            self.store.finish_operation_after_adapter(operation, outcome,
                                                      dry_run=dry_run)
            return
        state = (OperationState.CANCELLED_PRE_SUBMIT if dry_run
                 else OperationState.UNKNOWN if outcome.submitted
                 else OperationState.ABORTED)
        try:
            from .models import transition_operation  # noqa: PLC0415

            transition_operation(operation, state, reason_code="adapter_finished",
                                 reason_text=outcome.reason)
        except Exception:  # noqa: BLE001 - 记录失败不阻塞任务终态（事件已记录）
            pass
        self.journal.append(EventType.OPERATION_STATE_CHANGED, module="executor",
                            task_id=operation.task_id,
                            operation_id=operation.operation_id,
                            current_state=operation.state.value,
                            result=outcome.status)

    def _finish_operation(self, operation: Operation, state: OperationState,
                          *, reason_code: str, reason_text: str) -> None:
        if self.store is not None:
            self.store.finish_operation(operation, state, reason_code=reason_code,
                                        reason_text=reason_text)
            return
        try:
            from .models import transition_operation  # noqa: PLC0415

            transition_operation(operation, state, reason_code=reason_code,
                                 reason_text=reason_text)
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _business(task: Task) -> tuple[str, str]:
        mapping = {TaskKind.BUY: ("buy", "market_buy"),
                   TaskKind.SELL: ("sell", "market_sell"),
                   TaskKind.CRAFT: ("craft", "craft_start"),
                   TaskKind.EXCHANGE: ("exchange", "department_exchange")}
        return mapping.get(task.kind, ("unknown", "unknown"))

    # ------------------------------------------------------------------ 批量
    def drain(self, *, max_tasks: int | None = None, stop_on_unknown: bool = True,
              stop_check: Callable[[], str | None] | None = None,
              confirm_real: bool = False) -> DrainResult:
        result = DrainResult()
        while max_tasks is None or result.executed < max_tasks:
            if stop_check is not None:
                reason = stop_check()
                if reason:
                    result.stopped_reason = reason
                    break
            if self.queue.is_empty:
                break
            try:
                rec = self.execute_next(confirm_real=confirm_real)
            except ExecutorBusyError:
                result.stopped_reason = "executor_busy"
                break
            if rec is None:
                break
            result.executed += 1
            result.records.append(rec.to_dict())
            if rec.task_state == TaskState.DONE.value:
                result.done += 1
            elif rec.task_state == TaskState.FAILED.value:
                result.failed += 1
            elif rec.task_state == TaskState.BLOCKED.value:
                result.blocked += 1
            elif rec.task_state == TaskState.UNKNOWN_HOLD.value:
                result.unknown_hold += 1
                if stop_on_unknown:
                    result.stopped_reason = "unknown_hold"
                    break
            self.queue.validate()
        return result
