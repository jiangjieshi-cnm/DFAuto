"""Auditable Plan -> Task batch scheduler (phase 6).

The actual execution remains SupervisorRuntime + ServiceAdapter + SubmitGate.
This module only makes the plan/task boundary explicit and deterministic.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable

from dfauto.supervisor.converter import plan_fingerprint, plan_to_tasks
from dfauto.supervisor.models import Task, new_id
from dfauto.supervisor.runtime import SupervisorRuntime


@dataclass(frozen=True)
class TaskBatch:
    run_id: str
    plan_fingerprint: str
    tasks: tuple[Task, ...]
    created_at: float = 0.0

    @property
    def count(self) -> int:
        return len(self.tasks)

    def to_dict(self) -> dict:
        return {"run_id": self.run_id, "plan_fingerprint": self.plan_fingerprint,
                "task_count": self.count,
                "tasks": [{"task_id": t.task_id, "kind": t.kind.value,
                           "dedupe_key": t.dedupe_key} for t in self.tasks],
                "created_at": self.created_at}


def build_task_batch(plan: Any, *, run_id: str | None = None,
                     task_id_factory: Callable[[str], str] = new_id) -> TaskBatch:
    """Convert a Plan into a deterministic task batch (dry-run only)."""
    rid = run_id or new_id("run")
    tasks = plan_to_tasks(plan, rid, dry_run=True, task_id_factory=task_id_factory)
    return TaskBatch(run_id=rid, plan_fingerprint=plan_fingerprint(plan),
                     tasks=tuple(tasks), created_at=time.time())


def create_runtime_for_plan(*, plan: Any, adapter: Any, store_dir: Any,
                            mode_controller: Any, cfg: dict | None = None,
                            operator: str = "scheduler", run_id: str | None = None,
                            task_id_factory: Callable[[str], str] = new_id,
                            ) -> tuple[SupervisorRuntime, TaskBatch]:
    """Build a dry-run SupervisorRuntime from a Plan and its auditable batch."""
    batch = build_task_batch(plan, run_id=run_id, task_id_factory=task_id_factory)
    runtime = SupervisorRuntime.create(
        adapter=adapter, plan_or_tasks=list(batch.tasks), cfg=cfg,
        store_dir=store_dir, mode_controller=mode_controller,
        operator=operator, run_id=batch.run_id)
    runtime.run.plan_fingerprint = batch.plan_fingerprint
    return runtime, batch
