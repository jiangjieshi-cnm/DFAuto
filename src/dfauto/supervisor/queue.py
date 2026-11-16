"""阶段 5A：串行 TaskQueue（单 executor；禁止并发操作 UI）。

职责：任务入队/去重/容量/依赖/互斥/优先级 FIFO/取消/暂停/状态一致性。
不执行服务、不产生真实提交；完成结果由 ``TaskExecutor`` 回写。
所有状态变化发出结构化事件（可审计），非法迁移拒绝并落事件。
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from .events import EventType
from .models import (
    InvalidTransition,
    Task,
    TaskState,
    TASK_TERMINAL_STATES,
    transition_task,
)

__all__ = [
    "QueueError", "DuplicateTaskError", "QueueFullError", "DependencyError",
    "QueueBusyError", "QueueInvariantError", "TaskQueue",
]

_QUEUE_PENDING_STATES = frozenset({
    TaskState.PENDING, TaskState.QUEUED, TaskState.READY, TaskState.PAUSED,
})
_FAILED_DEP_STATES = frozenset({
    TaskState.FAILED, TaskState.BLOCKED, TaskState.CANCELLED,
    TaskState.UNKNOWN_HOLD,
})


class QueueError(RuntimeError):
    """队列操作错误基类。"""


class DuplicateTaskError(QueueError):
    """重复 task_id / dedupe_key。"""


class QueueFullError(QueueError):
    """队列容量超限。"""


class DependencyError(QueueError):
    """依赖非法（自依赖/循环/缺失导致无法排程）。"""


class QueueBusyError(QueueError):
    """已有 RUNNING 任务时再次 claim（串行保护）。"""


class QueueInvariantError(QueueError):
    """队列不变量被破坏。"""


@dataclass
class QueueStats:
    total: int
    queued: int
    paused: int
    running: int
    done: int
    failed: int
    blocked: int
    cancelled: int
    unknown_hold: int


class TaskQueue:
    """5A 串行队列：一次只允许一个 RUNNING 任务。"""

    def __init__(self, run_id: str, journal: Any, *, max_size: int = 100,
                 clock=time.time) -> None:
        if not run_id:
            raise QueueError("run_id 不能为空")
        if max_size < 1:
            raise QueueError("max_size 必须 >=1")
        self.run_id = run_id
        self.journal = journal
        self.max_size = int(max_size)
        self._clock = clock
        self._tasks: dict[str, Task] = {}
        self._order: dict[str, int] = {}
        self._counter = 0
        self._active_id: str | None = None
        self._mutex_owner: dict[str, str] = {}

    # ------------------------------------------------------------------ 查询
    def get(self, task_id: str) -> Task | None:
        return self._tasks.get(task_id)

    def tasks(self) -> list[Task]:
        return [self._tasks[tid] for tid in sorted(self._order, key=self._order.get)]

    def active_task(self) -> Task | None:
        return self._tasks.get(self._active_id) if self._active_id else None

    def pending_count(self) -> int:
        return sum(1 for t in self._tasks.values() if t.state in _QUEUE_PENDING_STATES)

    @property
    def is_empty(self) -> bool:
        return not any(t.state not in TASK_TERMINAL_STATES for t in self._tasks.values())

    def stats(self) -> QueueStats:
        def n(state: TaskState) -> int:
            return sum(1 for t in self._tasks.values() if t.state is state)

        return QueueStats(total=len(self._tasks), queued=n(TaskState.QUEUED),
                          paused=n(TaskState.PAUSED), running=n(TaskState.RUNNING),
                          done=n(TaskState.DONE), failed=n(TaskState.FAILED),
                          blocked=n(TaskState.BLOCKED), cancelled=n(TaskState.CANCELLED),
                          unknown_hold=n(TaskState.UNKNOWN_HOLD))

    # ------------------------------------------------------------------ 入队
    def add(self, task: Task) -> Task:
        if not isinstance(task, Task):
            raise QueueError("add() 需要 Task 实例")
        if task.run_id != self.run_id:
            raise QueueError("task.run_id 与队列 run_id 不一致")
        if task.state is not TaskState.PENDING:
            raise InvalidTransition(f"入队要求 PENDING，当前 {task.state.value}")
        if task.task_id in self._tasks:
            self._emit_reject(EventType.TASK_DUPLICATE_REJECTED, task,
                              "duplicate_task_id", f"task_id 已存在: {task.task_id}")
            raise DuplicateTaskError(f"重复 task_id: {task.task_id}")
        if task.dedupe_key:
            dup = self._find_dedupe(task.dedupe_key)
            if dup is not None:
                self._emit_reject(EventType.TASK_DUPLICATE_REJECTED, task,
                                  "duplicate_dedupe_key",
                                  f"同 dedupe_key 未终结任务已存在: {dup.task_id}")
                raise DuplicateTaskError(f"重复任务（dedupe_key={task.dedupe_key}）")
        if self.pending_count() >= self.max_size:
            self._emit_reject(EventType.TASK_QUEUE_FULL, task, "queue_full",
                              f"队列容量 {self.max_size} 已满")
            raise QueueFullError(f"队列容量超限: {self.max_size}")
        if self._would_cycle(task):
            self._emit_reject(EventType.CIRCULAR_DEPENDENCY_REJECTED, task,
                              "circular_dependency", "依赖关系形成环")
            raise DependencyError("循环依赖，拒绝入队")

        self._tasks[task.task_id] = task
        self._counter += 1
        self._order[task.task_id] = self._counter
        self._emit(EventType.TASK_CREATED, task,
                   payload={"kind": task.kind.value, "priority": task.priority,
                            "dedupe_key": task.dedupe_key,
                            "depends_on": list(task.depends_on),
                            "budget_cost": task.budget_cost})
        prev, new = transition_task(task, TaskState.QUEUED, reason_code="enqueued")
        self._emit(EventType.TASK_QUEUED, task, previous_state=prev.value,
                   current_state=new.value)
        return task

    def _find_dedupe(self, key: str) -> Task | None:
        for t in self._tasks.values():
            if t.dedupe_key == key and t.state not in TASK_TERMINAL_STATES:
                return t
        return None

    def _would_cycle(self, new_task: Task) -> bool:
        graph: dict[str, list[str]] = {tid: list(t.depends_on)
                                       for tid, t in self._tasks.items()}
        graph[new_task.task_id] = list(new_task.depends_on)
        visiting: set[str] = set()
        visited: set[str] = set()

        def dfs(node: str) -> bool:
            if node in visiting:
                return True
            if node in visited:
                return False
            visiting.add(node)
            for dep in graph.get(node, []):
                if dfs(dep):
                    return True
            visiting.discard(node)
            visited.add(node)
            return False

        return dfs(new_task.task_id)

    # ------------------------------------------------------------------ 调度
    def claim_next(self) -> Task | None:
        """取下一个可运行任务并置 RUNNING；串行队列最多一个 RUNNING。"""
        if self._active_id is not None:
            raise QueueBusyError("已有 RUNNING 任务（串行队列禁止并发）")
        candidates = sorted(
            (t for t in self._tasks.values() if t.state is TaskState.QUEUED),
            key=lambda t: (-t.priority, self._order[t.task_id]),
        )
        for task in candidates:
            if task.cancel_requested:
                prev, new = transition_task(task, TaskState.CANCELLED,
                                            reason_code="cancel_before_start")
                self._emit(EventType.TASK_CANCELLED, task, previous_state=prev.value,
                           current_state=new.value, reason_code="cancel_before_start")
                continue
            dep_ok, dep_reason, dep_meta = self._check_dependencies(task)
            if not dep_ok:
                prev, new = transition_task(task, TaskState.BLOCKED,
                                            reason_code=dep_reason,
                                            reason_text=dep_meta)
                ev_type = (EventType.DEPENDENCY_FAILED
                           if dep_reason == "dependency_failed"
                           else EventType.DEPENDENCY_MISSING)
                self._emit(ev_type, task, previous_state=prev.value,
                           current_state=new.value, reason_code=dep_reason,
                           reason_text=dep_meta)
                continue
            if not self._mutex_available(task):
                continue
            prev, new = transition_task(task, TaskState.READY, reason_code="deps_ok")
            self._emit(EventType.TASK_READY, task, previous_state=prev.value,
                       current_state=new.value)
            prev, new = transition_task(task, TaskState.RUNNING, reason_code="claimed")
            task.attempts += 1
            self._active_id = task.task_id
            if task.mutex_group:
                self._mutex_owner[task.mutex_group] = task.task_id
            self._emit(EventType.TASK_STARTED, task, previous_state=prev.value,
                       current_state=new.value,
                       payload={"attempt": task.attempts, "mutex": task.mutex_group})
            return task
        return None

    def _check_dependencies(self, task: Task) -> tuple[bool, str, str]:
        for dep_id in task.depends_on:
            dep = self._tasks.get(dep_id)
            if dep is None:
                return False, "dependency_missing", f"依赖不存在: {dep_id}"
            if dep.state is TaskState.DONE:
                continue
            if dep.state in _FAILED_DEP_STATES:
                return False, "dependency_failed", f"依赖失败/未知: {dep_id} ({dep.state.value})"
            return False, "", ""
        return True, "", ""

    def _mutex_available(self, task: Task) -> bool:
        if not task.mutex_group:
            return True
        owner = self._mutex_owner.get(task.mutex_group)
        return owner is None or owner == task.task_id

    # ------------------------------------------------------------------ 完成
    def complete(self, task_id: str, final_state: TaskState | str, *,
                 reason_code: str = "", reason_text: str = "",
                 result: str = "") -> Task:
        task = self._require(task_id)
        if self._active_id != task_id:
            raise QueueBusyError(f"任务不是当前 RUNNING: {task_id}")
        final_state = TaskState(final_state)
        if final_state not in (TaskState.DONE, TaskState.FAILED,
                               TaskState.BLOCKED, TaskState.UNKNOWN_HOLD):
            raise InvalidTransition(f"complete() 不允许终态: {final_state.value}")
        prev, new = transition_task(task, final_state, reason_code=reason_code,
                                    reason_text=reason_text)
        ev_type = {
            TaskState.DONE: EventType.TASK_DONE,
            TaskState.FAILED: EventType.TASK_FAILED,
            TaskState.BLOCKED: EventType.TASK_BLOCKED,
            TaskState.UNKNOWN_HOLD: EventType.TASK_BLOCKED,
        }[final_state]
        if final_state is TaskState.UNKNOWN_HOLD:
            ev_type = EventType.TASK_FAILED
        self._emit(ev_type, task, previous_state=prev.value, current_state=new.value,
                   result=result or final_state.value, reason_code=reason_code,
                   reason_text=reason_text)
        self._release(task)
        return task

    def hold_unknown(self, task_id: str, *, reason_code: str = "unknown_hold",
                     reason_text: str = "") -> Task:
        return self.complete(task_id, TaskState.UNKNOWN_HOLD,
                             reason_code=reason_code, reason_text=reason_text,
                             result="unknown")

    def _release(self, task: Task) -> None:
        if self._active_id == task.task_id:
            self._active_id = None
        if task.mutex_group and self._mutex_owner.get(task.mutex_group) == task.task_id:
            self._mutex_owner.pop(task.mutex_group, None)

    # ------------------------------------------------------------------ 控制
    def cancel(self, task_id: str) -> bool:
        task = self._require(task_id)
        if task.state in (TaskState.PENDING, TaskState.QUEUED, TaskState.PAUSED):
            prev, new = transition_task(task, TaskState.CANCELLED, reason_code="cancelled")
            self._emit(EventType.TASK_CANCELLED, task, previous_state=prev.value,
                       current_state=new.value, reason_code="cancelled")
            return True
        if task.state is TaskState.RUNNING:
            task.cancel_requested = True
            self._emit(EventType.TASK_CANCEL_REJECTED, task,
                       reason_code="running_not_cancellable",
                       reason_text="RUNNING 任务不可取消（提交中/执行中）")
            return False
        self._emit(EventType.TASK_CANCEL_REJECTED, task,
                   reason_code="terminal_state", reason_text=task.state.value)
        return False

    def pause(self, task_id: str) -> bool:
        task = self._require(task_id)
        if task.state is TaskState.QUEUED:
            prev, new = transition_task(task, TaskState.PAUSED, reason_code="paused")
            self._emit(EventType.TASK_PAUSED, task, previous_state=prev.value,
                       current_state=new.value)
            return True
        self._emit(EventType.TASK_PAUSE_REJECTED, task,
                   reason_code="not_pausable", reason_text=task.state.value)
        return False

    def resume(self, task_id: str) -> bool:
        task = self._require(task_id)
        if task.state is TaskState.PAUSED:
            prev, new = transition_task(task, TaskState.QUEUED, reason_code="resumed")
            self._emit(EventType.TASK_RESUMED, task, previous_state=prev.value,
                       current_state=new.value)
            return True
        self._emit(EventType.TASK_PAUSE_REJECTED, task,
                   reason_code="not_paused", reason_text=task.state.value)
        return False

    # ------------------------------------------------------------------ 一致性
    def validate(self) -> None:
        running = [t for t in self._tasks.values() if t.state is TaskState.RUNNING]
        if len(running) > 1:
            raise QueueInvariantError(f"存在多个 RUNNING 任务: {[t.task_id for t in running]}")
        if running and self._active_id != running[0].task_id:
            raise QueueInvariantError("active_id 与 RUNNING 任务不一致")
        if self._active_id and self._active_id not in self._tasks:
            raise QueueInvariantError("active_id 指向不存在的任务")
        for group, owner in self._mutex_owner.items():
            task = self._tasks.get(owner)
            if task is None or task.state is not TaskState.RUNNING:
                raise QueueInvariantError(f"mutex {group} owner 非 RUNNING: {owner}")
        seen: set[str] = set()
        for t in self._tasks.values():
            if t.dedupe_key and t.state not in TASK_TERMINAL_STATES:
                if t.dedupe_key in seen:
                    raise QueueInvariantError(f"非终态任务重复 dedupe_key: {t.dedupe_key}")
                seen.add(t.dedupe_key)
        if self.pending_count() > self.max_size:
            raise QueueInvariantError("队列非终态任务超过容量")

    # ------------------------------------------------------------------ 内部
    def _require(self, task_id: str) -> Task:
        task = self._tasks.get(task_id)
        if task is None:
            raise QueueError(f"未知 task_id: {task_id}")
        return task

    def _emit(self, event_type: str, task: Task, *, previous_state=None,
              current_state=None, result: str = "", reason_code: str = "",
              reason_text: str = "", payload: dict | None = None) -> None:
        self.journal.append(
            event_type, module="queue", task_id=task.task_id,
            previous_state=previous_state, current_state=current_state,
            result=result, reason_code=reason_code, reason_text=reason_text,
            payload={"task_kind": task.kind.value, **(payload or {})},
        )

    def _emit_reject(self, event_type: str, task: Task, code: str, text: str) -> None:
        self.journal.append(event_type, module="queue", task_id=task.task_id,
                            previous_state=task.state.value,
                            current_state=task.state.value,
                            result="rejected", reason_code=code,
                            reason_text=text)
