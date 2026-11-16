"""阶段 5B：提交钩子——把 INTENT/SUBMITTING/结果/验证持久化到 CheckpointStore。

由 ``services.SubmitGate`` 的可选 hooks 调用（默认 None 时阶段 4 行为不变）。
安全不变量：
* ``before_submit`` 先写 SUBMITTING（fsync）成功才允许底层提交；失败 → 未提交；
* ``after_submit`` 记录提交返回；异常/记录失败 → 调用方按 UNKNOWN 处理；
* 同一 operation 一旦离开 INTENT 不允许再次提交（幂等保护）；
* 预算 reservation 在提交前预留，验证后 commit/release；UNKNOWN 保留预留在 5B 中不自动释放
  （5D 对账/人工收口；5E 统一 SafetyLedger）。

本模块**不真实提交**；仅记录本地检查点，供离线 fake backend 测试与 5B 恢复。
"""
from __future__ import annotations

from typing import Any

from .checkpoint import CheckpointStore, IdempotencyError
from .events import EventType
from .models import Operation, OperationState, transition_operation

__all__ = ["SubmitHookError", "CheckpointSubmitHooks"]


class SubmitHookError(RuntimeError):
    """检查点写入失败（提交动作必须被阻止/按 UNKNOWN 处理）。"""


class CheckpointSubmitHooks:
    """绑定到单个 Operation 的提交钩子。"""

    def __init__(self, store: CheckpointStore, operation: Operation,
                 ledger: Any = None) -> None:
        self.store = store
        self.operation = operation
        self.ledger = ledger

    # ------------------------------------------------------------------ 提交前
    def before_submit(self, *, business: str, action: str,
                      payload: dict, cost: int) -> None:
        op = self._current()
        if op.state is not OperationState.INTENT:
            self.store.append(EventType.IDEMPOTENCY_REJECTED, module="submit_hooks",
                              task_id=op.task_id, operation_id=op.operation_id,
                              result="rejected", reason_code="not_intent",
                              reason_text=f"operation 状态 {op.state.value} 不允许提交")
            raise IdempotencyError(
                f"operation 已非 INTENT（{op.state.value}），禁止重复提交")
        try:
            prev, new = transition_operation(op, OperationState.SUBMITTING,
                                             reason_code="submitting",
                                             reason_text="提交标记已持久化，动作即将发出")
            self.store._record_operation(  # noqa: SLF001 - 同模块协作
                op, EventType.OPERATION_STATE_CHANGED,
                previous_state=prev.value, current_state=new.value,
                result="submitting", payload={"operation": op.to_dict()})
            if self.ledger is not None:
                self.ledger.reserve(op, cost)
            else:
                self.store.reserve_budget(op, cost)
        except Exception as exc:  # noqa: BLE001 - 写入失败必须阻止提交
            raise SubmitHookError(f"提交前检查点失败: {exc}") from exc

    # ------------------------------------------------------------------ 提交后
    def after_submit(self, *, business: str, action: str,
                     submit_returned: bool, error: str = "") -> None:
        op = self._current()
        if op.state is not OperationState.SUBMITTING:
            return
        dst = OperationState.SUBMITTED if submit_returned else OperationState.UNKNOWN
        try:
            prev, new = transition_operation(
                op, dst, reason_code="submit_returned" if submit_returned else "submit_error",
                reason_text=error or ("提交返回" if submit_returned else "提交异常"))
            op.submit_returned = bool(submit_returned)
            self.store._record_operation(  # noqa: SLF001
                op, EventType.OPERATION_STATE_CHANGED,
                previous_state=prev.value, current_state=new.value,
                result=dst.value, payload={"operation": op.to_dict(),
                                           "submit_returned": submit_returned})
        except Exception as exc:  # noqa: BLE001
            raise SubmitHookError(f"提交后检查点失败: {exc}") from exc

    # ------------------------------------------------------------------ 验证后
    def after_verify(self, *, business: str, action: str, status: str,
                     verify: str = "", reason: str = "") -> None:
        op = self._current()
        mapping = {
            "ok": OperationState.VERIFIED_OK,
            "failed": OperationState.VERIFIED_FAILED,
            "unknown": OperationState.UNKNOWN,
            "blocked": OperationState.UNKNOWN,
        }
        dst = mapping.get(str(status).lower(), OperationState.UNKNOWN)
        if op.state in (OperationState.VERIFIED_OK, OperationState.VERIFIED_FAILED,
                        OperationState.UNKNOWN):
            # 已结案/未知：不重复迁移，但仍落一条验证证据事件
            self.store.append(EventType.OPERATION_STATE_CHANGED, module="submit_hooks",
                              task_id=op.task_id, operation_id=op.operation_id,
                              current_state=op.state.value, result=str(status),
                              reason_code="verify_again",
                              reason_text=reason or verify,
                              payload={"verify": verify, "status": status})
            return
        try:
            if op.state is not OperationState.SUBMITTED:
                if op.state is OperationState.SUBMITTING:
                    # 提交异常但之后有验证结果：允许 SUBMITTING -> UNKNOWN/VERIFIED
                    if dst is OperationState.VERIFIED_OK:
                        dst = OperationState.UNKNOWN
                    prev, new = transition_operation(
                        op, OperationState.UNKNOWN, reason_code="verify_without_submit",
                        reason_text=reason or verify)
                    self.store._record_operation(
                        op, EventType.OPERATION_STATE_CHANGED,
                        previous_state=prev.value, current_state=new.value,
                        result=new.value, payload={"operation": op.to_dict()})
                    if self.ledger is not None:
                        self.ledger.release(op)
                    else:
                        self.store.release_budget(op)
                    return
            prev, new = transition_operation(op, dst, reason_code="verified",
                                             reason_text=reason or verify)
            op.verify_status = str(status)
            self.store._record_operation(  # noqa: SLF001
                op, EventType.OPERATION_STATE_CHANGED,
                previous_state=prev.value, current_state=new.value,
                result=new.value, payload={"operation": op.to_dict(),
                                           "verify": verify, "status": status})
            if self.ledger is not None:
                if dst is OperationState.VERIFIED_OK:
                    self.ledger.commit(op)
                else:
                    self.ledger.release(op)
            else:
                if dst is OperationState.VERIFIED_OK:
                    self.store.commit_budget(op)
                else:
                    self.store.release_budget(op)
        except Exception as exc:  # noqa: BLE001
            raise SubmitHookError(f"验证后检查点失败: {exc}") from exc

    # ------------------------------------------------------------------ 内部
    def _current(self) -> Operation:
        return self.store.operations.get(self.operation.operation_id, self.operation)
