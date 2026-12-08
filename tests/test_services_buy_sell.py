"""阶段 4：buy/sell 服务 dry-run 全流程 + 提交闸门分支测试（离线 fake）.

覆盖：
  * dry-run 执行完整编排（定位→读价→确认弹窗/表单）但绝不调用 submit；
  * dry-run 与实跑（fake 授权）调用序列差异仅在提交一步；
  * 提交前检查（未授权/未 confirm/Safety 停止/超预算）→ BLOCKED；
  * 未知/未校准模板与价格 → UNKNOWN，不猜测；
  * 提交异常 → UNKNOWN 且不重试；提交后验证 → OK/FAILED/UNKNOWN；
  * 成功判据（全选、单价、到手价下限、弹窗总价一致）。

用法: python tests/test_services_buy_sell.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from dfauto.services import ServiceContext, ServiceStatus, get_service  # noqa: E402
from dfauto.services.base import ServiceResult  # noqa: E402
from services_fakes import FakeBuyBackend, FakeSellBackend  # noqa: E402

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        PASS.append(name)
    else:
        FAIL.append(f"{name} :: {detail}")


def ctx_dry(cfg=None):
    return ServiceContext.build(cfg or {}, dry_run=True)


def ctx_real(allow=None):
    return ServiceContext.build({}, dry_run=False,
                                business_allow=allow or {"buy": True, "sell": True})


def buy(backend, ctx=None, **kwargs):
    return get_service("buy", ctx or ctx_dry(), backend).run(**kwargs)


def sell(backend, ctx=None, **kwargs):
    return get_service("sell", ctx or ctx_dry(), backend).run(**kwargs)


# --------------------------------------------------------------------- buy
def test_buy_dryrun_happy() -> None:
    b = FakeBuyBackend()
    b.prepare_result = {"dialog_open": True, "confirm_total": 200}
    r = buy(b, name="冷却液", qty=2, max_total=500)
    check("buy dry-run 状态", r.status is ServiceStatus.DRY_RUN, str(r))
    check("buy dry-run 不提交", b.submit_count == 0, str(b.calls))
    check("buy dry-run 执行完整编排", [c[0] for c in b.calls] ==
          ["find_item", "quote", "prepare_order", "cancel"], str(b.calls))
    check("buy dry-run 弹窗总价核对", r.data.get("would_submit", {}).get("total") == 200,
          str(r.data))
    check("buy dry-run 有提交裁决", (r.submit or {}).get("submitted") is False, str(r.submit))


def test_buy_dryrun_vs_real_only_submit() -> None:
    b1, b2 = FakeBuyBackend(), FakeBuyBackend()
    for b in (b1, b2):
        b.prepare_result = {"dialog_open": True, "confirm_total": 200}
    r_dry = buy(b1, name="冷却液", qty=2)
    r_real = buy(b2, ctx_real(), name="冷却液", qty=2, confirm=True)
    dry_seq = [c[0] for c in b1.calls if c[0] != "cancel"]
    real_seq = [c[0] for c in b2.calls if c[0] != "verify_bought"]
    check("buy 实跑成功", r_real.status is ServiceStatus.OK, str(r_real))
    check("buy 实跑提交一次", b2.submit_count == 1, str(b2.calls))
    check("buy 差异仅在提交",
          dry_seq == [c for c in real_seq if c != "submit"],
          f"dry={dry_seq} real={real_seq}")
    check("buy dry-run 未提交", r_dry.status is ServiceStatus.DRY_RUN and b1.submit_count == 0)


def test_buy_blocked_and_unknown() -> None:
    b = FakeBuyBackend()
    b.find_result = {"reason": "template_missing"}
    check("buy 模板缺失 UNKNOWN", buy(b, name="x").status is ServiceStatus.UNKNOWN)
    b.find_result = {"found": False, "reason": "nav_fail"}
    check("buy 导航失败 FAILED", buy(b, name="x").status is ServiceStatus.FAILED)
    b.find_result = {"found": False, "reason": "not_found"}
    check("buy 未找到 FAILED", buy(b, name="x").status is ServiceStatus.FAILED)
    b.find_result = None
    check("buy 未找到(None) FAILED", buy(b, name="x").status is ServiceStatus.FAILED)

    b2 = FakeBuyBackend()
    b2.quote_result = "bad"  # type: ignore[assignment]
    check("buy 读价非 dict UNKNOWN", buy(b2, name="x").status is ServiceStatus.UNKNOWN)
    b2.quote_result = {"unit_price": None, "reason": "uncalibrated"}
    check("buy 价格未校准 UNKNOWN", buy(b2, name="x").status is ServiceStatus.UNKNOWN)
    b2.quote_result = {"unit_price": 0}
    check("buy 单价非正 UNKNOWN", buy(b2, name="x").status is ServiceStatus.UNKNOWN)

    b3 = FakeBuyBackend()
    check("buy 单价超限 BLOCKED",
          buy(b3, name="x", max_unit_price=50).status is ServiceStatus.BLOCKED)
    check("buy 总价超限 BLOCKED",
          buy(b3, name="x", qty=3, max_total=250).status is ServiceStatus.BLOCKED)

    b4 = FakeBuyBackend()
    b4.prepare_result = {"dialog_open": False}
    check("buy 弹窗未出现 FAILED", buy(b4, name="x").status is ServiceStatus.FAILED)
    b4.prepare_result = "bad"  # type: ignore[assignment]
    check("buy 弹窗返回非法 FAILED", buy(b4, name="x").status is ServiceStatus.FAILED)

    b5 = FakeBuyBackend()
    b5.prepare_result = {"dialog_open": True, "confirm_total": None}
    r5 = buy(b5, name="x")
    check("buy 总价不可读 UNKNOWN", r5.status is ServiceStatus.UNKNOWN and b5.cancel_count == 1)
    b6 = FakeBuyBackend()
    b6.prepare_result = {"dialog_open": True, "confirm_total": 999}
    r6 = buy(b6, name="x")
    check("buy 总价不一致 FAILED", r6.status is ServiceStatus.FAILED and b6.cancel_count == 1)


def test_buy_invalid_and_cleanup() -> None:
    b = FakeBuyBackend()
    check("buy 空物品名 FAILED", buy(b, name=" ").status is ServiceStatus.FAILED)
    check("buy 数量非法 FAILED", buy(b, name="x", qty="a").status is ServiceStatus.FAILED)
    check("buy 数量为 0 FAILED", buy(b, name="x", qty=0).status is ServiceStatus.FAILED)
    check("buy 上限为负 FAILED", buy(b, name="x", max_total=-1).status is ServiceStatus.FAILED)
    b_obj = FakeBuyBackend()
    b_obj.find_result = object()  # 非 dict/非 None：_safe 走 repr 分支
    check("buy 非结构化定位结果仍可继续", buy(b_obj, name="x").status is ServiceStatus.DRY_RUN)

    b2 = FakeBuyBackend()
    b2.cancel_error = RuntimeError("cancel 失败")
    r = buy(b2, name="x")
    check("buy 清理异常不影响结果", r.status is ServiceStatus.DRY_RUN, str(r))


def test_buy_skip_confirm_path() -> None:
    """实机路径：账号开启「跳过购买确认」→ 点绿色购买条即成交，没有弹窗.

    因此金额/数量的核对必须发生在点击之前，点击只允许在 SubmitGate 内发生。
    """
    b = FakeBuyBackend()
    b.prepare_result = {"pending_submit": True, "qty_read": 2, "bar_total": 200}
    r = buy(b, ctx_real(), name="x", qty=2, confirm=True)
    check("跳过确认 实跑成功", r.status is ServiceStatus.OK, str(r))
    check("跳过确认 只提交一次", b.submit_count == 1, str(b.calls))

    b2 = FakeBuyBackend()
    b2.prepare_result = {"pending_submit": True, "qty_read": 2, "bar_total": 200}
    r2 = buy(b2, name="x", qty=2)
    check("跳过确认 dry-run 不点购买条",
          r2.status is ServiceStatus.DRY_RUN and b2.submit_count == 0, str(b2.calls))
    check("跳过确认 dry-run 金额已核对",
          r2.data.get("would_submit", {}).get("confirm_total") == 200, str(r2.data))

    # 数量被点到 5（实机踩过：盲点「+」把数量点到 23）→ 绝不提交
    b3 = FakeBuyBackend()
    b3.prepare_result = {"pending_submit": True, "qty_read": 5, "bar_total": 500}
    r3 = buy(b3, ctx_real(), name="x", qty=1, confirm=True)
    check("数量不一致中止且不提交",
          r3.status is ServiceStatus.FAILED and b3.submit_count == 0, str(r3))
    check("数量不一致原因", r3.data.get("reason") == "qty_mismatch", str(r3.data))

    b4 = FakeBuyBackend()
    b4.prepare_result = {"pending_submit": True, "qty_read": 1, "bar_total": 999}
    r4 = buy(b4, ctx_real(), name="x", qty=1, confirm=True)
    check("买条总价不一致中止且不提交",
          r4.status is ServiceStatus.FAILED and b4.submit_count == 0, str(r4))

    b5 = FakeBuyBackend()
    b5.prepare_result = {"pending_submit": True, "qty_read": 1, "bar_total": None}
    r5 = buy(b5, ctx_real(), name="x", qty=1, confirm=True)
    check("买条总价不可读 UNKNOWN 且不提交",
          r5.status is ServiceStatus.UNKNOWN and b5.submit_count == 0, str(r5))

    # 数量读不到时不拿数量卡死（靠总价兜底），仍可继续
    b6 = FakeBuyBackend()
    b6.prepare_result = {"pending_submit": True, "qty_read": None, "bar_total": 100}
    r6 = buy(b6, ctx_real(), name="x", qty=1, confirm=True)
    check("数量不可读时用总价兜底", r6.status is ServiceStatus.OK, str(r6))


def test_buy_record_delta_rules() -> None:
    """交易记录核验规则：记录里的数量是**同物品累计值**，只能看增量."""
    from dfauto.flows import GameFlows as GF

    delta = GF._market_record_delta_ok
    check("记录核验：无记录 → False", delta(None, None, 1) is False)
    check("记录核验：累计 23→24 通过", delta({"qty": 24}, {"qty": 23}, 1) is True)
    check("记录核验：累计未变 → False", delta({"qty": 24}, {"qty": 24}, 1) is False)
    check("记录核验：首次购买（无基线）→ 通过",
          delta({"qty": 1}, None, 1) is True)
    check("记录核验：首次购买数量读数缺失 → 通过", delta({"qty": None}, None, 1) is True)
    check("记录核验：基线有、后读不到 → False", delta({"qty": None}, {"qty": 5}, 1) is False)

    match = GF._market_record_match
    recs = [
        {"name": "原木木板", "qty": 24, "price": 4200},
        {"name": "航天冷却剂", "qty": 2, "price": 445903},
    ]
    check("记录匹配：认错别字", (match(recs, "原木木橱") or {}).get("price") == 4200)
    check("记录匹配：单价不符不命中",
          match(recs, "原木木板", unit_price=9000) is None)
    check("记录匹配：完全无关 → None", match(recs, "钛合金", unit_price=100) is None)


def test_buy_submit_gate_paths() -> None:
    b = FakeBuyBackend()
    r = buy(b, ctx_real(), name="x", confirm=False)
    check("buy 未 confirm 阻止提交", r.status is ServiceStatus.BLOCKED and b.submit_count == 0, str(r))
    b2 = FakeBuyBackend()
    r2 = buy(b2, ctx_real({"buy": False}), name="x", confirm=True)
    check("buy 未授权阻止提交", r2.status is ServiceStatus.BLOCKED and b2.submit_count == 0, str(r2))

    for verdict, expect in (("unknown", ServiceStatus.UNKNOWN),
                            ("failed", ServiceStatus.FAILED),
                            ("", ServiceStatus.UNKNOWN)):
        b3 = FakeBuyBackend()
        b3.verify_result = verdict
        r3 = buy(b3, ctx_real(), name="x", confirm=True)
        check(f"buy 验证 {verdict or '空'} → {expect.value}",
              r3.status is expect and b3.submit_count == 1, str(r3))

    b4 = FakeBuyBackend()
    b4.submit_error = RuntimeError("网络中断")
    r4 = buy(b4, ctx_real(), name="x", confirm=True)
    check("buy 提交异常 UNKNOWN 不重试",
          r4.status is ServiceStatus.UNKNOWN and b4.submit_count == 1, str(r4))


def test_buy_safety_stopped() -> None:
    from dfauto.safety import Safety
    safety = Safety()
    safety.emergency_stop("测试急停")
    ctx = ServiceContext.build({}, safety=safety, dry_run=True)
    r = buy(FakeBuyBackend(), ctx, name="x")
    check("buy Safety 停止 BLOCKED", r.status is ServiceStatus.BLOCKED, str(r))


# --------------------------------------------------------------------- sell
def test_sell_dryrun_happy() -> None:
    b = FakeSellBackend()
    r = sell(b, item="钛合金", price_floor=500)
    check("sell dry-run 状态", r.status is ServiceStatus.DRY_RUN, str(r))
    check("sell dry-run 不提交", b.submit_count == 0 and b.close_count == 1, str(b.calls))
    check("sell dry-run 完整编排", [c[0] for c in b.calls] ==
          ["find_item", "probe", "close_form"], str(b.calls))
    check("sell dry-run 表单成功判据", r.data.get("form", {}).get("selected_all") is True)


def test_sell_dryrun_vs_real_only_submit() -> None:
    b1, b2 = FakeSellBackend(), FakeSellBackend()
    r_dry = sell(b1, item="钛合金")
    r_real = sell(b2, ctx_real(), item="钛合金", confirm=True)
    dry_seq = [c[0] for c in b1.calls if c[0] != "close_form"]
    real_seq = [c[0] for c in b2.calls if c[0] not in ("submit", "verify_listed")]
    check("sell 实跑成功", r_real.status is ServiceStatus.OK, str(r_real))
    check("sell 实跑提交一次", b2.submit_count == 1, str(b2.calls))
    check("sell 差异仅在提交", dry_seq == [c for c in real_seq if c != "submit"],
          f"dry={dry_seq} real={real_seq}")
    check("sell dry-run 未提交", r_dry.status is ServiceStatus.DRY_RUN and b1.submit_count == 0)


def test_sell_unknown_and_failed() -> None:
    b = FakeSellBackend()
    b.find_result = {"reason": "template_missing"}
    check("sell 模板缺失 UNKNOWN", sell(b, item="x").status is ServiceStatus.UNKNOWN)
    b.find_result = {"reason": "not_found"}
    check("sell 未找到 FAILED", sell(b, item="x").status is ServiceStatus.FAILED)
    b.find_result = None
    check("sell 网格无目标 FAILED", sell(b, item="x").status is ServiceStatus.FAILED)
    check("sell 无参数 FAILED", sell(b).status is ServiceStatus.FAILED)

    b2 = FakeSellBackend()
    b2.probe_result = "bad"  # type: ignore[assignment]
    check("sell 表单非法 UNKNOWN", sell(b2, item="x").status is ServiceStatus.UNKNOWN)

    for reason, expect in (("form_not_open", ServiceStatus.FAILED),
                           ("uncalibrated", ServiceStatus.UNKNOWN)):
        b3 = FakeSellBackend()
        b3.probe_result = {"ok": False, "reason": reason}
        r = sell(b3, item="x")
        check(f"sell probe {reason} → {expect.value}",
              r.status is expect and b3.close_count >= 1, str(r))

    b4 = FakeSellBackend()
    b4.probe_result = {"ok": True, "form": {"qty": 3, "selected_all": False}}
    check("sell 未全选 FAILED", sell(b4, item="x").status is ServiceStatus.FAILED)
    b5 = FakeSellBackend()
    b5.probe_result = {"ok": True, "form": {"qty": None, "selected_all": True}}
    check("sell 数量不可读 UNKNOWN", sell(b5, item="x").status is ServiceStatus.UNKNOWN)
    b6 = FakeSellBackend()
    b6.probe_result = {"ok": True, "form": {"qty": 1, "selected_all": True,
                                            "price_input": 0}}
    check("sell 单价不可读 UNKNOWN", sell(b6, item="x").status is ServiceStatus.UNKNOWN)
    b7 = FakeSellBackend()
    r7 = sell(b7, item="x", price_floor=900)
    check("sell 到手价低于下限 BLOCKED", r7.status is ServiceStatus.BLOCKED, str(r7))

    b_obj = FakeSellBackend()
    b_obj.find_result = object()
    check("sell 非结构化定位结果仍可继续", sell(b_obj, item="x").status is ServiceStatus.DRY_RUN)

    b8 = FakeSellBackend()
    b8.close_error = RuntimeError("close 失败")
    check("sell 清理异常不影响结果", sell(b8, item="x").status is ServiceStatus.DRY_RUN)


def test_sell_form_keys_compat() -> None:
    for key in ("price_input", "lowest_price"):
        b = FakeSellBackend()
        b.probe_result = {"ok": True, "form": {"qty": 2, "selected_all": True,
                                               key: 800}}
        r = sell(b, item="x")
        check(f"sell 兼容表单单价字段 {key}", r.status is ServiceStatus.DRY_RUN, str(r))


def test_sell_submit_gate_paths() -> None:
    b = FakeSellBackend()
    r = sell(b, ctx_real(), item="x", confirm=False)
    check("sell 未 confirm 阻止提交", r.status is ServiceStatus.BLOCKED and b.submit_count == 0)

    for verdict, expect in (("unknown", ServiceStatus.UNKNOWN),
                            ("failed", ServiceStatus.FAILED)):
        b2 = FakeSellBackend()
        b2.verify_result = verdict
        r2 = sell(b2, ctx_real(), item="x", confirm=True)
        check(f"sell 验证 {verdict} → {expect.value}",
              r2.status is expect and b2.submit_count == 1, str(r2))
    b3 = FakeSellBackend()
    b3.submit_error = RuntimeError("中断")
    r3 = sell(b3, ctx_real(), item="x", confirm=True)
    check("sell 提交异常 UNKNOWN", r3.status is ServiceStatus.UNKNOWN and b3.submit_count == 1)

    from dfauto.safety import Safety
    safety = Safety()
    safety.emergency_stop("测试")
    ctx = ServiceContext.build({}, safety=safety, dry_run=True)
    r4 = sell(FakeSellBackend(), ctx, item="x")
    check("sell Safety 停止 BLOCKED", r4.status is ServiceStatus.BLOCKED, str(r4))


def test_record_match_price_band() -> None:
    """记录匹配：限价单成交价可以低于挂单价，±2% 硬过滤会把真成交判成没买到.

    2026-11-28 现场：提交 30,502 / 记录 29,047（-4.8%）、36,553 / 34,888（-4.6%），
    旧规则一律丢弃 → after=None → 判"没买到" → 每轮重复下单（弯刀连买 3 次）。
    """
    from dfauto.flows import GameFlows as GF

    recs = [
        {"name": "海盗弯刀", "qty": 3, "price": 29047},
        {"name": "原木木板", "qty": 24, "price": 4200},
    ]
    hit = GF._market_record_match(recs, "海盗弯刀", 30502)
    check("记录匹配：成交价低 4.8% 仍命中", (hit or {}).get("price") == 29047, str(hit))
    check("记录匹配：荒谬低价仍拒绝", GF._market_record_match(recs, "原木木板", 9000) is None)
    check("记录匹配：不认识的物品 → None",
          GF._market_record_match(recs, "钛合金", 100) is None)

    # 同一物品会按成交价分行（实测 13,508×1 与 14,073×2），核验要比**累计值**
    two = [{"name": "高精数显卡尺", "qty": 1, "price": 13508},
           {"name": "高精数显卡尺", "qty": 2, "price": 14073}]
    agg = GF._market_record_sum(two, "高精数显卡尺", 13800)
    check("记录累计：两行相加 = 3", (agg or {}).get("qty") == 3 and (agg or {}).get("rows") == 2,
          str(agg))
    check("记录累计：2→3 判为买到",
          GF._market_record_delta_ok(agg, {"qty": 2}, 1) is True)
    check("记录累计：3→3 不判买到",
          GF._market_record_delta_ok(agg, {"qty": 3}, 1) is False)


def test_sell_record_hit() -> None:
    """上架秒成交：售位立刻释放，只能靠出售记录右半屏证明本单成交.

    2026-11-28 现场（战地医疗箱 23:30）：提交 3 件 @187,011 → 秒成交，
    上架数量仍是 0/15、没有挂单卡、没有成功提示 → 四条判据全落空 → 判 failed，
    之后每 10 分钟重试一次「找不到物品」。
    """
    import types

    from dfauto import flows as F
    from dfauto.ocr import TextLine

    def line(text, x, y, w=1600):
        return TextLine(text=text, score=0.98, box=(x - 30, y - 8, x + 30, y + 8))

    lines = [
        line("购买记录", 70, 125), line("出售记录", 819, 125),
        line("海盗弯刀", 76, 151), line("战地医疗箱", 826, 151),
        line("2026/11/27", 1327, 192),
        line("29,047", 396, 245), line("187,011", 1136, 245),
        line("数量3", 74, 248), line("数量3", 822, 248),
    ]

    class _Frame:
        size = (1600, 900)

    class _Sess:
        _frame = _Frame()

        def read(self, force: bool = False):
            return lines

    class _Stub:
        s = _Sess()

        def __init__(self) -> None:
            self.logs: list[tuple[str, str]] = []

        def log(self, msg, level="info"):
            self.logs.append((level, msg))

        def _market_open_records(self):
            return True

    stub = _Stub()
    today = F.time.strftime("%Y/%m/%d")
    lines[4] = line(today, 1327, 192)          # 日期改成"今天"
    hit = F.GameFlows._market_sell_record_hit
    check("秒成交核验：金额+数量+当天命中", hit(stub, "战地医疗箱", qty=3, unit_price=187011) is True)
    check("秒成交核验：金额不符不认", hit(stub, "战地医疗箱", qty=3, unit_price=180000) is False)
    check("秒成交核验：左半屏买入行不算", hit(stub, "海盗弯刀", qty=3, unit_price=29047) is False)


def main() -> int:
    test_buy_dryrun_happy()
    test_buy_dryrun_vs_real_only_submit()
    test_buy_blocked_and_unknown()
    test_buy_invalid_and_cleanup()
    test_buy_skip_confirm_path()
    test_buy_record_delta_rules()
    test_record_match_price_band()
    test_sell_record_hit()
    test_buy_submit_gate_paths()
    test_buy_safety_stopped()
    test_sell_dryrun_happy()
    test_sell_dryrun_vs_real_only_submit()
    test_sell_unknown_and_failed()
    test_sell_form_keys_compat()
    test_sell_submit_gate_paths()
    print(f"[test_services_buy_sell] pass={len(PASS)} fail={len(FAIL)}")
    for f in FAIL:
        print("  FAIL:", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
