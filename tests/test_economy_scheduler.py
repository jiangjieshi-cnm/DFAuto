"""Phase 6 offline checks: economy market boundary, deterministic plan, scheduler batch."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from dfauto.economy.market import MarketSnapshot, fetch_market, load_fixture  # noqa: E402
from dfauto.models import ItemQuote  # noqa: E402
from dfauto.planner import build_plan, generate_plan  # noqa: E402
from dfauto.market.store import PriceStore  # noqa: E402
from dfauto.scheduler import build_task_batch, create_runtime_for_plan  # noqa: E402
from dfauto.supervisor import ServiceAdapter, SupervisorMode  # noqa: E402
from dfauto.supervisor.converter import plan_fingerprint  # noqa: E402
from dfauto.supervisor.modes import ModeController  # noqa: E402
from dfauto.supervisor.models import TaskState  # noqa: E402
from services_fakes import FakeBuyBackend, FakeCraftBackend  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []
RECIPE = {
    "facility": "workbench", "output": "测试产物", "output_qty": 1,
    "materials": [{"name": "测试材料", "qty": 1}],
    "craft_seconds": 3600, "required_level": 1,
}


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))


def make_plan(quotes):
    cfg = {"planner": {"daily_window_targets": [], "min_profit_per_hour": 0},
           "market": {"sell_discount": 0.98, "fee_rate": 0.13}}
    return build_plan(quotes, store=None, cfg=cfg, recipes=[RECIPE], exchanges={})


def main() -> int:
    fixture = ROOT / "tests" / "fixtures" / "post_debug" / "quotes.json"
    snap = load_fixture(fixture)
    check("fixture 行情数量", len(snap.quotes) == 2, str(len(snap.quotes)))
    check("fixture 来源", snap.source.startswith("fixture:"), snap.source)
    check("fixture 产物价", snap.quotes["测试产物"].price == 1200)
    check("MarketSnapshot.from_quotes", MarketSnapshot.from_quotes(
        {"x": ItemQuote("x", 1)}).quotes["x"].price == 1)

    injected = fetch_market({"market": {}}, fetcher=lambda cfg, **kw: snap)
    check("fetch_market 注入", injected is snap)
    check("fetch_market meta", injected.to_meta()["count"] == 2)

    plan = make_plan(snap.quotes)
    check("计划有候选", len(plan.options) >= 1, str(len(plan.options)))
    check("计划是纯函数（同 quotes 两次指纹一致）",
          plan_fingerprint(plan) == plan_fingerprint(make_plan(snap.quotes)))
    check("固定 fixture 计划含工作台槽", "workbench" in plan.slots, str(plan.slots))

    # 注入 window client 后，daily windows 不得回落到 zx.get_client 联网
    cfg_win = {"planner": {"daily_window_targets": ["测试产物"], "min_profit_per_hour": 0},
               "market": {"sell_discount": 0.98, "fee_rate": 0.13}}
    with mock.patch("dfauto.planner.zx.get_client",
                    side_effect=AssertionError("联网")) as get_client:
        p_win = build_plan(snap.quotes, store=None, cfg=cfg_win, recipes=[RECIPE],
                           exchanges={}, window_client=object())
    check("注入 window_client 不退回联网", get_client.call_count == 0,
          str(get_client.call_count))
    check("注入 window_client 仍产出窗口分析", "测试产物" in p_win.windows,
          str(p_win.windows))

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        store = PriceStore(Path(td) / "prices.db")
        p2 = generate_plan({"planner": {"daily_window_targets": [], "min_profit_per_hour": 0},
                            "market": {"sell_discount": 0.98, "fee_rate": 0.13}},
                           store=store, market_loader=lambda cfg, **kw: snap,
                           recipes=[{"facility": "workbench", "output": "测试产物",
                                     "output_qty": 1, "materials": [{"name": "测试材料", "qty": 1}],
                                     "craft_seconds": 3600, "required_level": 1}],
                           exchanges={})
        store.close()
        check("generate_plan 注入 loader 不联网", len(p2.options) >= 1)
        check("generate_plan info 来源", p2.info.get("source") == "fixture:quotes.json",
              str(getattr(p2, "info", None)))

        # deterministic task batch, including fixed IDs
        def fixed_ids():
            n = 0
            def factory(prefix):
                nonlocal n
                n += 1
                return f"{prefix}_fixed_{n}"
            return factory

        b1 = build_task_batch(plan, run_id="run_fixture", task_id_factory=fixed_ids())
        b2 = build_task_batch(plan, run_id="run_fixture", task_id_factory=fixed_ids())
        check("任务批次指纹一致", b1.plan_fingerprint == b2.plan_fingerprint)
        check("任务批次数量一致", b1.count == b2.count and b1.count >= 1, str(b1.count))
        check("任务 ID 可复现", [t.task_id for t in b1.tasks] == [t.task_id for t in b2.tasks])
        check("任务字段可序列化", b1.to_dict()["task_count"] == b1.count)

        mc = ModeController(Path(td) / "mode.json")
        mc.state.mode = SupervisorMode.OBSERVE
        mc.state.needs_unlock = False
        mc.state.dirty_shutdown = False
        mc._save()
        backend = FakeCraftBackend()
        buy_backend = FakeBuyBackend()
        adapter = ServiceAdapter({"buy": buy_backend, "craft": backend}, dry_run=True,
                                 business_allow={"buy": True, "craft": True})
        rt, batch = create_runtime_for_plan(plan=plan, adapter=adapter,
                                            store_dir=Path(td) / "store",
                                            mode_controller=mc, cfg={"automation": {"dry_run": True}},
                                            operator="fixture")
        try:
            n = rt.start()
            result = rt.drain()
            check("调度器创建 runtime 并入队", n == batch.count)
            check("任务执行成功", result.executed == batch.count and result.failed == 0,
                  str(result.to_dict()))
            check("dry-run 零真实提交", backend.submit_count == 0 and
                  buy_backend.submit_count == 0)
            check("任务终态 DONE", all(t.state is TaskState.DONE for t in rt.queue.tasks()),
                  str([t.state for t in rt.queue.tasks()]))
            check("checkpoint 已写入", (Path(td) / "store").exists())
            check("batch run/plan 关联", batch.run_id == rt.run.run_id and
                  batch.plan_fingerprint == rt.run.plan_fingerprint)
        finally:
            rt.close()

    failed = [c for c in CHECKS if not c[1]]
    print(f"[test_economy_scheduler] {len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
