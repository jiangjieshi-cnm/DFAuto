"""阶段 5E E1/E2/E7 测试：SupervisorRuntime 统一入口、GUI 判定与状态展示。

全部使用 fake backend / 临时目录；不启动 GUI、不启动游戏、不发送真实总线命令。
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from dfauto.supervisor import (  # noqa: E402
    EventJournal, ModeController, Run, ServiceAdapter, SupervisorMode,
    SupervisorRuntime, SupervisorScopeError, Task, TaskExecutor, TaskKind,
    TaskQueue, TaskState,
)
from dfauto.supervisor.gui_bridge import (  # noqa: E402
    decide_gui_start, format_status_lines, format_status_summary,
    switch_mode_allowed,
)
from services_fakes import FakeBuyBackend  # noqa: E402

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        PASS.append(name)
    else:
        FAIL.append(f"{name} :: {detail}")


def raises(fn, exc) -> bool:
    try:
        fn()
    except exc:
        return True
    except Exception:  # noqa: BLE001
        return False
    return False


def make_controller(tmp: Path, mode: SupervisorMode) -> ModeController:
    mc = ModeController(tmp / "mode.json")
    mc.state.mode = mode
    mc.state.needs_unlock = False
    mc.state.dirty_shutdown = False
    mc._save()  # noqa: SLF001 - 测试准备
    return mc


def make_tasks(run_id: str, n: int = 1) -> list[Task]:
    return [Task(task_id=f"t{i}", run_id=run_id, kind=TaskKind.BUY,
                 payload={"name": "冷却液", "qty": 1, "max_unit_price": 500,
                          "max_total": 500})
            for i in range(n)]


def build_runtime(tmp: Path, mode: SupervisorMode, *, backend=None,
                  tasks=None) -> tuple[SupervisorRuntime, FakeBuyBackend, ModeController]:
    backend = backend or FakeBuyBackend()
    adapter = ServiceAdapter({"buy": backend}, dry_run=True,
                             business_allow={"buy": True})
    run_id = "run_5e"
    mc = make_controller(tmp, mode)
    runtime = SupervisorRuntime.create(
        adapter=adapter, plan_or_tasks=tasks or make_tasks(run_id),
        cfg={"automation": {"dry_run": True}}, store_dir=tmp / "store",
        mode_controller=mc, operator="tester", run_id=run_id)
    return runtime, backend, mc


def test_runtime_dry_run_entry() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        rt, backend, mc = build_runtime(Path(tmp), SupervisorMode.OBSERVE)
        check("runtime 强制 dry-run", rt.run.dry_run is True)
        check("runtime 真实执行关闭", rt.executor.allow_real is False)
        n = rt.start()
        check("OBSERVE 可启动并入队", n == 1)
        check("启动后模式 OBSERVE", mc.state.mode is SupervisorMode.OBSERVE)
        check("双执行器拒绝", raises(lambda: rt.start(), SupervisorScopeError))
        result = rt.drain()
        check("drain 正常完成", result.executed == 1 and result.failed == 0,
              str(result.to_dict()))
        check("零真实提交", backend.submit_count == 0)
        check("任务终态 DONE",
              rt.queue.tasks()[0].state is TaskState.DONE,
              str(rt.queue.tasks()[0].state))
        status = rt.status()
        check("status 模式/干跑", status.mode == "observe" and status.dry_run is True)
        check("status 队列完成", status.queue["done"] == 1, str(status.to_dict()))
        rt.close()


def test_runtime_off_and_lock_rejected() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        rt, _, _ = build_runtime(Path(tmp), SupervisorMode.OFF)
        check("OFF 拒绝启动", raises(lambda: rt.start(), SupervisorScopeError))
        rt.close()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        rt, _, mc = build_runtime(Path(tmp), SupervisorMode.OBSERVE)
        mc.state.needs_unlock = True
        check("安全锁未解除拒绝启动", raises(lambda: rt.start(), SupervisorScopeError))
        rt.close()


def test_runtime_abnormal_stop_locks() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        rt, _, mc = build_runtime(Path(tmp), SupervisorMode.OBSERVE)
        rt.start()
        rt.stop(reason="watchdog_timeout", clean=False)
        check("异常停止降级 OBSERVE", mc.state.mode is SupervisorMode.OBSERVE)
        check("异常停止保持锁定", mc.state.needs_unlock is True)
        check("异常停止记录原因", mc.state.reason == "watchdog_timeout")
        rt.close()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        rt, _, mc = build_runtime(Path(tmp), SupervisorMode.OBSERVE)
        rt.start()
        rt.stop(reason="manual", clean=True)
        check("人工停止可清理", mc.state.needs_unlock is False)
        rt.close()


def test_gui_status_and_modes() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        rt, _, _ = build_runtime(Path(tmp), SupervisorMode.OBSERVE)
        rt.start()
        rt.drain()
        summary = format_status_summary(rt.status())
        lines = format_status_lines(rt.status())
        check("状态摘要含 Supervisor", "Supervisor" in summary)
        check("状态摘要含 dry-run", "dry-run" in summary)
        check("状态行含模式", any("模式：" in l for l in lines))
        check("状态行含 UNKNOWN_HOLD", any("UNKNOWN_HOLD" in l for l in lines))
        check("状态行含 SafetyLedger", any("SafetyLedger" in l for l in lines))
        check("未启动时摘要明确 OFF", "未启动" in format_status_summary(None))
        rt.close()
    check("GUI 允许 OBSERVE→OFF",
          switch_mode_allowed(SupervisorMode.OBSERVE, SupervisorMode.OFF)[0])
    check("GUI 允许 OFF→OBSERVE",
          switch_mode_allowed(SupervisorMode.OFF, SupervisorMode.OBSERVE)[0])
    check("GUI 禁止 OBSERVE→ENFORCE",
          not switch_mode_allowed(SupervisorMode.OBSERVE,
                                  SupervisorMode.ENFORCE)[0])
    check("GUI 禁止直接 ENFORCE",
          not decide_gui_start(mode=SupervisorMode.ENFORCE, dry_run=True).allowed)


def main() -> int:
    # 真实 Run 允许构造（实战模式），但非 ENFORCE 模式启动必须被拒绝
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        mode = make_controller(Path(tmp), SupervisorMode.OBSERVE)
        adapter = ServiceAdapter({"buy": FakeBuyBackend()}, dry_run=True)
        journal = EventJournal(Path(tmp) / "e.jsonl", run_id="r")
        q = TaskQueue("r", journal)
        executor = TaskExecutor(q, adapter, journal, Run(run_id="r", dry_run=True),
                                dry_run=True)
        rt_real = SupervisorRuntime(run=Run(run_id="r", mode="real", dry_run=False),
                                    journal=journal, queue=q, executor=executor,
                                    mode_controller=mode)
        try:
            rt_real.start()
            real_rejected = False
        except SupervisorScopeError:
            real_rejected = True
        check("真实 Run 在 OBSERVE 下启动被拒绝", real_rejected)

    test_runtime_dry_run_entry()
    test_runtime_off_and_lock_rejected()
    test_runtime_abnormal_stop_locks()
    test_gui_status_and_modes()

    print(f"[test_stage5e_runtime_gui] pass={len(PASS)} fail={len(FAIL)}")
    for f in FAIL:
        print("  FAIL:", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
