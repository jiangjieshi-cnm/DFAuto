"""ASSIST 半自动模式测试（离线 fake，不触游戏）.

ASSIST 的定义与安全边界：
  * 仍走 dry-run 分支：闸门**绝不**调用 submit 回调；
  * 与 dry-run 的唯一差异：到提交点后**不清理现场**（不点取消、不关闭表单/设施页）；
  * 因此 ASSIST 永远不产生真实提交，executor 的 allow_real 仍为 False；
  * assist=True 在 dry_run=False 时**无效**（不会把真实提交降级成 assist）。

用法: python tests/test_services_assist.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from dfauto.services import ServiceContext, ServiceStatus, get_service  # noqa: E402
from dfauto.services.base import SubmitGate  # noqa: E402
from dfauto.supervisor.executor import TASK_STATUS_MAP  # noqa: E402
from dfauto.supervisor.models import TaskState  # noqa: E402
from services_fakes import (  # noqa: E402
    FakeBuyBackend, FakeCraftBackend, FakeExchangeBackend, FakeSellBackend,
)

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        PASS.append(name)
    else:
        FAIL.append(f"{name} :: {detail}")


def ctx_assist(cfg=None, **kwargs):
    return ServiceContext.build(cfg or {}, dry_run=True, assist=True, **kwargs)


def ctx_dry(cfg=None, **kwargs):
    return ServiceContext.build(cfg or {}, dry_run=True, **kwargs)


def seq(backend) -> list[str]:
    return [c[0] for c in backend.calls]


# --------------------------------------------------------------------- 闸门
def test_gate_assist_never_submits() -> None:
    gate = SubmitGate({}, dry_run=True, assist=True)
    d = gate.check("buy", "market_buy", {"q": 1})
    check("gate assist 裁决状态", d.status is ServiceStatus.ASSIST, str(d.status))
    check("gate assist 允许继续但非真实", d.allowed is True and d.real is False, str(d))
    check("gate assist 标记", d.assist is True and d.dry_run is False, str(d))

    called: list[int] = []
    outcome, _ = gate.perform("buy", "market_buy", {"q": 1},
                              submit=lambda: called.append(1),
                              verify=lambda: "ok", confirm=True, cost=0)
    check("gate assist 不调用 submit", called == [], str(called))
    check("gate assist 结果未提交", outcome.submitted is False, str(outcome))
    check("gate assist 返回状态", outcome.status is ServiceStatus.ASSIST, str(outcome.status))


def test_gate_assist_disabled_when_real() -> None:
    """assist 只在 dry-run 下有效：真实模式必须照原样提交，不能被静默降级。"""
    gate = SubmitGate({}, dry_run=False, assist=True,
                      business_allow={"buy": True})
    check("真跑时 assist 属性为 False", gate.assist is False, str(gate.assist))
    called: list[int] = []
    outcome, _ = gate.perform("buy", "market_buy", {"q": 1},
                              submit=lambda: called.append(1),
                              verify=lambda: "ok", confirm=True, cost=0)
    check("真跑时仍提交一次", called == [1] and outcome.submitted is True, str(called))


def test_gate_default_dryrun_unchanged() -> None:
    """默认（assist=False）必须完全保持原 dry-run 行为。"""
    gate = SubmitGate({}, dry_run=True)
    d = gate.check("buy", "market_buy", {})
    check("默认干跑仍是 DRY_RUN", d.status is ServiceStatus.DRY_RUN, str(d.status))
    check("默认干跑 assist 属性 False", gate.assist is False, str(gate.assist))


# --------------------------------------------------------------------- buy
def test_buy_assist_holds_dialog() -> None:
    b = FakeBuyBackend()
    b.prepare_result = {"dialog_open": True, "confirm_total": 200}
    r = get_service("buy", ctx_assist(), b).run(name="冷却液", qty=2, max_total=500)
    check("buy assist 状态", r.status is ServiceStatus.ASSIST, str(r))
    check("buy assist 不提交", b.submit_count == 0, str(b.calls))
    check("buy assist 保留弹窗（不 cancel）", b.cancel_count == 0, str(b.calls))
    check("buy assist 完整编排",
          seq(b) == ["find_item", "quote", "prepare_order"], str(b.calls))
    check("buy assist 仍核对总价",
          r.data.get("would_submit", {}).get("total") == 200, str(r.data))
    check("buy assist 数据标记", r.data.get("assist") is True, str(r.data))
    check("buy assist 未计入成功", r.ok is False, str(r.status))

    # 对照：纯干跑仍会关闭弹窗
    b2 = FakeBuyBackend()
    b2.prepare_result = {"dialog_open": True, "confirm_total": 200}
    get_service("buy", ctx_dry(), b2).run(name="冷却液", qty=2)
    check("对照 dry-run 仍 cancel", b2.cancel_count == 1, str(b2.calls))


# --------------------------------------------------------------------- sell
def test_sell_assist_keeps_form() -> None:
    b = FakeSellBackend()
    r = get_service("sell", ctx_assist(), b).run(item="背心", cell={"x": .4, "y": .3})
    check("sell assist 状态", r.status is ServiceStatus.ASSIST, str(r))
    check("sell assist 不提交", b.submit_count == 0, str(b.calls))
    check("sell assist 保留表单（不 close）", b.close_count == 0, str(b.calls))
    check("sell assist 数据标记", r.data.get("assist") is True, str(r.data))

    b2 = FakeSellBackend()
    get_service("sell", ctx_dry(), b2).run(item="背心", cell={"x": .4, "y": .3})
    check("对照 dry-run 仍 close_form", b2.close_count == 1, str(b2.calls))


# --------------------------------------------------------------------- craft
def test_craft_assist_keeps_facility() -> None:
    b = FakeCraftBackend()
    r = get_service("craft", ctx_assist(), b).run(facility="pharmacy", item="止血带")
    check("craft assist 状态", r.status is ServiceStatus.ASSIST, str(r))
    check("craft assist 不提交", b.submit_count == 0, str(b.calls))
    check("craft assist 保留设施页", "close" not in seq(b), str(b.calls))
    check("craft assist 完整编排",
          seq(b) == ["open_facility", "read_state", "select_recipe", "prepare"],
          str(b.calls))

    b2 = FakeCraftBackend()
    get_service("craft", ctx_dry(), b2).run(facility="pharmacy", item="止血带")
    check("对照 dry-run 仍 close", seq(b2)[-1] == "close", str(b2.calls))


def test_craft_assist_claim_keeps_facility() -> None:
    b = FakeCraftBackend()
    b.state = {"state": "claimable", "kind": "claim", "timer": None}
    r = get_service("craft", ctx_assist(), b).run(facility="pharmacy", item="止血带")
    check("craft 领取 assist 状态", r.status is ServiceStatus.ASSIST, str(r))
    check("craft 领取 assist 不领", b.submit_count == 0, str(b.calls))
    check("craft 领取 assist 不关页", "close" not in seq(b), str(b.calls))


# --------------------------------------------------------------------- exchange
def test_exchange_assist_holds_dialog() -> None:
    b = FakeExchangeBackend()
    r = get_service("exchange", ctx_assist(), b).run(item="钛合金", department="军需处")
    check("exchange assist 状态", r.status is ServiceStatus.ASSIST, str(r))
    check("exchange assist 不提交", b.submit_count == 0, str(b.calls))
    check("exchange assist 保留弹窗", b.cancel_count == 0, str(b.calls))
    check("exchange assist 数据标记", r.data.get("assist") is True, str(r.data))

    b2 = FakeExchangeBackend()
    get_service("exchange", ctx_dry(), b2).run(item="钛合金", department="军需处")
    check("对照 dry-run 仍 cancel", b2.cancel_count == 1, str(b2.calls))


# --------------------------------------------------------------------- executor
def test_executor_maps_assist_done() -> None:
    check("executor 识别 assist 状态",
          TASK_STATUS_MAP.get("assist") is TaskState.DONE,
          str(TASK_STATUS_MAP.get("assist")))


def test_runtime_offset_skips_prefix() -> None:
    """ASSIST 分段续跑：offset 必须只入队剩余任务，避免每次 F9 重跑第 1 步。"""
    import shutil
    import tempfile

    from dfauto.supervisor.adapter import ServiceAdapter
    from dfauto.supervisor.models import Task, TaskKind
    from dfauto.supervisor.runtime import SupervisorRun

    run_id = "run_assist_offset"
    tasks = [Task(task_id=f"t{i}", run_id=run_id, kind=TaskKind.BUY,
                  payload={"name": f"item{i}", "qty": 1}) for i in range(4)]
    adapter = ServiceAdapter({"buy": FakeBuyBackend()}, cfg={}, dry_run=True)
    td = tempfile.mkdtemp(prefix="dfauto_assist_")
    try:
        sup = SupervisorRun.create_dry_run(
            adapter, tasks, Path(td) / "journal.jsonl", run_id=run_id)
        n = sup.start(offset=2)
        queued = [t.task_id for t in sup.queue.tasks()]
        check("runtime offset 只入队剩余任务", n == 2, str(n))
        check("runtime offset 跳过前两个", queued == ["t2", "t3"], str(queued))
    finally:
        # Windows 上 journal 句柄可能未释放，清理失败不影响断言结果
        shutil.rmtree(td, ignore_errors=True)


def main() -> int:
    test_gate_assist_never_submits()
    test_gate_assist_disabled_when_real()
    test_gate_default_dryrun_unchanged()
    test_buy_assist_holds_dialog()
    test_sell_assist_keeps_form()
    test_craft_assist_keeps_facility()
    test_craft_assist_claim_keeps_facility()
    test_exchange_assist_holds_dialog()
    test_executor_maps_assist_done()
    test_runtime_offset_skips_prefix()
    print(f"[test_services_assist] pass={len(PASS)} fail={len(FAIL)}")
    for f in FAIL:
        print("  FAIL:", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
