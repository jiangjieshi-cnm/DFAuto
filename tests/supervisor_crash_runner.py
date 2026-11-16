"""测试辅助：在 5B 离线 fake-backend 路径上模拟进程崩溃（os._exit）。

仅供 tests/test_supervisor_checkpoint.py 以子进程方式调用；不启动游戏/Agent，不触真实键鼠。
用法: python tests/supervisor_crash_runner.py <dir> <crash_point>
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from dfauto.supervisor import (  # noqa: E402
    CheckpointStore, CheckpointSubmitHooks, Run, ServiceAdapter, Task,
    TaskExecutor, TaskKind, TaskQueue,
)
from services_fakes import FakeBuyBackend  # noqa: E402


class CrashHooks(CheckpointSubmitHooks):
    def __init__(self, store, operation, point: str) -> None:
        super().__init__(store, operation)
        self.point = point

    def before_submit(self, **kwargs):
        if self.point == "before_submitting":
            os._exit(17)
        super().before_submit(**kwargs)
        if self.point == "after_submitting":
            os._exit(17)

    def after_submit(self, **kwargs):
        super().after_submit(**kwargs)
        if self.point == "after_submitted":
            os._exit(17)


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: supervisor_crash_runner.py <dir> <point>")
        return 2
    out_dir = Path(sys.argv[1])
    point = sys.argv[2]
    run = Run(run_id="run_crash", mode="real", dry_run=False)
    store = CheckpointStore(run, out_dir, fsync=True, lock=False)
    queue = TaskQueue(run.run_id, store.wal, max_size=10)
    task = Task(task_id="task_crash", run_id=run.run_id, kind=TaskKind.BUY,
                payload={"name": "冷却液", "qty": 1, "max_unit_price": 500,
                         "max_total": 500}, attempts=0)
    queue.add(task)
    backend = FakeBuyBackend()
    adapter = ServiceAdapter({"buy": backend}, dry_run=False,
                             business_allow={"buy": True})
    executor = TaskExecutor(queue, adapter, store.wal, run, dry_run=False,
                            allow_real=True, store=store,
                            hooks_factory=lambda op: CrashHooks(store, op, point))
    record = executor.execute_next(confirm_real=True)
    print("completed-without-crash", record.to_dict() if record else None)
    store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
