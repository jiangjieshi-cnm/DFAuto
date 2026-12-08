"""阶段 5A：dry-run supervisor 门面（离线执行流程）。

5A 范围：Plan → Task → TaskQueue → TaskExecutor（fake backend + dry-run）→ 事件回放。

实战（2026-11-18 起）：是否真实提交由 ``config.live_enabled(cfg)`` 决定
（``safety.live_trading`` + ``automation.dry_run=false``）。dry-run 仍是默认；
真实模式下 ``allow_real=True``，提交权限由 Service 层的 SubmitGate 逐项授权键
与 Safety 预算共同把关。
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
    """Supervisor 运行门面：dry_run=True 默认；真实模式由 live 授权进入。"""

    def __init__(self, run: Run, journal: Any, queue: TaskQueue,
                 executor: TaskExecutor) -> None:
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
    def start(self, *, offset: int = 0) -> int:
        """把任务入队；``offset`` 用于 ASSIST 分段续跑（跳过已推进过的前 N 个任务）。"""
        self.journal.append(EventType.RUN_STARTED, module="supervisor",
                            payload={"dry_run": bool(self.run.dry_run),
                                     "operator": self.run.operator,
                                     "schema_version": self.run.schema_version,
                                     "offset": int(offset)})
        tasks = list(getattr(self, "_tasks", []))
        for task in tasks[max(0, int(offset)):]:
            self.queue.add(task)
            self._created += 1
        return self._created

    def drain(self, *, max_tasks: int | None = None,
              stop_on_unknown: bool = True,
              stop_check: Callable[[], str | None] | None = None) -> DrainResult:
        result = self.executor.drain(max_tasks=max_tasks,
                                     stop_on_unknown=stop_on_unknown,
                                     stop_check=stop_check,
                                     confirm_real=not self.run.dry_run)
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
            "dry_run": bool(self.run.dry_run),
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

    安全约束（2026-11-18 调整）：
    * dry-run 为默认；真实模式由 ``config.live_enabled(cfg)`` 打开，
      此时 ``executor.allow_real=True`` 且 drain 传 ``confirm_real=True``；
    * 仅 OBSERVE/ENFORCE 可执行；OFF 拒绝启动；
    * 真实模式下必须处于 ENFORCE 且未锁定，否则拒绝启动；
    * 异常停止调用 ModeController.trigger_safety_stop（降级+锁定），不自动恢复。
    """

    def __init__(self, *, run: Run, journal: Any, queue: TaskQueue,
                 executor: TaskExecutor, mode_controller: Any, ledger: Any = None,
                 stop_controller: Any = None, logger: Callable | None = None) -> None:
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
               logger: Callable | None = None, clock=time.time,
               dry_run: bool | None = None) -> "SupervisorRuntime":
        from .checkpoint import CheckpointStore  # noqa: PLC0415
        from .hooks import CheckpointSubmitHooks  # noqa: PLC0415

        if dry_run is None:
            from ..config import live_enabled  # noqa: PLC0415

            dry_run = not live_enabled(cfg or {})
        dry_run = bool(dry_run)
        run_id = run_id or new_id("run")
        run = Run(run_id=run_id, mode="dry_run" if dry_run else "real",
                  dry_run=dry_run, operator=operator, plan_fingerprint="")
        store = CheckpointStore(run, Path(store_dir), fsync=True, lock=False)
        store.recover()
        journal = store.wal
        queue = TaskQueue(run_id, journal, max_size=100)
        tasks = cls._tasks_from(plan_or_tasks, run_id, dry_run=dry_run)
        # 真实模式下 allow_real=True：提交能否真正发生仍由 SubmitGate 的
        # 逐项授权键 + Safety 预算裁决（dry-run 默认不开）。
        executor = TaskExecutor(queue, adapter, journal, run, dry_run=dry_run,
                                allow_real=not dry_run, store=store,
                                hooks_factory=lambda op: CheckpointSubmitHooks(
                                    store, op, ledger=ledger))
        rt = cls(run=run, journal=journal, queue=queue, executor=executor,
                 mode_controller=mode_controller, ledger=ledger,
                 stop_controller=stop_controller, logger=logger)
        rt._tasks = tasks
        rt.store = store
        return rt

    @staticmethod
    def _tasks_from(plan_or_tasks: Any, run_id: str,
                    *, dry_run: bool = True) -> list[Task]:
        if isinstance(plan_or_tasks, (list, tuple)):
            tasks = list(plan_or_tasks)
            for t in tasks:
                if not isinstance(t, Task):
                    raise SupervisorScopeError("任务列表必须全部为 Task")
                if t.run_id != run_id:
                    raise SupervisorScopeError("task.run_id 与 run_id 不一致")
            return tasks
        from .converter import plan_to_tasks  # noqa: PLC0415

        return plan_to_tasks(plan_or_tasks, run_id, dry_run=dry_run)

    # ------------------------------------------------------------------ 生命周期
    def start(self, *, offset: int = 0) -> int:
        """入队并启动；``offset`` 用于 ASSIST 分段续跑（跳过已推进的前 N 个任务）。"""
        if self._started:
            raise SupervisorScopeError("SupervisorRuntime 已启动（禁止双执行器）")
        mode = self.mode_controller.state.mode
        from .modes import SupervisorMode  # noqa: PLC0415

        if mode is SupervisorMode.OFF:
            raise SupervisorScopeError("模式 OFF：拒绝启动 Supervisor")
        if getattr(self.mode_controller.state, "needs_unlock", False):
            raise SupervisorScopeError("安全锁未解除：拒绝启动 Supervisor")
        if not self.run.dry_run and mode is not SupervisorMode.ENFORCE:
            raise SupervisorScopeError("真实模式必须在 ENFORCE 下运行（当前不是 ENFORCE）")
        offset = max(0, int(offset))
        tasks = self._tasks[offset:]
        self.mode_controller.mark_running()
        self._started = True
        self.journal.append(EventType.RUN_STARTED, module="supervisor_runtime",
                            payload={"mode": mode.value, "dry_run": bool(self.run.dry_run),
                                     "operator": self.run.operator,
                                     "task_count": len(tasks), "offset": offset})
        for task in tasks:
            self.queue.add(task)
        self.logger(f"Supervisor 启动（{mode.value} / "
                    f"{'dry-run' if self.run.dry_run else 'LIVE 真实提交'}，任务 {len(tasks)}"
                    + (f"，从第 {offset + 1} 个续跑" if offset else "") + "）", "ok")
        return len(tasks)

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
                                     stop_check=stop_check,
                                     confirm_real=not self.run.dry_run)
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

    @property
    def planned_tasks(self) -> list[Task]:
        """本次运行的计划任务（``start()`` 之前就在，队列里还没有）.

        审计/报告要用任务清单时读这里：``start()`` 才把 ``_tasks`` 逐个 add 进
        ``queue``，所以在 start 之前读 ``queue.tasks()`` 永远是空列表
        （2026-11-22 full_econ 两次实跑的报告因此丢了任务级记录）。
        """
        return list(getattr(self, "_tasks", []) or [])

    def status(self) -> RuntimeStatus:
        stats = self.queue.stats()
        safety = self.ledger.status() if self.ledger is not None else {}
        unknown_hold = sum(1 for t in self.queue.tasks()
                           if t.state is TaskState.UNKNOWN_HOLD)
        return RuntimeStatus(
            run_id=self.run.run_id, mode=self.mode_controller.state.mode.value,
            dry_run=bool(self.run.dry_run), state="running" if self._started else "stopped",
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
