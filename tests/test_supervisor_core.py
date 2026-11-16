"""阶段 5A 核心测试：模型/状态机/事件/基础日志/转换/串行队列（离线、无 IO 设备）。"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from dfauto.models import CraftOption, Material, MaterialNeed, Plan  # noqa: E402
from dfauto.supervisor import (  # noqa: E402
    DependencyError, DuplicateTaskError, Event, EventJournal, EventType,
    EventValidationError, InvalidTransition, NullJournal, Operation,
    OperationState, QueueBusyError, QueueFullError, QueueInvariantError, Run,
    RunState, Task, TaskKind, TaskQueue, TaskState, conversion_summary,
    plan_fingerprint, plan_to_tasks, transition_operation, transition_task,
)
from dfauto.supervisor.events import SCHEMA_VERSION, new_event_id  # noqa: E402

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        PASS.append(name)
    else:
        FAIL.append(f"{name} :: {detail}")


def new_run(run_id="run_test") -> Run:
    return Run(run_id=run_id, dry_run=True, operator="pytest")


def new_task(tid, *, kind=TaskKind.BUY, priority=0, deps=None, dedupe="",
             payload=None) -> Task:
    return Task(task_id=tid, run_id="run_test", kind=kind,
                payload=payload or {"name": tid, "qty": 1},
                priority=priority, depends_on=list(deps or []),
                dedupe_key=dedupe)


def sample_plan() -> Plan:
    mats = [Material(name="材料A", qty=2, unit_price=100),
            Material(name="材料B", qty=1, unit_price=50)]
    opt1 = CraftOption(facility="workbench", output="物品X", output_qty=120,
                       materials=mats, craft_seconds=28800, sell_price=2000,
                       fee_rate=0.13, profit=123456, profit_per_hour=15432.0,
                       trend_score=0.5, score=0.8, confidence=0.7,
                       notes=["test"], required_level=3)
    opt2 = CraftOption(facility="pharmacy", output="物品Y", output_qty=1,
                       materials=[], craft_seconds=3600, sell_price=500,
                       fee_rate=0.13, profit=100, profit_per_hour=100.0,
                       score=0.4)
    needs = [MaterialNeed(name="材料A", qty=4, max_unit_price=120,
                          obtain="market", via=[], reason="补料")]
    return Plan(generated_at=0.0, quotes={}, options=[opt1, opt2],
                slots={"workbench": [opt1], "pharmacy": [opt2]},
                buy_list=needs, report_md="", warnings=[])


def test_models() -> None:
    run = new_run()
    check("Run 默认 dry_run/mode", run.dry_run and run.mode == "dry_run")
    check("Run 拒绝 real+dry_run", _raises(lambda: Run(run_id="r", mode="real",
                                                       dry_run=True), Exception))
    t = new_task("t1")
    check("Task 初始 PENDING", t.state is TaskState.PENDING)
    prev, new = transition_task(t, TaskState.QUEUED)
    check("Task 合法迁移", prev is TaskState.PENDING and new is TaskState.QUEUED)
    check("Task 非法迁移拒绝",
          _raises(lambda: transition_task(t, TaskState.DONE), InvalidTransition))
    check("Task 禁止自依赖",
          _raises(lambda: Task(task_id="x", run_id="r", kind="buy",
                               payload={}, depends_on=["x"]), Exception))
    check("Task to_dict/from_dict 往返",
          Task.from_dict(t.to_dict()).to_dict() == t.to_dict())
    op = Operation(operation_id="op1", task_id="t1", business="buy",
                   action="market_buy", payload={})
    check("Operation 初始 INTENT", op.state is OperationState.INTENT)
    transition_operation(op, OperationState.SUBMITTING)
    check("Operation 非法回退拒绝",
          _raises(lambda: transition_operation(op, OperationState.INTENT),
                  InvalidTransition))
    check("Operation 合法 UNKNOWN", transition_operation(
        op, OperationState.UNKNOWN)[1] is OperationState.UNKNOWN)
    check("Operation 往返", Operation.from_dict(op.to_dict()).to_dict() == op.to_dict())


def test_events() -> None:
    ev = Event.create(seq=1, run_id="r", event_type=EventType.TASK_CREATED,
                      module="queue", task_id="t1")
    check("Event 必填字段", ev.schema_version == SCHEMA_VERSION and ev.seq == 1)
    check("Event JSON 往返", Event.from_dict(ev.to_dict()).to_dict() == ev.to_dict())
    check("Event 默认 dry-run 未提交", ev.mode == "dry_run" and ev.submitted is False)
    try:
        Event.create(seq=1, run_id="r", event_type="unknown_type", module="x")
        check("Event 拒绝未知类型", False)
    except EventValidationError:
        check("Event 拒绝未知类型", True)
    try:
        Event.create(seq=1, run_id="r", event_type=EventType.TASK_CREATED,
                     module="x", submitted=True, mode="dry_run", operation_id="op")
        check("Event 拒绝 dry-run submitted", False)
    except EventValidationError:
        check("Event 拒绝 dry-run submitted", True)
    ev2 = Event.create(seq=2, run_id="r", event_type=EventType.TASK_DONE,
                       module="q", submitted=True, mode="real", operation_id="op1")
    check("Event 真实提交需 operation_id", ev2.submitted and ev2.operation_id == "op1")
    check("Event 证据引用可序列化",
          Event.create(seq=3, run_id="r", event_type=EventType.TASK_CREATED,
                       module="q", evidence_refs=[{"path": "x.png", "sha256": "a"}]))
    check("event_id 唯一", new_event_id() != new_event_id())


def test_journal() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        path = Path(tmp) / "events.jsonl"
        j = EventJournal(path, run_id="r1", mode="dry_run")
        e1 = j.append(EventType.RUN_STARTED, module="supervisor", payload={"x": 1})
        e2 = j.append(EventType.TASK_CREATED, module="queue", task_id="t1")
        check("基础日志 seq 递增", e1.seq == 1 and e2.seq == 2 and j.seq == 2)
        lines = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
        check("基础日志每行合法 JSON", len(lines) == 2 and lines[0]["seq"] == 1)
        replayed = EventJournal(path, run_id="r1").replay()
        check("基础日志可回放", [e.seq for e in replayed] == [1, 2])
        j.close()
        with EventJournal(Path(tmp) / "e2.jsonl", run_id="r2") as j2:
            j2.append(EventType.RUN_STARTED, module="supervisor")
        nj = NullJournal()
        nj.append(EventType.TASK_CREATED, module="q", task_id="t")
        check("NullJournal 记录事件", len(nj.events) == 1)


def test_converter() -> None:
    plan = sample_plan()
    tasks = plan_to_tasks(plan, "run_test")
    summary = conversion_summary(plan, tasks)
    check("转换数量无损", summary["plan"] == {"buy": 1, "craft": 2, "sell": 0}
          and summary["tasks"] == {"buy": 1, "craft": 2}, str(summary))
    check("转换 run_id 正确", all(t.run_id == "run_test" for t in tasks))
    craft = [t for t in tasks if t.kind is TaskKind.CRAFT]
    opt = craft[0].payload
    check("转换保留数量/材料/耗时/收益",
          opt["output_qty"] == 120 and len(opt["materials"]) == 2
          and opt["craft_seconds"] == 28800 and opt["profit"] == 123456)
    check("转换保留完整 option 快照", opt["option"]["output"] == "物品X"
          and opt["option"]["score"] == 0.8)
    check("预算=材料成本", craft[0].budget_cost == 2 * 100 + 1 * 50)
    check("风险=SUBMIT", craft[0].risk_level.value == "submit")
    check("指纹稳定", plan_fingerprint(plan) == plan_fingerprint(sample_plan()))
    tasks2 = plan_to_tasks(sample_plan(), "run_test")
    check("同计划 dedupe_key 稳定",
          [t.dedupe_key for t in tasks] == [t.dedupe_key for t in tasks2])
    check("买料任务保留 max_unit_price",
          [t for t in tasks if t.kind is TaskKind.BUY][0].payload["max_unit_price"] == 120)
    check("5A 拒绝 dry_run=False 转换",
          _raises(lambda: plan_to_tasks(plan, "r", dry_run=False), Exception))
    check("转换后任务均 PENDING", all(t.state is TaskState.PENDING for t in tasks))


def test_queue() -> None:
    j = NullJournal()
    q = TaskQueue("run_test", j, max_size=3)
    t1, t2 = new_task("a", priority=0), new_task("b", priority=5)
    q.add(t1); q.add(t2)
    check("入队状态 QUEUED", t1.state is TaskState.QUEUED and t2.state is TaskState.QUEUED)
    check("优先级排序", q.claim_next().task_id == "b")
    check("第二次 claim 前串行忙", _raises(lambda: q.claim_next(), QueueBusyError))
    q.complete("b", TaskState.DONE)
    check("完成后 claim 低优先级", q.claim_next().task_id == "a")
    q.complete("a", TaskState.DONE)
    check("队列统计", q.stats().done == 2 and q.is_empty)

    q2 = TaskQueue("run_test", NullJournal(), max_size=2)
    q2.add(new_task("f1")); q2.add(new_task("f2"))
    check("FIFO 同优先级", q2.claim_next().task_id == "f1")
    q2.complete("f1", TaskState.DONE)

    q3 = TaskQueue("run_test", NullJournal(), max_size=2)
    q3.add(new_task("d1", dedupe="K"))
    check("重复 dedupe 拒绝",
          _raises(lambda: q3.add(new_task("d2", dedupe="K")), DuplicateTaskError))
    check("容量限制",
          _raises(lambda: (q3.add(new_task("d3")), q3.add(new_task("d4"))), QueueFullError))
    check("重复 task_id 拒绝",
          _raises(lambda: q3.add(new_task("d1")), DuplicateTaskError))

    # 依赖
    q4 = TaskQueue("run_test", NullJournal())
    q4.add(new_task("dep", deps=[]))
    q4.add(new_task("child", deps=["dep"]))
    check("依赖未完成不调度", q4.claim_next().task_id == "dep")
    q4.complete("dep", TaskState.DONE)
    check("依赖完成后调度", q4.claim_next().task_id == "child")
    q4.complete("child", TaskState.DONE)
    q5 = TaskQueue("run_test", NullJournal())
    q5.add(new_task("failing"))
    q5.add(new_task("blocked_child", deps=["failing"]))
    q5.claim_next(); q5.complete("failing", TaskState.FAILED)
    check("依赖失败→BLOCKED", q5.claim_next() is None

          and q5.get("blocked_child").state is TaskState.BLOCKED)

    # 循环依赖
    q6 = TaskQueue("run_test", NullJournal())
    q6.add(new_task("A", deps=["B"]))
    check("循环依赖拒绝",
          _raises(lambda: q6.add(new_task("B", deps=["A"])), DependencyError))

    # 取消/暂停/恢复
    q7 = TaskQueue("run_test", NullJournal())
    q7.add(new_task("c1")); q7.add(new_task("c2"))
    check("取消 QUEUED", q7.cancel("c1") and q7.get("c1").state is TaskState.CANCELLED)
    check("暂停 QUEUED", q7.pause("c2") and q7.get("c2").state is TaskState.PAUSED)
    check("恢复 PAUSED", q7.resume("c2") and q7.get("c2").state is TaskState.QUEUED)
    check("RUNNING 取消拒绝", (q7.claim_next() is not None and not q7.cancel("c2")))
    q7.complete("c2", TaskState.DONE)
    q7.validate()
    check("队列不变量通过", True)

    # 互斥
    q8 = TaskQueue("run_test", NullJournal())
    q8.add(Task(task_id="m1", run_id="run_test", kind="buy", payload={},
                mutex_group="balance"))
    q8.add(Task(task_id="m2", run_id="run_test", kind="buy", payload={},
                mutex_group="balance", priority=-1))
    check("互斥资源只调度一个", q8.claim_next().task_id == "m1")
    q8.complete("m1", TaskState.DONE)
    check("释放后调度", q8.claim_next().task_id == "m2")


def _raises(fn, exc) -> bool:
    try:
        fn()
    except exc:
        return True
    except Exception:  # noqa: BLE001
        return False
    return False


def main() -> int:
    test_models()
    test_events()
    test_journal()
    test_converter()
    test_queue()
    print(f"[test_supervisor_core] pass={len(PASS)} fail={len(FAIL)}")
    for f in FAIL:
        print("  FAIL:", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
