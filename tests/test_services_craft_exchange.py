"""阶段 4：craft/exchange 服务测试（离线 fake）.

覆盖制造/领取/兑换的 dry-run 完整编排、提交闸门、未知状态、成功判据与
“dry-run 与实跑差异仅在提交一步”。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from dfauto.services import ServiceContext, ServiceStatus, get_service  # noqa: E402
from services_fakes import FakeCraftBackend, FakeExchangeBackend  # noqa: E402

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        PASS.append(name)
    else:
        FAIL.append(f"{name} :: {detail}")


def ctx_dry():
    return ServiceContext.build({}, dry_run=True)


def ctx_real():
    return ServiceContext.build({}, dry_run=False,
                                business_allow={"craft": True, "exchange": True})


def craft(b, ctx=None, **kw):
    return get_service("craft", ctx or ctx_dry(), b).run(**kw)


def exchange(b, ctx=None, **kw):
    return get_service("exchange", ctx or ctx_dry(), b).run(**kw)


# --------------------------------------------------------------------- craft
def test_craft_dryrun_and_real() -> None:
    b = FakeCraftBackend()
    r = craft(b, facility="pharmacy", item="止血带")
    check("craft dry-run 状态", r.status is ServiceStatus.DRY_RUN, str(r))
    check("craft dry-run 不提交", b.submit_count == 0, str(b.calls))
    check("craft dry-run 完整编排",
          [c[0] for c in b.calls] ==
          ["open_facility", "read_state", "select_recipe", "prepare", "close"],
          str(b.calls))

    b1, b2 = FakeCraftBackend(), FakeCraftBackend()
    r_dry = craft(b1, facility="pharmacy", item="止血带")
    r_real = craft(b2, ctx_real(), facility="pharmacy", item="止血带", confirm=True)
    dry_seq = [c[0] for c in b1.calls if c[0] != "close"]
    real_seq = [c[0] for c in b2.calls
                if c[0] not in ("submit_craft", "verify_started")]
    check("craft 实跑成功", r_real.status is ServiceStatus.OK, str(r_real))
    check("craft 差异仅在提交", dry_seq == [c for c in real_seq if c != "submit_craft"],
          f"dry={dry_seq} real={real_seq}")
    check("craft dry-run 未提交", r_dry.status is ServiceStatus.DRY_RUN and b1.submit_count == 0)


def test_craft_states() -> None:
    b = FakeCraftBackend()
    check("craft 空参数 FAILED",
          craft(b, facility="", item="x").status is ServiceStatus.FAILED)
    b.open_ok = False
    check("craft 导航失败 FAILED",
          craft(b, facility="f", item="i").status is ServiceStatus.FAILED)
    b2 = FakeCraftBackend()
    b2.state = "bad"  # type: ignore[assignment]
    check("craft 状态非法 UNKNOWN", craft(b2, facility="f", item="i").status is ServiceStatus.UNKNOWN)
    b3 = FakeCraftBackend()
    b3.state = {"state": "crafting"}
    r3 = craft(b3, facility="f", item="i")
    check("craft 制造中 BLOCKED", r3.status is ServiceStatus.BLOCKED and b3.submit_count == 0, str(r3))
    b4 = FakeCraftBackend()
    b4.state = {"state": "unknown"}
    check("craft 状态未知 UNKNOWN", craft(b4, facility="f", item="i").status is ServiceStatus.UNKNOWN)
    b5 = FakeCraftBackend()
    b5.recipe_ok = False
    check("craft 配方缺失 BLOCKED", craft(b5, facility="f", item="i").status is ServiceStatus.BLOCKED)

    for kind in ("replenish", "abort", "mystery"):
        b6 = FakeCraftBackend()
        b6.prepare_result = {"kind": kind}
        r6 = craft(b6, facility="f", item="i")
        expect = ServiceStatus.BLOCKED if kind in ("replenish", "abort") else ServiceStatus.UNKNOWN
        check(f"craft prepare {kind} → {expect.value}", r6.status is expect, str(r6))
    b7 = FakeCraftBackend()
    b7.prepare_result = {"kind": "replenish"}
    check("craft 材料不足+allow 仍 BLOCKED",
          craft(b7, facility="f", item="i", allow_materials=True).status is ServiceStatus.BLOCKED)
    b8 = FakeCraftBackend()
    b8.prepare_result = "bad"  # type: ignore[assignment]
    check("craft prepare 非法 UNKNOWN", craft(b8, facility="f", item="i").status is ServiceStatus.UNKNOWN)
    b_obj = FakeCraftBackend()
    b_obj.state = object()
    check("craft 非结构化状态 UNKNOWN", craft(b_obj, facility="f", item="i")
          .status is ServiceStatus.UNKNOWN)

    b9 = FakeCraftBackend()
    b9.close_error = RuntimeError("esc 失败")
    b9.state = {"state": "crafting"}
    check("craft 清理异常不影响结果", craft(b9, facility="f", item="i").status is ServiceStatus.BLOCKED)


def test_craft_claim() -> None:
    b = FakeCraftBackend()
    b.state = {"state": "claimable", "kind": "claim", "timer": None}
    r = craft(b, facility="pharmacy", item="止血带")
    check("craft 领取 dry-run", r.status is ServiceStatus.DRY_RUN, str(r))
    check("craft 领取 dry-run 不提交", b.submit_count == 0 and r.action == "craft_claim", str(b.calls))

    b2 = FakeCraftBackend()
    b2.state = {"state": "claimable", "kind": "claim", "timer": None}
    r2 = craft(b2, ctx_real(), facility="pharmacy", item="止血带", confirm=True)
    check("craft 领取实跑", r2.status is ServiceStatus.OK and b2.submit_count == 1, str(r2))
    b3 = FakeCraftBackend()
    b3.state = {"state": "claimable", "kind": "claim", "timer": None}
    b3.claim_ok = False
    r3 = craft(b3, ctx_real(), facility="pharmacy", item="止血带", confirm=True)
    check("craft 领取无法验证 UNKNOWN", r3.status is ServiceStatus.UNKNOWN, str(r3))

    b4 = FakeCraftBackend()
    b4.state = {"state": "idle", "kind": "claim", "timer": None}
    b4.prepare_result = {"kind": "claim", "timer": None}
    r4 = craft(b4, facility="pharmacy", item="止血带")
    check("craft prepare=claim 走领取", r4.action == "craft_claim" and r4.status is ServiceStatus.DRY_RUN)


def test_craft_gate_paths() -> None:
    b = FakeCraftBackend()
    r = craft(b, ctx_real(), facility="f", item="i", confirm=False)
    check("craft 未 confirm 阻止提交",
          r.status is ServiceStatus.BLOCKED and b.submit_count == 0, str(r))
    for verdict, expect in (("unknown", ServiceStatus.UNKNOWN),
                            ("failed", ServiceStatus.FAILED),
                            ("already", ServiceStatus.FAILED)):
        b2 = FakeCraftBackend()
        b2.verify_result = verdict
        r2 = craft(b2, ctx_real(), facility="f", item="i", confirm=True)
        check(f"craft 验证 {verdict} → {expect.value}",
              r2.status is expect and b2.submit_count == 1, str(r2))
    b3 = FakeCraftBackend()
    b3.submit_error = RuntimeError("中断")
    r3 = craft(b3, ctx_real(), facility="f", item="i", confirm=True)
    check("craft 提交异常 UNKNOWN", r3.status is ServiceStatus.UNKNOWN and b3.submit_count == 1)

    from dfauto.safety import Safety
    safety = Safety()
    safety.emergency_stop("测试")
    check("craft Safety 停止 BLOCKED",
          craft(FakeCraftBackend(), ServiceContext.build({}, safety=safety, dry_run=True),
                facility="f", item="i").status is ServiceStatus.BLOCKED)


# --------------------------------------------------------------------- exchange
def test_exchange_dryrun_and_real() -> None:
    b = FakeExchangeBackend()
    b.prepare_result = {"confirm_open": True, "cost": 1000}
    r = exchange(b, item="手术刀", department="医疗部门", qty=2, max_total=1200)
    check("exchange dry-run 状态", r.status is ServiceStatus.DRY_RUN, str(r))
    check("exchange dry-run 不提交", b.submit_count == 0 and b.cancel_count == 1, str(b.calls))
    check("exchange dry-run 完整编排",
          [c[0] for c in b.calls] ==
          ["open_department", "find_item", "read_price", "prepare_exchange", "cancel"],
          str(b.calls))

    b1, b2 = FakeExchangeBackend(), FakeExchangeBackend()
    r_dry = exchange(b1, item="手术刀")
    r_real = exchange(b2, ctx_real(), item="手术刀", confirm=True)
    dry_seq = [c[0] for c in b1.calls if c[0] != "cancel"]
    real_seq = [c[0] for c in b2.calls if c[0] not in ("submit", "verify_received")]
    check("exchange 实跑成功", r_real.status is ServiceStatus.OK, str(r_real))
    check("exchange 差异仅在提交", dry_seq == [c for c in real_seq if c != "submit"],
          f"dry={dry_seq} real={real_seq}")


def test_exchange_states() -> None:
    b = FakeExchangeBackend()
    check("exchange 空参数 FAILED", exchange(b, item="", department="").status is ServiceStatus.FAILED)
    check("exchange 数量非法 FAILED", exchange(b, item="x", qty="a").status is ServiceStatus.FAILED)
    check("exchange 数量为 0 FAILED", exchange(b, item="x", qty=0).status is ServiceStatus.FAILED)
    b.open_ok = False
    check("exchange 导航失败 FAILED", exchange(b, item="x").status is ServiceStatus.FAILED)
    b2 = FakeExchangeBackend()
    b2.find_result = None
    check("exchange 未找到 FAILED", exchange(b2, item="x").status is ServiceStatus.FAILED)
    b3 = FakeExchangeBackend()
    b3.find_result = {"reason": "template_missing"}
    check("exchange 模板缺失 UNKNOWN", exchange(b3, item="x").status is ServiceStatus.UNKNOWN)
    b4 = FakeExchangeBackend()
    b4.find_result = {"found": False, "reason": "not_found"}
    check("exchange found=False FAILED", exchange(b4, item="x").status is ServiceStatus.FAILED)
    b5 = FakeExchangeBackend()
    b5.price_result = "bad"  # type: ignore[assignment]
    check("exchange 价格非法 UNKNOWN", exchange(b5, item="x").status is ServiceStatus.UNKNOWN)
    b6 = FakeExchangeBackend()
    b6.price_result = {"unit_price": None, "reason": "uncalibrated"}
    check("exchange 价格未校准 UNKNOWN", exchange(b6, item="x").status is ServiceStatus.UNKNOWN)
    b7 = FakeExchangeBackend()
    b7.price_result = {"unit_price": 0}
    check("exchange 价格非正 UNKNOWN", exchange(b7, item="x").status is ServiceStatus.UNKNOWN)
    b8 = FakeExchangeBackend()
    check("exchange 超预算 BLOCKED",
          exchange(b8, item="x", qty=2, max_total=500).status is ServiceStatus.BLOCKED)
    b9 = FakeExchangeBackend()
    b9.prepare_result = {"confirm_open": False}
    check("exchange 确认弹窗缺失 FAILED", exchange(b9, item="x").status is ServiceStatus.FAILED)
    b10 = FakeExchangeBackend()
    b10.prepare_result = {"confirm_open": True, "cost": 999}
    r10 = exchange(b10, item="x")
    check("exchange 金额不一致 FAILED", r10.status is ServiceStatus.FAILED and b10.cancel_count == 1)
    b_close = FakeExchangeBackend()
    b_close.find_result = {"reason": "template_missing"}
    b_close.close_error = RuntimeError("close 失败")
    r_close = exchange(b_close, item="x")
    check("exchange 清理异常不影响结果", r_close.status is ServiceStatus.UNKNOWN, str(r_close))

    b_obj = FakeExchangeBackend()
    b_obj.find_result = object()
    check("exchange 非结构化定位仍可继续", exchange(b_obj, item="x").status is ServiceStatus.DRY_RUN)

    b11 = FakeExchangeBackend()
    b11.cancel_error = RuntimeError("cancel 失败")
    check("exchange 清理异常不影响结果", exchange(b11, item="x").status is ServiceStatus.DRY_RUN)


def test_exchange_gate_paths() -> None:
    # config 没有 allow_department_exchange：真实提交默认 BLOCKED（未授权能力）
    b = FakeExchangeBackend()
    r = get_service("exchange", ServiceContext.build({}, dry_run=False), b).run(
        item="x", confirm=True)
    check("exchange 无授权配置 BLOCKED", r.status is ServiceStatus.BLOCKED and b.submit_count == 0, str(r))

    b2 = FakeExchangeBackend()
    r2 = exchange(b2, ctx_real(), item="x", confirm=False)
    check("exchange 未 confirm BLOCKED", r2.status is ServiceStatus.BLOCKED and b2.submit_count == 0)

    for verdict, expect in (("unknown", ServiceStatus.UNKNOWN), ("failed", ServiceStatus.FAILED)):
        b3 = FakeExchangeBackend()
        b3.verify_result = verdict
        r3 = exchange(b3, ctx_real(), item="x", confirm=True)
        check(f"exchange 验证 {verdict} → {expect.value}",
              r3.status is expect and b3.submit_count == 1, str(r3))
    b4 = FakeExchangeBackend()
    b4.submit_error = RuntimeError("中断")
    r4 = exchange(b4, ctx_real(), item="x", confirm=True)
    check("exchange 提交异常 UNKNOWN", r4.status is ServiceStatus.UNKNOWN and b4.submit_count == 1)

    from dfauto.safety import Safety
    safety = Safety()
    safety.emergency_stop("测试")
    check("exchange Safety 停止 BLOCKED",
          exchange(FakeExchangeBackend(),
                   ServiceContext.build({}, safety=safety, dry_run=True), item="x")
          .status is ServiceStatus.BLOCKED)


class FakeBarterBackend(FakeExchangeBackend):
    """带按钮状态读取的兑换 backend（模拟以物换物的部门界面）。"""

    def __init__(self) -> None:
        super().__init__()
        # 默认：提交前按钮「兑换」（材料够）
        self.action_states = [{"action": "exchange", "label": "兑换"}]
        self.action_calls = 0

    def read_action(self, focus: bool = True):
        self.calls.append(("read_action", focus))
        idx = min(self.action_calls, len(self.action_states) - 1)
        self.action_calls += 1
        return self.action_states[idx]


def test_exchange_barter_button_gate() -> None:
    # 1) 按钮「兑换」= 材料够 → 允许编排；dry-run 不提交
    b = FakeBarterBackend()
    r = exchange(b, item="钛合金")
    check("barter 材料够可继续(dry-run)",
          r.status is ServiceStatus.DRY_RUN and b.submit_count == 0, str(r))
    check("barter 记录按钮状态",
          any(c[0] == "read_action" for c in b.calls) and r.data.get("barter") is True, str(b.calls))

    # 2) 按钮「一键补齐」= 材料不足 → BLOCKED，绝不点提交/补齐
    b2 = FakeBarterBackend()
    b2.action_states = [{"action": "one_click_fill", "label": "一键补齐"}]
    r2 = exchange(b2, item="钛合金")
    check("barter 材料不足 BLOCKED",
          r2.status is ServiceStatus.BLOCKED and b2.submit_count == 0, str(r2))
    check("barter 材料不足不触发补齐点击",
          not any(c[0] == "prepare_exchange" for c in b2.calls), str(b2.calls))

    # 3) 按钮读不到 → UNKNOWN，拒绝猜测
    b3 = FakeBarterBackend()
    b3.action_states = [{"action": None, "reason": "unreadable"}]
    r3 = exchange(b3, item="钛合金")
    check("barter 按钮不可读 UNKNOWN",
          r3.status is ServiceStatus.UNKNOWN and b3.submit_count == 0, str(r3))

    # 4) 提交后按钮由兑换翻成一键补齐 → 即便无成功弹窗也判成功
    b4 = FakeBarterBackend()
    b4.verify_result = "unknown"  # 弹窗没抓到
    b4.action_states = [
        {"action": "exchange", "label": "兑换"},     # 提交前
        {"action": "one_click_fill", "label": "一键补齐"},  # 提交后复核(verify)
        {"action": "one_click_fill", "label": "一键补齐"},  # 提交后记录(data)
    ]
    r4 = exchange(b4, ctx_real(), item="钛合金", confirm=True)
    check("barter 按钮翻转判为兑换成功",
          r4.status is ServiceStatus.OK and b4.submit_count == 1, str(r4))

    # 5) 强制 barter=False 时即使 backend 有 read_action 也走旧币价路径
    b5 = FakeBarterBackend()
    r5 = exchange(b5, item="x", barter=False)
    check("barter=False 回退旧币价路径",
          r5.status is ServiceStatus.DRY_RUN and not any(c[0] == "read_action" for c in b5.calls),
          str(b5.calls))


def main() -> int:
    test_craft_dryrun_and_real()
    test_craft_states()
    test_craft_claim()
    test_craft_gate_paths()
    test_exchange_dryrun_and_real()
    test_exchange_states()
    test_exchange_gate_paths()
    test_exchange_barter_button_gate()
    print(f"[test_services_craft_exchange] pass={len(PASS)} fail={len(FAIL)}")
    for f in FAIL:
        print("  FAIL:", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
