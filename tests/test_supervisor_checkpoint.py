"""阶段 5B 测试：WAL/快照/修复/恢复/提交钩子/幂等/预算（全部离线 fake backend）。"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from dfauto.supervisor import (  # noqa: E402
    CheckpointError, CheckpointStore, CheckpointSubmitHooks, CorruptionError,
    EventJournal, EventType, IdempotencyError, JournalLockedError, OperationState,
    Run, ServiceAdapter, Task, TaskExecutor, TaskKind, TaskQueue, TaskState,
)
from services_fakes import FakeBuyBackend  # noqa: E402

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        PASS.append(name)
    else:
        FAIL.append(f"{name} :: {detail}")


def make_run(*, dry_run=False) -> Run:
    return Run(run_id="run_cp", mode="real" if not dry_run else "dry_run",
               dry_run=dry_run)


def make_task(task_id="t1") -> Task:
    return Task(task_id=task_id, run_id="run_cp", kind=TaskKind.BUY,
                payload={"name": "冷却液", "qty": 1, "max_unit_price": 500,
                         "max_total": 500})


def build_real_path(tmp: Path, *, lock=False):
    run = make_run()
    store = CheckpointStore(run, tmp, fsync=True, lock=lock)
    queue = TaskQueue(run.run_id, store.wal, max_size=10)
    task = make_task()
    queue.add(task)
    backend = FakeBuyBackend()
    adapter = ServiceAdapter({"buy": backend}, dry_run=False,
                             business_allow={"buy": True})
    executor = TaskExecutor(queue, adapter, store.wal, run, dry_run=False,
                            allow_real=True, store=store,
                            hooks_factory=lambda op: CheckpointSubmitHooks(store, op))
    return run, store, queue, task, backend, executor


def test_wal_basics() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        run = make_run()
        store = CheckpointStore(run, Path(tmp), fsync=True)
        store.append(EventType.RUN_STARTED, module="test", payload={"a": 1})
        store.append(EventType.TASK_CREATED, module="test", task_id="t1")
        check("WAL fsync 调用", store.wal.fsync_count >= 2, str(store.wal.fsync_count))
        events = store.wal.replay()[0]
        check("WAL 事件数", len(events) == 2 and events[0].seq == 1)
        store.save_snapshot()
        check("快照生成", (Path(tmp) / "snapshot.json").exists())
        store.close()
        store2 = CheckpointStore(make_run(), Path(tmp), fsync=False, lock=False)
        report = store2.recover()
        check("快照+WAL 恢复无损坏", not report.needs_human and not report.repaired,
              str(report.to_dict()))
        store2.close()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        run = make_run()
        s = CheckpointStore(run, Path(tmp), fsync=True)
        s.append(EventType.RUN_STARTED, module="t")
        s.close()
        # 末尾半行 → 截断修复
        wal = Path(tmp) / "journal.wal.jsonl"
        with wal.open("ab") as fh:
            fh.write(b'{"event": "broken"')
        s2 = CheckpointStore(make_run(), Path(tmp), fsync=True, lock=False)
        rep = s2.recover()
        check("末尾半行修复", rep.repaired and not rep.needs_human, str(rep.to_dict()))
        s2.close()


def test_corruption_and_lock() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        run = make_run()
        s = CheckpointStore(run, Path(tmp), fsync=True)
        for i in range(3):
            s.append(EventType.TASK_CREATED, module="t", task_id=f"t{i}")
        s.close()
        wal = Path(tmp) / "journal.wal.jsonl"
        lines = wal.read_text(encoding="utf-8").splitlines()
        # 篡改中间行 CRC
        lines[1] = lines[1].replace('"crc":"', '"crc":"0', 1)
        wal.write_text("\n".join(lines) + "\n", encoding="utf-8")
        s2 = CheckpointStore(make_run(), Path(tmp), fsync=True, lock=False)
        rep = s2.recover()
        check("中段损坏→人工处理", rep.needs_human and rep.errors, str(rep.to_dict()))
        s2.close()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        s1 = CheckpointStore(make_run(), Path(tmp), fsync=True, lock=True)
        try:
            CheckpointStore(make_run(), Path(tmp), fsync=True, lock=True)
            check("单写者锁", False)
        except JournalLockedError:
            check("单写者锁", True)
        s1.close()
        s3 = CheckpointStore(make_run(), Path(tmp), fsync=True, lock=True)
        check("释放后可重新打开", s3 is not None)
        s3.close()


def test_recovery_intent_requeue() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        run = make_run()
        store = CheckpointStore(run, Path(tmp), fsync=True, lock=False)
        queue = TaskQueue(run.run_id, store.wal)
        task = make_task()
        queue.add(task)
        op = store.begin_operation(task, business="buy", action="market_buy",
                                   payload=task.payload, cost=100)
        # 模拟：task RUNNING、operation INTENT、进程崩溃
        from dfauto.supervisor.models import transition_task
        queue.claim_next()
        store.record_task(task, EventType.TASK_STARTED, module="executor",
                          current_state=task.state.value)
        store.close()
        store2 = CheckpointStore(make_run(), Path(tmp), fsync=True, lock=False)
        rep = store2.recover()
        check("INTENT 恢复为可重试", not rep.needs_human
              and any(d["action"] == "requeue" for d in rep.decisions),
              str(rep.to_dict()))
        check("operation ABORTED",
              store2.operations[op.operation_id].state is OperationState.ABORTED)
        check("task READY", store2.tasks[task.task_id].state is TaskState.READY)
        store2.close()


def test_hooks_real_fake_backend() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        run, store, queue, task, backend, ex = build_real_path(Path(tmp))
        rec = ex.execute_next(confirm_real=True)
        check("5B 真实路径任务 DONE", rec is not None and rec.task_state == "done",
              str(rec))
        check("fake backend 提交仅一次", backend.submit_count == 1)
        ops = list(store.operations.values())
        check("operation 终态 VERIFIED_OK",
              len(ops) == 1 and ops[0].state is OperationState.VERIFIED_OK,
              str([o.state.value for o in ops]))
        check("预算提交计入 spent", store.budgets["spent"] == 100
              and store.budgets["reserved"] == 0, str(store.budgets))
        types = [e.event_type for e in store.wal.replay()[0]]
        check("事件包含 SUBMITTING/验证",
              EventType.OPERATION_STATE_CHANGED in types and EventType.BUDGET_COMMITTED in types)
        store.close()


def test_idempotency() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        run, store, queue, task, backend, ex = build_real_path(Path(tmp))
        ex.execute_next(confirm_real=True)
        op = list(store.operations.values())[0]
        hooks = CheckpointSubmitHooks(store, op)
        try:
            hooks.before_submit(business="buy", action="market_buy",
                                payload=task.payload, cost=100)
            check("已完成 operation 禁止再次提交", False)
        except IdempotencyError:
            check("已完成 operation 禁止再次提交", True)
        # 同幂等键再次 begin 也应拒绝
        try:
            store.begin_operation(task, business="buy", action="market_buy",
                                  payload=task.payload, cost=100)
            check("同幂等键重复 create 拒绝", False)
        except IdempotencyError:
            check("同幂等键重复 create 拒绝", True)
        store.close()


def test_crash_recovery_subprocess() -> None:
    runner = ROOT / "tests" / "supervisor_crash_runner.py"
    cases = {
        "before_submitting": ("requeue", "aborted"),
        "after_submitting": ("hold_unknown", "submitting"),
        "after_submitted": ("hold_unknown", "submitted"),
    }
    for point, (expect_action, expect_state) in cases.items():
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            proc = subprocess.run([sys.executable, str(runner), tmp, point],
                                  capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=120)
            check(f"崩溃点 {point} 子进程退出", proc.returncode == 17,
                  f"rc={proc.returncode} {proc.stderr[-200:]}")
            store = CheckpointStore(make_run(), Path(tmp), fsync=True, lock=False)
            rep = store.recover()
            actions = [d["action"] for d in rep.decisions]
            check(f"崩溃点 {point} 恢复决策", expect_action in actions, str(rep.to_dict()))
            if point == "before_submitting":
                check("提交前崩溃无需人工", not rep.needs_human)
                check("提交前崩溃未发生提交",
                      all(t.state is not OperationState.SUBMITTING
                          for t in store.operations.values()))
            else:
                check(f"崩溃点 {point} 需人工", rep.needs_human)
                states = [o.state.value for o in store.operations.values()]
                check(f"崩溃点 {point} operation 状态 {expect_state}",
                      expect_state in states, str(states))
                calls = [e for e in store.wal.replay()[0]
                         if e.event_type == EventType.ADAPTER_CALLED]
                check(f"崩溃点 {point} 不自动重放", len(calls) == 1,
                      f"adapter_called={len(calls)}")
            store.close()


def test_budget_and_snapshot_reload() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        run = make_run()
        store = CheckpointStore(run, Path(tmp), fsync=True, lock=False)
        task = make_task()
        task.attempts = 1
        op = store.begin_operation(task, business="buy", action="market_buy",
                                   payload=task.payload, cost=250)
        store.reserve_budget(op, 250)
        store.save_snapshot()
        store.close()
        s2 = CheckpointStore(make_run(), Path(tmp), fsync=True, lock=False)
        s2.recover()
        check("预算快照恢复", s2.budgets["reserved"] == 250, str(s2.budgets))
        check("预算预留恢复", s2.reservations.get(op.operation_id) == 250)
        s2.close()


def main() -> int:
    test_wal_basics()
    test_corruption_and_lock()
    test_recovery_intent_requeue()
    test_hooks_real_fake_backend()
    test_idempotency()
    test_crash_recovery_subprocess()
    test_budget_and_snapshot_reload()
    print(f"[test_supervisor_checkpoint] pass={len(PASS)} fail={len(FAIL)}")
    for f in FAIL:
        print("  FAIL:", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
