"""阶段 4：SubmitGate / ServiceResult / ServiceContext / 注册表 单测（离线）.

覆盖提交闸门语义：dry-run 短路、授权/confirm/金额/Safety 检查、提交隔离、
提交异常不重试、提交后验证映射；以及统一结果对象与懒加载注册表。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.services import (  # noqa: E402
    ServiceContext, ServiceResult, ServiceStatus, SubmitGate, get_service,
    service_names,
)
from dfauto.services.base import SubmitDecision, SubmitOutcome, make_result  # noqa: E402

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        PASS.append(name)
    else:
        FAIL.append(f"{name} :: {detail}")


def test_gate_defaults() -> None:
    g = SubmitGate({})
    check("gate 默认 dry-run=True（即使 config dry_run=false）",
          SubmitGate({"automation": {"dry_run": False}}).dry_run is True)
    check("gate 显式 dry_run=False", SubmitGate({}, dry_run=False).dry_run is False)
    check("gate 默认授权关闭", g.allow_flag("buy") is False and g.allow_flag("sell") is False)
    g2 = SubmitGate({"safety": {"allow_market_buy": True}})
    check("gate 读取 config 授权", g2.allow_flag("buy") is True)
    g3 = SubmitGate({}, business_allow={"buy": True})
    check("gate 显式授权覆盖", g3.allow_flag("buy") is True)
    check("gate 无开关业务默认未授权", g.allow_flag("craft") is False)


def test_gate_check() -> None:
    payload = {"item": "x"}
    d = SubmitGate({}).check("buy", "market_buy", payload)
    check("check dry-run DRY_RUN", d.status is ServiceStatus.DRY_RUN and d.allowed and not d.real,
          str(d))
    d2 = SubmitGate({}).check("buy", "market_buy", payload, blocked_reason="无权限")
    check("check blocked_reason", d2.status is ServiceStatus.BLOCKED and not d2.allowed)
    d3 = SubmitGate({}).check("buy", "market_buy", payload, unknown_reason="未校准")
    check("check unknown_reason", d3.status is ServiceStatus.UNKNOWN and not d3.allowed)

    g = SubmitGate({}, dry_run=False)
    d4 = g.check("buy", "market_buy", payload)
    check("真实提交需 confirm", d4.status is ServiceStatus.BLOCKED and "confirm" in d4.reason)
    d5 = g.check("buy", "market_buy", payload, confirm=True)
    check("真实提交需授权", d5.status is ServiceStatus.BLOCKED and "未授权" in d5.reason)
    g2 = SubmitGate({}, dry_run=False, business_allow={"buy": True})
    d6 = g2.check("buy", "market_buy", payload, confirm=True)
    check("真实提交允许", d6.status is ServiceStatus.OK and d6.allowed and d6.real, str(d6))


def test_gate_safety() -> None:
    from dfauto.safety import Safety, SafetyLimits

    safety = Safety()
    safety.emergency_stop("急停")
    d = SubmitGate({}, safety=safety, dry_run=True).check("buy", "market_buy", {})
    check("Safety 停止 dry-run 也阻断", d.status is ServiceStatus.BLOCKED, str(d))

    safety2 = Safety(SafetyLimits.from_config({"safety": {"max_spend_per_hour": 100}}))
    g = SubmitGate({}, safety=safety2, dry_run=False, business_allow={"buy": True})
    d2 = g.check("buy", "market_buy", {"cost": 500}, confirm=True, cost=500)
    check("Safety 金额超限 BLOCKED", d2.status is ServiceStatus.BLOCKED and "金额" in d2.reason,
          str(d2))

    class _RecordingSafety:
        def __init__(self):
            self.actions = []
            self.spends = []

        def raise_if_stopped(self):
            return None

        def check_spend(self, amount, label=""):
            return None

        def note_action(self, label=""):
            self.actions.append(label)
            return 1

        def note_spend(self, amount, label=""):
            self.spends.append((amount, label))

    s3 = _RecordingSafety()
    g3 = SubmitGate({}, safety=s3, dry_run=False, business_allow={"buy": True})
    o3, _ = g3.perform("buy", "market_buy", {}, submit=lambda: None,
                       verify=lambda: "ok", confirm=True, cost=300)
    check("真实成功写入 Safety 记账", o3.status is ServiceStatus.OK
          and s3.actions == ["buy.market_buy"] and s3.spends == [(300, "buy.market_buy")],
          f"{o3} {s3.actions} {s3.spends}")

    class _BrokenSafety(_RecordingSafety):
        def note_action(self, label=""):
            raise RuntimeError("记账失败")

    g4 = SubmitGate({}, safety=_BrokenSafety(), dry_run=False, business_allow={"buy": True})
    o4, _ = g4.perform("buy", "market_buy", {}, submit=lambda: None,
                       verify=lambda: "ok", confirm=True, cost=1)
    check("记账失败不影响成功结果", o4.status is ServiceStatus.OK, str(o4))


def test_gate_perform_dryrun() -> None:
    calls: list[str] = []
    g = SubmitGate({})
    outcome, decision = g.perform("buy", "market_buy", {"item": "x"},
                                  submit=lambda: calls.append("submit"),
                                  verify=lambda: calls.append("verify") or "ok")
    check("perform dry-run 不调用 submit/verify", calls == [] and outcome.submitted is False,
          f"{calls} {outcome}")
    check("perform dry-run 状态", outcome.status is ServiceStatus.DRY_RUN and decision.dry_run)
    check("perform dry-run 记录 would_submit",
          outcome.data.get("would_submit", {}).get("item") == "x")

    g2 = SubmitGate({}, dry_run=False, business_allow={"buy": True})
    calls2: list[str] = []
    o2, d2 = g2.perform("buy", "market_buy", {"item": "x"},
                        submit=lambda: calls2.append("submit"),
                        verify=lambda: calls2.append("verify") or "ok",
                        confirm=True)
    check("perform 真实提交且验证", calls2 == ["submit", "verify"] and o2.status is ServiceStatus.OK,
          f"{calls2} {o2}")


def test_gate_perform_failures() -> None:
    g = SubmitGate({}, dry_run=False, business_allow={"buy": True})

    def boom() -> None:
        raise RuntimeError("中断")

    o, _ = g.perform("buy", "a", {}, submit=boom, verify=lambda: "ok", confirm=True)
    check("提交异常 → UNKNOWN 不重试", o.status is ServiceStatus.UNKNOWN and o.submitted is True,
          str(o))
    o2, _ = g.perform("buy", "a", {}, submit=lambda: None,
                      verify=lambda: "failed", confirm=True)
    check("验证 failed → FAILED", o2.status is ServiceStatus.FAILED and o2.submitted)
    for verdict in ("unknown", ""):
        o3, _ = g.perform("buy", "a", {}, submit=lambda: None,
                          verify=lambda v=verdict: v, confirm=True)
        check(f"验证 {verdict or '空'} → UNKNOWN", o3.status is ServiceStatus.UNKNOWN)
    o4, _ = g.perform("buy", "a", {}, submit=lambda: None,
                      verify=lambda: "error:OCR 崩了", confirm=True)
    check("验证异常字符串 → UNKNOWN", o4.status is ServiceStatus.UNKNOWN)
    o5, _ = g.perform("buy", "a", {}, submit=lambda: None,
                      verify=lambda: (_ for _ in ()).throw(RuntimeError("verify 崩")),
                      confirm=True)
    check("验证抛异常 → UNKNOWN", o5.status is ServiceStatus.UNKNOWN)

    g2 = SubmitGate({}, dry_run=False)
    o6, _ = g2.perform("buy", "a", {}, submit=lambda: None, verify=lambda: "ok")
    check("真实未授权 perform 不提交", o6.status is ServiceStatus.BLOCKED and o6.submitted is False)


def test_result_and_context() -> None:
    r = make_result("buy", "market_buy", ServiceStatus.DRY_RUN, "原因",
                    data={"a": 1}, submit={"submitted": False})
    check("ServiceResult ok 含 dry_run", r.ok is True and r.submitted is False)
    check("ServiceResult to_dict", r.to_dict()["status"] == "dry_run")
    check("ServiceResult str", "buy.market_buy" in str(r) and "dry_run" in str(r))
    r2 = make_result("buy", "x", ServiceStatus.FAILED)
    check("ServiceResult failed not ok", r2.ok is False)

    ctx = ServiceContext.build({"a": 1})
    check("Context 默认 dry-run", ctx.dry_run is True and ctx.gate is not None
          and ctx.gate.dry_run is True)
    ctx.gate.set_dry_run(False)
    check("gate set_dry_run 生效", ctx.gate.dry_run is False)
    ctx_manual = ServiceContext(cfg={}, gate=None, dry_run=True)
    check("Context 自建闸门", ctx_manual.gate is not None and ctx_manual.gate.dry_run is True)
    logs: list[tuple] = []
    ctx2 = ServiceContext.build({}, dry_run=False, business_allow={"buy": True},
                                logger=lambda m, lv="info": logs.append((m, lv)))
    ctx2.log("hello")
    check("Context logger", logs == [("hello", "info")] and ctx2.dry_run is False)
    ServiceContext.build({}).log("no logger")  # 不应抛异常

    check("服务名列表", service_names() == ("buy", "sell", "craft", "exchange"))
    check("未知服务抛 KeyError",
          _raises(lambda: get_service("nope", ctx, object()), KeyError))
    from services_fakes import FakeBuyBackend  # noqa: E402
    check("注册表构造服务", get_service("buy", ctx, FakeBuyBackend()).business == "buy")


def _raises(fn, exc) -> bool:
    try:
        fn()
    except exc:
        return True
    except Exception:  # noqa: BLE001
        return False
    return False



def test_submit_hooks() -> None:
    """阶段 5B：SubmitGate 可选 hooks 的行为（默认 None 时阶段 4 行为不变）。"""
    class Hooks:
        def __init__(self):
            self.calls = []

        def before_submit(self, **kw):
            self.calls.append("before")

        def after_submit(self, **kw):
            self.calls.append("after:" + str(kw.get("submit_returned")))

        def after_verify(self, **kw):
            self.calls.append("verify:" + str(kw.get("status")))

    h = Hooks()
    g = SubmitGate({}, dry_run=False, business_allow={"buy": True}, hooks=h)
    o, _ = g.perform("buy", "market_buy", {"item": "x"}, submit=lambda: None,
                     verify=lambda: "ok", confirm=True)
    check("hooks 正常路径顺序",
          o.status is ServiceStatus.OK and h.calls == ["before", "after:True", "verify:ok"],
          str(h.calls))

    class RaiseBefore(Hooks):
        def before_submit(self, **kw):
            raise RuntimeError("journal down")

    h2 = RaiseBefore(); submitted = []
    g2 = SubmitGate({}, dry_run=False, business_allow={"buy": True}, hooks=h2)
    o2, _ = g2.perform("buy", "market_buy", {}, submit=lambda: submitted.append(1),
                       verify=lambda: "ok", confirm=True)
    check("hooks before 失败→BLOCKED 且未提交",
          o2.status is ServiceStatus.BLOCKED and not submitted and o2.submitted is False,
          str(o2))

    class RaiseAfter(Hooks):
        def after_submit(self, **kw):
            raise RuntimeError("disk full")

    g3 = SubmitGate({}, dry_run=False, business_allow={"buy": True}, hooks=RaiseAfter())
    o3, _ = g3.perform("buy", "market_buy", {}, submit=lambda: None,
                       verify=lambda: "ok", confirm=True)
    check("hooks after_submit 失败→UNKNOWN（提交已发生）",
          o3.status is ServiceStatus.UNKNOWN and o3.submitted is True, str(o3))

    class RaiseVerify(Hooks):
        def after_verify(self, **kw):
            raise RuntimeError("disk full")

    g4 = SubmitGate({}, dry_run=False, business_allow={"buy": True}, hooks=RaiseVerify())
    o4, _ = g4.perform("buy", "market_buy", {}, submit=lambda: None,
                       verify=lambda: "ok", confirm=True)
    check("hooks after_verify 失败→UNKNOWN", o4.status is ServiceStatus.UNKNOWN
          and o4.submitted is True, str(o4))

    class Boom:
        def __call__(self):
            raise RuntimeError("网络中断")

    h5 = Hooks()
    g5 = SubmitGate({}, dry_run=False, business_allow={"buy": True}, hooks=h5)
    o5, _ = g5.perform("buy", "market_buy", {}, submit=Boom(),
                       verify=lambda: "ok", confirm=True)
    check("提交异常时 hooks 记录 submit_returned=False",
          o5.status is ServiceStatus.UNKNOWN and "after:False" in h5.calls, str(h5.calls))

    class BoomAfterOnError(Hooks):
        def after_submit(self, **kw):
            raise RuntimeError("记录也失败")

    g6 = SubmitGate({}, dry_run=False, business_allow={"buy": True},
                    hooks=BoomAfterOnError())
    o6, _ = g6.perform("buy", "market_buy", {}, submit=Boom(),
                       verify=lambda: "ok", confirm=True)
    check("提交异常且记录失败仍 UNKNOWN", o6.status is ServiceStatus.UNKNOWN, str(o6))

    h6 = Hooks()
    ctx = ServiceContext.build({}, dry_run=False, business_allow={"buy": True},
                               hooks=h6)
    check("ServiceContext.build 传递 hooks", ctx.gate.hooks is h6)


def main() -> int:
    sys.path.insert(0, str(ROOT / "tests"))
    test_gate_defaults()
    test_gate_check()
    test_gate_safety()
    test_gate_perform_dryrun()
    test_gate_perform_failures()
    test_result_and_context()
    test_submit_hooks()
    print(f"[test_services_gate] pass={len(PASS)} fail={len(FAIL)}")
    for f in FAIL:
        print("  FAIL:", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
