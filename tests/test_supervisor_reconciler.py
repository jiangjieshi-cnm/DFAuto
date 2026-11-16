"""阶段 5D 测试：对账状态机/容差/不可读不当一致/日报/人工队列（离线）。"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.supervisor import (  # noqa: E402
    DailyReconciler, EventJournal, EventType, EvidenceSnapshot, ExpectedValue,
    FakeEvidenceSource, Observation, ReconStatus, ReconTarget, Reconciler,
    UnavailableEvidenceSource, expected_from_operations,
)
from dfauto.supervisor.models import Operation, OperationState  # noqa: E402

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        PASS.append(name)
    else:
        FAIL.append(f"{name} :: {detail}")


def test_consistent_and_mismatch() -> None:
    recon = Reconciler()
    expected = {"listings": ExpectedValue("listings", 3, source="ledger")}
    ok = EvidenceSnapshot(observations={
        "listings": Observation("listings", ReconStatus.CONSISTENT, value=3,
                                source="fake")})
    r = recon.reconcile(expected, ok)[0]
    check("一致→CONSISTENT", r.status is ReconStatus.CONSISTENT and r.consistent)
    bad = EvidenceSnapshot(observations={
        "listings": Observation("listings", ReconStatus.CONSISTENT, value=2,
                                source="fake")})
    r2 = recon.reconcile(expected, bad)[0]
    check("不一致→MISMATCH", r2.status is ReconStatus.MISMATCH and r2.needs_human)
    missing = EvidenceSnapshot(observations={})
    r3 = recon.reconcile(expected, missing)[0]
    check("无观测→DATA_MISSING", r3.status is ReconStatus.DATA_MISSING
          and not r3.consistent)
    unread = EvidenceSnapshot(observations={
        "listings": Observation("listings", ReconStatus.DATA_UNREADABLE,
                                reason="OCR 不可读")})
    r4 = recon.reconcile(expected, unread)[0]
    check("不可读→DATA_UNREADABLE 且不算一致",
          r4.status is ReconStatus.DATA_UNREADABLE and not r4.consistent)
    unreliable = EvidenceSnapshot(observations={
        "listings": Observation("listings", ReconStatus.DATA_SOURCE_UNRELIABLE,
                                reason="语义不可靠")})
    check("来源不可靠→不算一致",
          recon.reconcile(expected, unreliable)[0].status
          is ReconStatus.DATA_SOURCE_UNRELIABLE)
    unknown = EvidenceSnapshot(observations={
        "listings": Observation("listings", ReconStatus.UNKNOWN)})
    check("UNKNOWN→不算一致", not recon.reconcile(expected, unknown)[0].consistent)


def test_tolerance() -> None:
    recon = Reconciler()
    exp_abs = {"balance": ExpectedValue("balance", 1000, tolerance="absolute",
                                        tolerance_value=5)}
    snap = EvidenceSnapshot(observations={"balance": Observation(
        "balance", value=1003, source="fake")})
    check("绝对容差内一致", recon.reconcile(exp_abs, snap)[0].consistent)
    snap2 = EvidenceSnapshot(observations={"balance": Observation(
        "balance", value=1010, source="fake")})
    check("绝对容差外不一致", not recon.reconcile(exp_abs, snap2)[0].consistent)
    exp_pct = {"balance": ExpectedValue("balance", 1000, tolerance="percent",
                                        tolerance_value=1.0)}
    snap3 = EvidenceSnapshot(observations={"balance": Observation(
        "balance", value=1005, source="fake")})
    check("百分比容差一致", recon.reconcile(exp_pct, snap3)[0].consistent)
    exp_unavail = {"balance": ExpectedValue("balance", 1, tolerance="unavailable")}
    check("tolerance=unavailable 永不判一致",
          not recon.reconcile(exp_unavail, snap)[0].consistent)


def test_operation_reconcile() -> None:
    recon = Reconciler()
    op = Operation(operation_id="op1", task_id="t1", business="sell",
                   action="market_sell", state=OperationState.UNKNOWN)
    ok = recon.reconcile_operation(op, Observation("operation", value="ok"))
    check("operation 证据=ok", ok.consistent and not ok.needs_human)
    not_exec = recon.reconcile_operation(op, Observation(
        "operation", value="not_executed", reason="no listing found"))
    check("证明未执行需人工批准", not_exec.consistent is False or not_exec.needs_human)
    check("未执行状态 CONSISTENT 但需人工",
          not_exec.status is ReconStatus.CONSISTENT and not_exec.needs_human)
    miss = recon.reconcile_operation(op, None)
    check("operation 无证据→DATA_MISSING", miss.status is ReconStatus.DATA_MISSING)
    bad = recon.reconcile_operation(op, Observation("operation", value="mismatch"))
    check("operation 证据冲突→MISMATCH", bad.status is ReconStatus.MISMATCH)


def test_unavailable_source() -> None:
    source = UnavailableEvidenceSource(["balance", "trade_records", "inventory"])
    snap = source.snapshot()
    check("不可用源状态=DATA_MISSING",
          all(o.status is ReconStatus.DATA_MISSING for o in snap.observations.values()))
    expected = {
        "balance": ExpectedValue("balance", 1000),
        "trade_records": ExpectedValue("trade_records", 5),
        "inventory": ExpectedValue("inventory", 10),
    }
    results = Reconciler().reconcile(expected, snap)
    check("真实 reader 缺失绝不判一致", all(not r.consistent for r in results))
    check("全部标记数据不可用",
          all(r.status is ReconStatus.DATA_MISSING for r in results))


def test_daily_report_and_manual() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        journal = EventJournal(Path(tmp) / "events.jsonl", run_id="run_recon")
        source = FakeEvidenceSource({
            "listings": Observation("listings", value=3, source="fake"),
            "balance": Observation("balance", value=2000, source="fake"),
        })
        expected = {
            "listings": ExpectedValue("listings", 3, source="ledger"),
            "balance": ExpectedValue("balance", 1000, source="ledger"),
        }
        daily = DailyReconciler(Reconciler(), source, lambda: expected,
                                Path(tmp) / "reports", journal=journal)
        report = daily.run(date="20261115")
        check("日报一致=1/不一致=1", report["consistent"] == 1
              and report["mismatch"] == 1, str(report["counts"]))
        check("日报 JSON 生成", (Path(tmp) / "reports" / "recon-20261115.json").exists())
        check("日报 Markdown 生成", (Path(tmp) / "reports" / "recon-20261115.md").exists())
        events = [e.event_type for e in journal.replay()]
        check("对账事件", EventType.RECON_RESULT in events)
        check("差异触发人工队列",
              EventType.MANUAL_REVIEW_OPENED in events and EventType.RECON_MISMATCH in events)


def test_expected_from_operations() -> None:
    ops = {
        "o1": Operation("o1", "t1", business="sell", action="market_sell",
                        state=OperationState.VERIFIED_OK, cost=0),
        "o2": Operation("o2", "t2", business="buy", action="market_buy",
                        state=OperationState.VERIFIED_OK, cost=500),
        "o3": Operation("o3", "t3", business="buy", action="market_buy",
                        state=OperationState.UNKNOWN, cost=100),
    }
    store = SimpleNamespace(operations=ops)
    exp = expected_from_operations(store)
    check("listings 预期=已验证卖出数", exp["listings"].value == 1)
    check("balance 预期使用 unavailable 容差", exp["balance"].tolerance == "unavailable")
    check("预期来源可审计", exp["listings"].source == "operation_ledger")


def main() -> int:
    test_consistent_and_mismatch()
    test_tolerance()
    test_operation_reconcile()
    test_unavailable_source()
    test_daily_report_and_manual()
    test_expected_from_operations()
    print(f"[test_supervisor_reconciler] pass={len(PASS)} fail={len(FAIL)}")
    for f in FAIL:
        print("  FAIL:", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
