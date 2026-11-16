"""阶段 5A 执行器/适配器/运行时测试：fake backend + dry-run，零真实提交。"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from dfauto.supervisor import (  # noqa: E402
    EventJournal, EventType, Run, ServiceAdapter, SupervisorRun, Task, TaskExecutor,
    TaskKind, TaskQueue, TaskState, AdapterError,
)
from dfauto.supervisor.models import SupervisorScopeError, new_id  # noqa: E402
from services_fakes import FakeBuyBackend  # noqa: E402

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        PASS.append(name)
    else:
        FAIL.append(f"{name} :: {detail}")


def make_run(run_id="run_exec") -> Run:
    return Run(run_id=run_id, dry_run=True)


def make_task(tid="t1", *, kind=TaskKind.BUY, payload=None) -> Task:
    return Task(task_id=tid, run_id="run_exec", kind=kind,
                payload=payload or {"name": "冷却液", "qty": 1,
                                    "max_unit_price": 500, "max_total": 500})


def build_executor(tmp: Path, backend, *, task=None, dry_run=True,
                   allow_real=False, confirm_real=False, store=None,
                   hooks_factory=None):
    run = make_run()
    journal = EventJournal(tmp / "events.jsonl", run_id=run.run_id)
    queue = TaskQueue(run.run_id, journal, max_size=10)
    task = task or make_task()
    queue.add(task)
    adapter = ServiceAdapter({"buy": backend}, dry_run=dry_run,
                             business_allow={"buy": True})
    executor = TaskExecutor(queue, adapter, journal, run, dry_run=dry_run,
                            allow_real=allow_real, store=store,
                            hooks_factory=hooks_factory)
    return run, journal, queue, task, executor


def test_adapter_dryrun_zero_submit() -> None:
    backend = FakeBuyBackend()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        run, journal, queue, task, ex = build_executor(Path(tmp), backend)
        rec = ex.execute_next()
        check("dry-run 正常执行", rec is not None and rec.task_state == "done", str(rec))
        check("dry-run 零真实提交", backend.submit_count == 0)
        check("dry-run 记录 submitted=False", rec.submitted is False)
        events = journal.replay()
        check("dry-run 事件序列",
              events and events[0].event_type == EventType.TASK_CREATED
              and any(e.event_type == EventType.TASK_STARTED for e in events))
        check("dry-run 全事件 submitted=False",
              all(e.submitted is False for e in events))
        check("dry-run 事件可回放", len(events) >= 4)
        check("队列终态 DONE", queue.get(task.task_id).state is TaskState.DONE)


def test_adapter_status_mapping() -> None:
    # BLOCKED：超预算
    b = FakeBuyBackend()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        t = make_task(payload={"name": "x", "qty": 1, "max_unit_price": 1, "max_total": 0})
        _, _, _, _, ex = build_executor(Path(tmp), b, task=t)
        rec = ex.execute_next()
        check("adapter BLOCKED 传播", rec is not None and rec.task_state == "blocked", str(rec))
    # FAILED：确认弹窗未出现（dry-run 不提交）
    b = FakeBuyBackend(); b.prepare_result = {"dialog_open": False}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        _, _, _, _, ex = build_executor(Path(tmp), b)
        rec = ex.execute_next()
        check("adapter FAILED 传播", rec is not None and rec.task_state == "failed", str(rec))
        check("失败路径零提交", b.submit_count == 0)
    # UNKNOWN：价格未校准
    b = FakeBuyBackend(); b.quote_result = {"unit_price": None, "reason": "uncalibrated"}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        _, _, _, _, ex = build_executor(Path(tmp), b)
        rec = ex.execute_next()
        check("adapter UNKNOWN → UNKNOWN_HOLD",
              rec is not None and rec.task_state == "unknown_hold", str(rec))
        check("UNKNOWN 零提交", b.submit_count == 0)


def test_serial_and_drain() -> None:
    backend = FakeBuyBackend()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        run = make_run()
        journal = EventJournal(Path(tmp) / "e.jsonl", run_id=run.run_id)
        queue = TaskQueue(run.run_id, journal)
        for i in range(3):
            queue.add(Task(task_id=f"t{i}", run_id=run.run_id, kind=TaskKind.BUY,
                           payload={"name": f"i{i}", "qty": 1, "max_unit_price": 1,
                                    "max_total": 0},
                           priority=i))
        adapter = ServiceAdapter({"buy": backend}, dry_run=True)
        ex = TaskExecutor(queue, adapter, journal, run, dry_run=True)
        drain = ex.drain(max_tasks=2)
        check("drain 限流 2 个", drain.executed == 2, str(drain.to_dict()))
        check("drain 未执行任务仍 QUEUED",
              sum(1 for t in queue.tasks() if t.state is TaskState.QUEUED) == 1)
        drain2 = ex.drain()
        check("drain 继续执行剩余", drain2.executed == 1)
        check("drain 总数=3", drain.executed + drain2.executed == 3)

    # 串行忙保护
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        run = make_run()
        journal = EventJournal(Path(tmp) / "e.jsonl", run_id=run.run_id)
        queue = TaskQueue(run.run_id, journal)
        queue.add(make_task())
        ex = TaskExecutor(queue, ServiceAdapter({"buy": FakeBuyBackend()}, dry_run=True),
                          journal, run, dry_run=True)
        # 手工模拟执行中（execute_next 内部 _executing 在任务结束前不可重入）
        ex._executing = True  # noqa: SLF001 - 测试串行保护
        try:
            ex.execute_next()
            check("执行器并发拒绝", False)
        except Exception as exc:  # noqa: BLE001
            from dfauto.supervisor import ExecutorBusyError
            check("执行器并发拒绝", isinstance(exc, ExecutorBusyError))
        finally:
            ex._executing = False


def test_runtime_dryrun_and_scope() -> None:
    # 运行时用任务列表（不依赖 Plan 构造）
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        backend = FakeBuyBackend()
        adapter = ServiceAdapter({"buy": backend}, dry_run=True)
        run = SupervisorRun.create_dry_run(
            adapter, [], Path(tmp) / "events.jsonl", run_id="run_rt",
            cfg={"automation": {"dry_run": False}})  # 生产配置为 false 也不得实跑
        check("运行时默认 dry-run", run.run.dry_run is True)
        run._tasks = [Task(task_id="rt1", run_id="run_rt", kind=TaskKind.BUY,
                           payload={"name": "x", "qty": 1, "max_unit_price": 500,
                                    "max_total": 500})]  # noqa: SLF001
        n = run.start()
        check("运行时创建任务", n == 1)
        result = run.drain()
        check("运行时 dry-run 完成", result.done == 1 and result.unknown_hold == 0,
              str(result.to_dict()))
        check("运行时零真实提交", backend.submit_count == 0)
        check("运行时事件 submitted=False",
              all(e.submitted is False for e in run.replay()))
        check("运行时状态可查询", run.status()["dry_run"] is True)
        run.close()


def test_real_path_blocked_by_runtime_policy() -> None:
    # 即使 fake adapter 报告 submitted=True，运行时（allow_real=False）也必须阻断
    class SubmittedAdapter:
        def run(self, task, *, dry_run=None, hooks=None, confirm=False):
            from dfauto.supervisor import AdapterOutcome
            return AdapterOutcome("ok", "fake submitted", submitted=True, data={})

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        run = make_run()
        journal = EventJournal(Path(tmp) / "e.jsonl", run_id=run.run_id)
        queue = TaskQueue(run.run_id, journal)
        queue.add(make_task())
        ex = TaskExecutor(queue, SubmittedAdapter(), journal, run, dry_run=True,
                          allow_real=False)
        rec = ex.execute_next()
        check("运行时阻断真实提交", rec is not None and rec.skipped_real_submit
              and rec.task_state == "unknown_hold", str(rec))
        check("阻断事件记录", any(e.event_type == EventType.REAL_SUBMIT_BLOCKED
                                  for e in journal.replay()))


def test_adapter_unsupported() -> None:
    adapter = ServiceAdapter({"buy": FakeBuyBackend()}, dry_run=True)
    t = Task(task_id="x", run_id="r", kind=TaskKind.RECONCILE, payload={})
    try:
        out = adapter.run(t)
        check("不支持类型显式返回", out.status == "unsupported")
    except Exception as exc:  # noqa: BLE001
        check("不支持类型显式返回", False, repr(exc))


def main() -> int:
    test_adapter_dryrun_zero_submit()
    test_adapter_status_mapping()
    test_serial_and_drain()
    test_runtime_dryrun_and_scope()
    test_real_path_blocked_by_runtime_policy()
    test_adapter_unsupported()
    print(f"[test_supervisor_executor] pass={len(PASS)} fail={len(FAIL)}")
    for f in FAIL:
        print("  FAIL:", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
