"""阶段 5D：Reconciler（operation 对账 + 资产对账，离线实现）。

原则（PHASE_5_PLAN §5.4）：
* 状态 6 类：CONSISTENT/MISMATCH/DATA_MISSING/DATA_UNREADABLE/
  DATA_SOURCE_UNRELIABLE/UNKNOWN；**读不到数据不得当作一致**；
* 真实资产读取器尚未实现（余额/交易记录/库存/材料 BLOCKED）：
  ``UnavailableEvidenceSource`` 显式返回 DATA_MISSING，绝不返回 CONSISTENT；
* 离线可用 FakeEvidenceSource/固定 JSON fixture 验证算法、日报与人工队列；
* 不对游戏做任何操作，不修改资产。
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Protocol

__all__ = [
    "ReconStatus", "ReconTarget", "Observation", "EvidenceSnapshot",
    "ExpectedValue", "ReconResult", "EvidenceSource", "FakeEvidenceSource",
    "UnavailableEvidenceSource", "Reconciler", "DailyReconciler",
    "expected_from_operations",
]


class ReconStatus(str, Enum):
    CONSISTENT = "consistent"
    MISMATCH = "mismatch"
    DATA_MISSING = "data_missing"
    DATA_UNREADABLE = "data_unreadable"
    DATA_SOURCE_UNRELIABLE = "data_source_unreliable"
    UNKNOWN = "unknown"


class ReconTarget(str, Enum):
    OPERATION = "operation"
    LISTINGS = "listings"
    BALANCE = "balance"
    TRADE_RECORDS = "trade_records"
    INVENTORY = "inventory"
    MATERIALS = "materials"


# 读不到/不可靠的观测永远不能判一致
_NON_CONSISTENT = {
    ReconStatus.DATA_MISSING, ReconStatus.DATA_UNREADABLE,
    ReconStatus.DATA_SOURCE_UNRELIABLE, ReconStatus.UNKNOWN,
}


@dataclass
class Observation:
    target: str
    status: ReconStatus = ReconStatus.CONSISTENT
    value: Any = None
    source: str = ""
    captured_at: float = field(default_factory=time.time)
    confidence: float = 1.0
    evidence_refs: list = field(default_factory=list)
    reason: str = ""

    def to_dict(self) -> dict:
        d = dict(self.__dict__)
        d["status"] = self.status.value
        return d


@dataclass
class EvidenceSnapshot:
    observations: dict[str, Observation] = field(default_factory=dict)
    source: str = ""
    captured_at: float = field(default_factory=time.time)

    def get(self, target: str) -> Observation | None:
        return self.observations.get(target)

    def to_dict(self) -> dict:
        return {"source": self.source, "captured_at": self.captured_at,
                "observations": {k: v.to_dict() for k, v in self.observations.items()}}


@dataclass
class ExpectedValue:
    target: str
    value: Any
    tolerance: str = "exact"          # exact | absolute | percent | unavailable
    tolerance_value: float = 0.0
    source: str = ""
    detail: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class ReconResult:
    target: str
    status: ReconStatus
    expected: Any = None
    observed: Any = None
    diff: Any = None
    reason: str = ""
    evidence_refs: list = field(default_factory=list)
    needs_human: bool = False
    source: str = ""

    @property
    def consistent(self) -> bool:
        return self.status is ReconStatus.CONSISTENT

    def to_dict(self) -> dict:
        d = dict(self.__dict__)
        d["status"] = self.status.value
        d["consistent"] = self.consistent
        return d


class EvidenceSource(Protocol):
    def snapshot(self, targets: list[str] | None = None) -> EvidenceSnapshot: ...


class FakeEvidenceSource:
    """离线固定观测（测试/fixture）；不触游戏。"""

    def __init__(self, observations: dict[str, Observation] | None = None,
                 *, source: str = "fake", clock=time.time) -> None:
        self.observations = dict(observations or {})
        self.source = source
        self._clock = clock

    def snapshot(self, targets: list[str] | None = None) -> EvidenceSnapshot:
        obs = {k: v for k, v in self.observations.items()
               if targets is None or k in targets}
        return EvidenceSnapshot(observations=obs, source=self.source,
                                captured_at=self._clock())


class UnavailableEvidenceSource:
    """真实读取器未实现时的显式 BLOCKED 证据源（绝不伪造一致）。"""

    def __init__(self, targets: list[str] | None = None,
                 reason: str = "BLOCKED: real asset reader not implemented") -> None:
        self.targets = list(targets or [])
        self.reason = reason

    def snapshot(self, targets: list[str] | None = None) -> EvidenceSnapshot:
        names = targets if targets is not None else self.targets
        obs = {t: Observation(target=t, status=ReconStatus.DATA_MISSING,
                              source="unavailable", reason=self.reason)
               for t in names}
        return EvidenceSnapshot(observations=obs, source="unavailable")


class Reconciler:
    """纯比较逻辑：预期 vs 观测；不可读永远不是一致。"""

    def reconcile(self, expected: dict[str, ExpectedValue],
                  snapshot: EvidenceSnapshot) -> list[ReconResult]:
        results: list[ReconResult] = []
        for target, exp in expected.items():
            obs = snapshot.get(target)
            results.append(self._compare(exp, obs))
        return results

    def reconcile_operation(self, operation: Any,
                            observation: Observation | None) -> ReconResult:
        target = str(getattr(operation, "operation_id", "operation"))
        if observation is None:
            return ReconResult(ReconTarget.OPERATION.value, ReconStatus.DATA_MISSING,
                               expected="operation_state", observed=None,
                               reason="no evidence for operation", needs_human=True)
        if observation.status in _NON_CONSISTENT:
            return ReconResult(ReconTarget.OPERATION.value, observation.status,
                               expected="operation_state", observed=observation.value,
                               reason=observation.reason, evidence_refs=observation.evidence_refs,
                               needs_human=True, source=observation.source)
        value = observation.value
        if value in (True, "ok", "success", "executed"):
            status = ReconStatus.CONSISTENT
            reason = "evidence confirms executed"
            needs = False
        elif value in (False, "not_executed", "absent"):
            status = ReconStatus.CONSISTENT
            reason = "evidence confirms not executed (requires human approval to retry)"
            needs = True
        elif value in ("mismatch", "unexpected"):
            status = ReconStatus.MISMATCH
            reason = "evidence conflicts with expected"
            needs = True
        else:
            status = ReconStatus.UNKNOWN
            reason = f"unrecognized evidence value: {value!r}"
            needs = True
        return ReconResult(ReconTarget.OPERATION.value, status,
                           expected="operation_state", observed=value,
                           reason=reason, evidence_refs=observation.evidence_refs,
                           needs_human=needs, source=observation.source)

    def _compare(self, exp: ExpectedValue, obs: Observation | None) -> ReconResult:
        if obs is None:
            return ReconResult(exp.target, ReconStatus.DATA_MISSING,
                               expected=exp.value, observed=None,
                               reason="no observation for target",
                               needs_human=True, source=exp.source)
        if obs.status in _NON_CONSISTENT:
            return ReconResult(exp.target, obs.status, expected=exp.value,
                               observed=obs.value, reason=obs.reason,
                               evidence_refs=obs.evidence_refs, needs_human=True,
                               source=obs.source)
        if obs.status is ReconStatus.MISMATCH:
            return ReconResult(exp.target, ReconStatus.MISMATCH, expected=exp.value,
                               observed=obs.value, reason=obs.reason or "observed mismatch",
                               evidence_refs=obs.evidence_refs, needs_human=True,
                               source=obs.source)
        ok, diff = self._within_tolerance(exp, obs.value)
        if ok:
            return ReconResult(exp.target, ReconStatus.CONSISTENT, expected=exp.value,
                               observed=obs.value, diff=diff, source=obs.source,
                               reason="within tolerance")
        return ReconResult(exp.target, ReconStatus.MISMATCH, expected=exp.value,
                           observed=obs.value, diff=diff, source=obs.source,
                           reason="outside tolerance", needs_human=True,
                           evidence_refs=obs.evidence_refs)

    @staticmethod
    def _within_tolerance(exp: ExpectedValue, observed: Any) -> tuple[bool, Any]:
        if exp.tolerance == "unavailable":
            return False, "tolerance_unavailable"
        if exp.tolerance == "exact" or exp.value is None:
            return observed == exp.value, None
        try:
            e = float(exp.value)
            o = float(observed)
        except (TypeError, ValueError):
            return observed == exp.value, None
        diff = o - e
        if exp.tolerance == "absolute":
            return abs(diff) <= abs(exp.tolerance_value), diff
        if exp.tolerance == "percent":
            if e == 0:
                return o == 0, diff
            return abs(diff) / abs(e) * 100.0 <= abs(exp.tolerance_value), diff
        return observed == exp.value, diff


def expected_from_operations(store: Any) -> dict[str, ExpectedValue]:
    """从检查点 operation 账本推导可对账的预期（离线基线；真实资产读取仍 BLOCKED）。"""
    from .models import OperationState  # noqa: PLC0415

    ops = list(getattr(store, "operations", {}).values())
    sells = [o for o in ops if o.business == "sell"]
    buys = [o for o in ops if o.business == "buy"]
    spent = sum(o.cost for o in ops
                if o.state is OperationState.VERIFIED_OK and o.business in ("buy", "exchange"))
    return {
        ReconTarget.LISTINGS.value: ExpectedValue(
            ReconTarget.LISTINGS.value, len([o for o in sells
                                             if o.state is OperationState.VERIFIED_OK]),
            source="operation_ledger", detail={"sell_operations": len(sells)}),
        ReconTarget.TRADE_RECORDS.value: ExpectedValue(
            ReconTarget.TRADE_RECORDS.value,
            len([o for o in op_list(ops) if o.state is OperationState.VERIFIED_OK]),
            source="operation_ledger", detail={"buy_operations": len(buys)}),
        ReconTarget.BALANCE.value: ExpectedValue(
            ReconTarget.BALANCE.value, spent, tolerance="unavailable",
            source="operation_ledger", detail={"spent": spent}),
    }


def op_list(ops: list) -> list:
    return ops


class DailyReconciler:
    """每日对账：预期 provider + EvidenceSource → 结果 + JSON/MD + 人工队列事件。"""

    def __init__(self, reconciler: Reconciler, source: EvidenceSource,
                 expected_provider: Callable[[], dict[str, ExpectedValue]],
                 report_dir: str | Path, *, store: Any = None,
                 journal: Any = None, clock=time.time) -> None:
        self.reconciler = reconciler
        self.source = source
        self.expected_provider = expected_provider
        self.report_dir = Path(report_dir)
        self.store = store
        self.journal = journal
        self._clock = clock

    def run(self, date: str | None = None) -> dict:
        expected = self.expected_provider()
        snapshot = self.source.snapshot(list(expected))
        results = self.reconciler.reconcile(expected, snapshot)
        date = date or time.strftime("%Y%m%d", time.localtime(self._clock()))
        report = {
            "date": date,
            "generated_at": self._clock(),
            "source": snapshot.source,
            "captured_at": snapshot.captured_at,
            "counts": {s.value: 0 for s in ReconStatus},
            "results": [r.to_dict() for r in results],
            "consistent": 0,
            "mismatch": 0,
            "data_unavailable": 0,
        }
        for r in results:
            report["counts"][r.status.value] += 1
            if r.consistent:
                report["consistent"] += 1
            elif r.status is ReconStatus.MISMATCH:
                report["mismatch"] += 1
            elif r.status in _NON_CONSISTENT:
                report["data_unavailable"] += 1
        self._write(report, date)
        self._emit(report)
        return report

    def _write(self, report: dict, date: str) -> None:
        self.report_dir.mkdir(parents=True, exist_ok=True)
        (self.report_dir / f"recon-{date}.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=1, default=str),
            encoding="utf-8")
        lines = [f"# 对账日报 {date}", "",
                 f"- 来源: {report['source']}", f"- 一致: {report['consistent']}",
                 f"- 不一致: {report['mismatch']}",
                 f"- 数据不可用: {report['data_unavailable']}", "",
                 "| 目标 | 状态 | 预期 | 观测 | 说明 |", "|---|---|---|---|---|"]
        for r in report["results"]:
            lines.append(f"| {r['target']} | {r['status']} | {r.get('expected')} | "
                         f"{r.get('observed')} | {r.get('reason', '')} |")
        (self.report_dir / f"recon-{date}.md").write_text("\n".join(lines) + "\n",
                                                          encoding="utf-8")

    def _emit(self, report: dict) -> None:
        if self.journal is None:
            return
        try:
            from .events import EventType  # noqa: PLC0415

            self.journal.append(EventType.RECON_RESULT, module="reconciler",
                                result="ok" if report["mismatch"] == 0 else "mismatch",
                                reason_code="daily_recon",
                                payload={"date": report["date"],
                                         "counts": report["counts"],
                                         "consistent": report["consistent"],
                                         "mismatch": report["mismatch"],
                                         "data_unavailable": report["data_unavailable"]})
            for r in report["results"]:
                if r["status"] == ReconStatus.MISMATCH.value:
                    self.journal.append(EventType.RECON_MISMATCH, module="reconciler",
                                        result="mismatch",
                                        reason_code="asset_mismatch",
                                        payload={"result": r})
                    self.journal.append(EventType.MANUAL_REVIEW_OPENED,
                                        module="reconciler", result="open",
                                        reason_code="recon_mismatch",
                                        payload={"result": r})
        except Exception:  # noqa: BLE001 - 事件失败不改变报告结果
            pass
