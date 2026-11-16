"""阶段 5A：dry-run supervisor 门面（离线执行流程）。

5A 范围：Plan → Task → TaskQueue → TaskExecutor（fake backend + dry-run）→ 事件回放。
**强制 dry_run=True、allow_real=False**；不读取 config 的 dry_run（避免把生产配置
``automation.dry_run=false`` 误当授权），不启动 GUI、不接真实 Agent/游戏。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .adapter import ServiceAdapter
from .converter import plan_fingerprint, plan_to_tasks
from .events import EventType
from .executor import DrainResult, TaskExecutor
from .journal import EventJournal
from .models import (
    Run,
    RunState,
    SupervisorScopeError,
    Task,
    TaskState,
    new_id,
)
from .queue import TaskQueue

__all__ = ["SupervisorRun", "RunSummary", "SupervisorRuntime", "RuntimeStatus"]


@dataclass
class RunSummary:
    run_id: str
    tasks_created: int
    drain: DrainResult
    event_count: int
    events_path: str
    dry_run: bool = True

    def to_dict(self) -> dict:
        return {"run_id": self.run_id, "tasks_created": self.tasks_created,
                "drain": self.drain.to_dict(), "event_count": self.event_count,
                "events_path": self.events_path, "dry_run": self.dry_run}


class SupervisorRun:
    """dry-run supervisor（5A）：只允许离线 fake backend。"""

    def __init__(self, run: Run, journal: Any, queue: TaskQueue,
                 executor: TaskExecutor) -> None:
        if not run.dry_run:
            raise SupervisorScopeError("阶段 5A-5D 只允许 dry_run=True 的 SupervisorRun")
        self.run = run
        self.journal = journal
        self.queue = queue
        self.executor = executor
        self._created = 0

    # ------------------------------------------------------------------ 构造
    @classmethod
    def create_dry_run(
        cls,
        adapter: ServiceAdapter,
        plan_or_tasks: Any,
        journal_path: str | Path,
        *,
        cfg: dict | None = None,
        operator: str = "",
        run_id: str | None = None,
        max_queue_size: int = 100,
        clock=time.time,
    ) -> "SupervisorRun":
        run_id = run_id or new_id("run")
        tasks = cls._as_tasks(plan_or_tasks, run_id)
        run = Run(run_id=run_id, mode="dry_run", dry_run=True, operator=operator,
                  plan_fingerprint=plan_fingerprint(plan_or_tasks)
                  if hasattr(plan_or_tasks, "slots") or isinstance(plan_or_tasks, dict)
                  else "")
        journal = EventJournal(journal_path, run_id=run_id, mode="dry_run", clock=clock)
        queue = TaskQueue(run_id, journal, max_size=max_queue_size, clock=clock)
        executor = TaskExecutor(queue, adapter, journal, run, dry_run=True,
                                allow_real=False, clock=clock)
        sup = cls(run, journal, queue, executor)
        sup._tasks = tasks
        return sup

    @staticmethod
    def _as_tasks(plan_or_tasks: Any, run_id: str) -> list[Task]:
        if isinstance(plan_or_tasks, (list, tuple)):
            tasks = list(plan_or_tasks)
            for t in tasks:
                if not isinstance(t, Task):
                    raise SupervisorScopeError("任务列表必须全部为 Task")
                if t.run_id != run_id:
                    raise SupervisorScopeError("task.run_id 与 run_id 不一致")
            return tasks
        return plan_to_tasks(plan_or_tasks, run_id, dry_run=True)

    # ------------------------------------------------------------------ 执行
    def start(self) -> int:
        self.journal.append(EventType.RUN_STARTED, module="supervisor",
                            payload={"dry_run": True, "operator": self.run.operator,
                                     "schema_version": self.run.schema_version})
        for task in getattr(self, "_tasks", []):
            self.queue.add(task)
            self._created += 1
        return self._created

    def drain(self, *, max_tasks: int | None = None,
              stop_on_unknown: bool = True,
              stop_check: Callable[[], str | None] | None = None) -> DrainResult:
        if not self.run.dry_run:
            raise SupervisorScopeError("5A 运行禁止非 dry-run")
        result = self.executor.drain(max_tasks=max_tasks,
                                     stop_on_unknown=stop_on_unknown,
                                     stop_check=stop_check)
        reason = result.stopped_reason or "drained"
        self.journal.append(EventType.RUN_STOPPED, module="supervisor",
                            result="ok" if not result.stopped_reason else "stopped",
                            reason_code=reason,
                            payload={"executed": result.executed,
                                     "done": result.done, "failed": result.failed,
                                     "blocked": result.blocked,
                                     "unknown_hold": result.unknown_hold})
        from .models import RunState  # noqa: PLC0415

        self.run.state = RunState.STOPPED
        self.run.stopped_at = time.time()
        return result

    # ------------------------------------------------------------------ 观测
    def replay(self) -> list:
        return self.journal.replay()

    def status(self) -> dict:
        return {
            "run": self.run.to_dict(),
            "queue": self.queue.stats().__dict__,
            "event_count": self.journal.seq,
            "events_path": str(getattr(self.journal, "path", "")),
            "dry_run": True,
        }

    def close(self) -> None:
        try:
            self.journal.close()
        except Exception:  # noqa: BLE001
            pass


# ======================================================================
# 阶段 5E：SupervisorRuntime（统一任务执行入口；本阶段强制 dry-run）
# ======================================================================
@dataclass
class RuntimeStatus:
    run_id: str
    mode: str
    dry_run: bool
    state: str
    queue: dict
    safety: dict
    unknown_hold: int
    stopped_reason: str = ""

    def to_dict(self) -> dict:
        return {"run_id": self.run_id, "mode": self.mode, "dry_run": self.dry_run,
                "state": self.state, "queue": self.queue, "safety": self.safety,
                "unknown_hold": self.unknown_hold,
                "stopped_reason": self.stopped_reason}


class SupervisorRuntime:
    """统一入口：GUI/CLI → SupervisorRuntime → TaskQueue → Executor → Services。

    5E 安全约束：
    * ``dry_run=True`` 且 ``allow_real=False`` 恒成立（真实提交权限关闭）；
    * 仅 OBSERVE/ENFORCE 可执行（均为 dry-run）；OFF 拒绝启动；
    * 异常停止调用 ModeController.trigger_safety_stop（降级+锁定），不自动恢复。
    """

    def __init__(self, *, run: Run, journal: Any, queue: TaskQueue,
                 executor: TaskExecutor, mode_controller: Any, ledger: Any = None,
                 stop_controller: Any = None, logger: Callable | None = None) -> None:
        if not run.dry_run:
            raise SupervisorScopeError("5E 只允许 dry_run=True 的 SupervisorRuntime")
        self.run = run
        self.journal = journal
        self.queue = queue
        self.executor = executor
        self.mode_controller = mode_controller
        self.ledger = ledger
        self.stop_controller = stop_controller
        self.logger = logger or (lambda msg, level="info": None)
        self._tasks: list[Task] = []
        self._started = False
        self._stopped_reason = ""
        self._drain_result = None

    # ------------------------------------------------------------------ 构造
    @classmethod
    def create(cls, *, adapter: ServiceAdapter, plan_or_tasks: Any,
               cfg: dict | None = None, store_dir: str | Path,
               mode_controller: Any, operator: str = "", run_id: str | None = None,
               ledger: Any = None, stop_controller: Any = None,
               logger: Callable | None = None, clock=time.time) -> "SupervisorRuntime":
        from .checkpoint import CheckpointStore  # noqa: PLC0415
        from .hooks import CheckpointSubmitHooks  # noqa: PLC0415

        run_id = run_id or new_id("run")
        run = Run(run_id=run_id, mode="dry_run", dry_run=True, operator=operator,
                  plan_fingerprint="")
        store = CheckpointStore(run, Path(store_dir), fsync=True, lock=False)
        store.recover()
        journal = store.wal
        queue = TaskQueue(run_id, journal, max_size=100)
        tasks = cls._tasks_from(plan_or_tasks, run_id)
        # 5E：hooks 走 CheckpointStore + 统一 SafetyLedger；真实提交仍被 allow_real=False 阻断
        executor = TaskExecutor(queue, adapter, journal, run, dry_run=True,
                                allow_real=False, store=store,
                                hooks_factory=lambda op: CheckpointSubmitHooks(
                                    store, op, ledger=ledger))
        rt = cls(run=run, journal=journal, queue=queue, executor=executor,
                 mode_controller=mode_controller, ledger=ledger,
                 stop_controller=stop_controller, logger=logger)
        rt._tasks = tasks
        rt.store = store
        return rt

    @staticmethod
    def _tasks_from(plan_or_tasks: Any, run_id: str) -> list[Task]:
        if isinstance(plan_or_tasks, (list, tuple)):
            tasks = list(plan_or_tasks)
            for t in tasks:
                if not isinstance(t, Task):
                    raise SupervisorScopeError("任务列表必须全部为 Task")
                if t.run_id != run_id:
                    raise SupervisorScopeError("task.run_id 与 run_id 不一致")
            return tasks
        from .converter import plan_to_tasks  # noqa: PLC0415

        return plan_to_tasks(plan_or_tasks, run_id, dry_run=True)

    # ------------------------------------------------------------------ 生命周期
    def start(self) -> int:
        if self._started:
            raise SupervisorScopeError("SupervisorRuntime 已启动（禁止双执行器）")
        mode = self.mode_controller.state.mode
        from .modes import SupervisorMode  # noqa: PLC0415

        if mode is SupervisorMode.OFF:
            raise SupervisorScopeError("模式 OFF：拒绝启动 Supervisor")
        if getattr(self.mode_controller.state, "needs_unlock", False):
            raise SupervisorScopeError("安全锁未解除：拒绝启动 Supervisor")
        if self.run.dry_run is False:
            raise SupervisorScopeError("5E 不允许真实执行")
        self.mode_controller.mark_running()
        self._started = True
        self.journal.append(EventType.RUN_STARTED, module="supervisor_runtime",
                            payload={"mode": mode.value, "dry_run": True,
                                     "operator": self.run.operator,
                                     "task_count": len(self._tasks)})
        for task in self._tasks:
            self.queue.add(task)
        self.logger(f"Supervisor 启动（{mode.value} / dry-run，任务 {len(self._tasks)}）",
                    "ok")
        return len(self._tasks)

    def drain(self, *, max_tasks: int | None = None,
              stop_on_unknown: bool = True) -> DrainResult:
        if not self._started:
            raise SupervisorScopeError("SupervisorRuntime 未启动")
        stop_reason: list[str] = []

        def stop_check() -> str | None:
            if self.stop_controller is not None:
                try:
                    verdict = self.stop_controller.check()
                    if verdict.stop:
                        stop_reason.append(verdict.reason_code)
                        return verdict.reason_code
                except Exception as exc:  # noqa: BLE001 - 看门狗异常按停止处理
                    stop_reason.append(f"watchdog_error:{exc}")
                    return "watchdog_error"
            return None

        result = self.executor.drain(max_tasks=max_tasks,
                                     stop_on_unknown=stop_on_unknown,
                                     stop_check=stop_check)
        if result.stopped_reason or stop_reason:
            reason = result.stopped_reason or stop_reason[0]
            self._stopped_reason = reason
            self.mode_controller.trigger_safety_stop(reason)
            self.journal.append(EventType.RUN_STOPPED_SAFETY, module="supervisor_runtime",
                                result="stopped", reason_code=reason)
        else:
            self.journal.append(EventType.RUN_STOPPED, module="supervisor_runtime",
                                result="ok", reason_code="drained")
        self._drain_result = result
        return result

    def stop(self, reason: str = "manual", *, clean: bool = True) -> None:
        """停止：manual/clean 可清理 dirty；异常/安全停止保持锁定。"""
        self._stopped_reason = reason
        if clean and reason in ("manual", "drained"):
            self.mode_controller.mark_clean()
        else:
            self.mode_controller.trigger_safety_stop(reason)
        self.journal.append(EventType.RUN_STOPPED, module="supervisor_runtime",
                            result="stopped", reason_code=reason)
        self._started = False

    def pause(self) -> None:
        self._started = False
        self.journal.append(EventType.RUN_STOPPED, module="supervisor_runtime",
                            result="paused", reason_code="paused")

    def unlock(self, *, operator: str, reason: str) -> None:
        self.mode_controller.unlock(operator=operator, reason=reason)
        if self.ledger is not None:
            try:
                self.ledger.unlock(operator=operator, reason=reason)
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------ 观测
    @property
    def is_running(self) -> bool:
        return self._started

    def status(self) -> RuntimeStatus:
        stats = self.queue.stats()
        safety = self.ledger.status() if self.ledger is not None else {}
        unknown_hold = sum(1 for t in self.queue.tasks()
                           if t.state is TaskState.UNKNOWN_HOLD)
        return RuntimeStatus(
            run_id=self.run.run_id, mode=self.mode_controller.state.mode.value,
            dry_run=True, state="running" if self._started else "stopped",
            queue={"total": stats.total, "queued": stats.queued,
                   "running": stats.running, "done": stats.done,
                   "failed": stats.failed, "blocked": stats.blocked,
                   "unknown_hold": stats.unknown_hold},
            safety=safety, unknown_hold=unknown_hold,
            stopped_reason=self._stopped_reason)

    def close(self) -> None:
        try:
            if getattr(self, "store", None) is not None:
                self.store.close()
            else:
                self.journal.close()
        except Exception:  # noqa: BLE001
            pass
