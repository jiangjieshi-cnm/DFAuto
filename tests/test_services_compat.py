"""阶段 4：兼容适配层测试（离线 stub）.

验证：
  * 旧入口（flows/sellflow/tools）仍在且签名未被破坏；
  * legacy driver → backend → service 的适配映射正确；
  * 旧入口清单与 canonical 服务一一对应；
  * services 包导入不触发 legacy 模块（依赖边界）；
  * 通过 SellFlowBackend 的 dry-run 仍不提交。
"""
from __future__ import annotations

import inspect
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from dfauto.services import ServiceContext, ServiceStatus  # noqa: E402
from dfauto.services import compat  # noqa: E402

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        PASS.append(name)
    else:
        FAIL.append(f"{name} :: {detail}")


class _Frame:
    def ncenter(self, hit):
        return (0.5, 0.5)


class _Session:
    def __init__(self):
        self.clicks = []
        self._frame = _Frame()
        # verify_received 的弹窗兜底判据；默认「有弹窗」，负例里手动置 None
        self.popup = "购买成功"

    def click_norm(self, *args, **kwargs):
        # 2026-12-04：带上动作名，否则断言里 c[0] 是坐标数字，
        # 分不清是 click_text 还是 click_norm 点的。
        self.clicks.append(("click_norm",) + args)

    def read(self, force=True, roi=None, scale=None):
        return [{"text": "确认 总价 200"}]

    def wait_for(self, pattern, timeout=0):
        return self.popup

    def click_text(self, word, timeout=1.0):
        self.clicks.append(("click_text", word))
        return word in ("兑换", "确认")


class _Ocr:
    def __init__(self):
        # 屏幕上"有哪些按钮字"；兑换判定测试会改这个集合
        self.present = {"确认"}

    def one(self, lines, pattern):
        return pattern in self.present


class StubGameFlows:
    """只实现 compat 适配器用到的原语，绝不触达游戏。"""

    def __init__(self):
        self.s = _Session()
        self.ocr = _Ocr()
        self.A = SimpleNamespace(ANCHORS={
            "market": {
                "rois": {"detail_action": (0.5, 0.5, 0.9, 0.9),
                         "confirm_buttons": (0.3, 0.5, 0.7, 0.9)},
                "points": {"buy_button": (0.8, 0.8), "qty_plus": (0.7, 0.6),
                           "confirm": (0.5, 0.7), "sell_button": (0.8, 0.8),
                           "confirm_sell": (0.5, 0.7), "price_input": (0.5, 0.5)},
            },
            "department": {
                "rois": {"detail": (0.6, 0.2, 0.9, 0.6)},
                "points": {"buy_button": (0.8, 0.8)},
            },
        })
        self.events = []
        self._kind = "craft"
        # 2026-12-02：verify_bought 现在按 loop.batch_fsm.verify_buy_records 分流。
        # 本测试要验「提交后走交易记录增量核验」这条老路径，显式把开关打开。
        self.cfg = {"loop": {"batch_fsm": {"verify_buy_records": True}}}
        self._timer = None
        self._facility_open = True
        self._recipe_ok = True
        self._hit = object()
        self._price = 500
        self.holds = []

    # --- market primitives ---
    def _market_ensure(self, tab):
        return True

    def market_find_item(self, name, tab="buy"):
        # 2026-12-02：market_find_item 改成纯搜索后返回 SearchHit（.text 命中文本），
        # 假件还返回裸 object() → compat 记日志 hit.text 直接 AttributeError。
        class _Hit:
            text = name

        return _Hit()

    def _market_unit_price(self):
        return 100

    def _market_qty_plus_point(self):
        return None

    def _market_click(self, pattern, roi, tag, timeout=1.0):
        self.events.append(("click", pattern, tag))
        return True

    def _market_popup_total(self, lines):
        return 200

    def _market_set_qty(self, qty):
        self.events.append(("set_qty", qty))
        return qty

    def _market_bar_total(self, roi=None, expected=None):
        # flows._market_bar_total 增加了 roi/expected（多尺度投票 + 预期值校验），
        # 桩需同签名，否则 services.buy 传入 expected= 会 TypeError。
        return 200

    def _market_dialog_open(self):
        return False

    def _market_commit_buy(self, expected_total=None):
        self.events.append(("commit_buy", expected_total))
        return "committed"

    def _market_records_snapshot(self):
        self.events.append(("records_snapshot",))
        return {"recs": [{"name": "x", "qty": 1, "price": 100}], "sig": "sig-before"}

    def _market_verify_buy_in_records(self, name, qty=0, unit_price=None, baseline=None):
        """实机不弹成功提示：成交判据改为「交易记录」增量核验。"""
        self.events.append(("verify_records", name, qty))
        return bool(getattr(self, "records_hit", True))

    def _market_cancel_confirm(self):
        self.events.append(("cancel",))

    def click_text(self, word, timeout=1.0):
        self.events.append(("click_text", word))
        return word in ("兑换", "确认")

    def dismiss_any_popup(self):
        self.events.append(("dismiss",))

    # --- craft primitives ---
    def open_facility(self, facility):
        return self._facility_open

    def action_kind(self):
        return (self._kind, None)

    def _read_timer(self):
        return self._timer

    def select_recipe(self, item):
        return self._recipe_ok

    def click_action(self, expect=None):
        self.events.append(("click_action", expect))
        return expect or "craft"

    def _verify_started(self, timeout=3.5):
        return True

    def claim_from_production(self):
        self.events.append(("claim",))
        return True

    def esc(self):
        self.events.append(("esc",))

    # --- department primitives ---
    def open_department(self, department):
        return True

    def find_department_item(self, name, max_scroll=6):
        return self._hit

    # 兑换详情材料栏「持有」那一列的数字（按图标从左到右）
    def dept_hold_signature(self):
        return tuple(self.holds)

    def log(self, msg, level="info"):
        # compat 的兑换判定会往循环日志里写结论，假件也要有个 sink
        self.events.append(("log", str(msg)))


class StubSellFlow:
    def __init__(self, templates_dir):
        self.templates = Path(templates_dir)
        self.events = []
        self.io = type("IO", (), {"shot": lambda self: object()})()

    def identify_cells(self, img, tpl, threshold=0.8):
        return [{"x": 0.4, "y": 0.3, "r": 1, "c": 1}]

    def match_icon(self, img, tpl):
        return [{"x": 0.4, "y": 0.3}]

    def batch_probe(self, cell, undercut=True):
        self.events.append(("probe", dict(cell), undercut))
        return {"ok": True, "form": {"qty": 2, "selected_all": True,
                                     "price_input": 900, "expected_income": 1566}}

    def submit_listing(self, price=None, qty=None, confirm=False):
        self.events.append(("submit_listing", price, qty, confirm))

    def close_form(self):
        self.events.append(("close_form",))


def test_legacy_entrypoints() -> None:
    inv = compat.LEGACY_ENTRYPOINTS
    check("旧入口清单覆盖四类业务",
          set(inv) == {"buy", "sell", "craft", "exchange"}, str(set(inv)))
    for biz, rows in inv.items():
        check(f"旧入口 {biz} 有 canonical",
              rows and all(r["role"] in ("legacy_driver", "tool") for r in rows))
        check(f"旧入口 {biz} canonical 指向 services",
              all("services." in r["canonical"] for r in rows))


def test_legacy_signatures() -> None:
    from dfauto.flows import GameFlows
    from dfauto.sellflow import SellFlow

    sig = inspect.signature(GameFlows.market_buy)
    check("旧 market_buy 签名保持",
          list(sig.parameters)[:5] == ["self", "name", "qty", "max_unit_price", "max_total"],
          str(sig))
    sig2 = inspect.signature(GameFlows.market_sell)
    check("旧 market_sell 签名保持",
          list(sig2.parameters)[:5] == ["self", "name", "qty", "unit_price",
                                        "min_unit_price"], str(sig2))
    sig3 = inspect.signature(SellFlow.submit_listing)
    check("旧 submit_listing 仍需 confirm", "confirm" in sig3.parameters, str(sig3))
    for name in ("market_buy", "market_sell", "craft_one", "buy_department_item"):
        check(f"旧入口存在 GameFlows.{name}", hasattr(GameFlows, name))


def test_buy_backend_mapping() -> None:
    flows = StubGameFlows()
    backend = compat.GameFlowsBuyBackend(flows)
    found = backend.find_item("冷却液")
    check("buy adapter 定位", found.get("found") is True and "cell" in found, str(found))
    check("buy adapter 读价", backend.quote().get("unit_price") == 100)
    order = backend.prepare_order(2)
    check("buy adapter 准备订单（跳过确认路径）",
          order.get("pending_submit") is True and order.get("bar_total") == 200
          and order.get("qty_read") == 2, str(order))
    check("buy adapter 准备阶段绝不点购买条",
          not any(e[0] == "commit_buy" for e in flows.events), str(flows.events))
    backend.cancel()
    check("buy adapter 无弹窗时不误点取消", ("cancel",) not in flows.events, str(flows.events))
    backend.submit()
    check("buy adapter 提交才点购买条", ("commit_buy", 200) in flows.events, str(flows.events))
    check("buy adapter 验证走交易记录", backend.verify_bought("x", 1) == "ok"
          and ("verify_records", "x", 1) in flows.events)
    flows.records_hit = False
    check("交易记录未命中→unknown（不猜测成功）", backend.verify_bought("x", 1) == "unknown")


def test_sell_backend_and_dryrun() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, "钛合金_sell.png").write_bytes(b"dummy")
        flow = StubSellFlow(tmp)
        backend = compat.SellFlowBackend(flow, templates_dir=tmp)
        cell = backend.find_item("钛合金")
        check("sell adapter 定位", isinstance(cell, dict) and cell.get("x") == 0.4, str(cell))
        ctx = ServiceContext.build({}, dry_run=True)
        from dfauto.services import get_service
        r = get_service("sell", ctx, backend).run(item="钛合金", price_floor=100)
        check("sell adapter dry-run", r.status is ServiceStatus.DRY_RUN, str(r))
        check("sell adapter dry-run 未提交",
              not any(e[0] == "submit_listing" for e in flow.events), str(flow.events))
        missing = backend.find_item("不存在")
        check("sell adapter 模板缺失显式返回", missing.get("reason") == "template_missing")


def test_craft_exchange_backend_mapping() -> None:
    flows = StubGameFlows()
    craft_backend = compat.GameFlowsCraftBackend(flows)
    check("craft adapter 状态映射", craft_backend.read_state()["state"] == "idle")
    check("craft adapter 制造验证", craft_backend.verify_started(None) == "ok")
    # 2026-11-23 事故回归：空闲制造页的「08:00:00」是配方耗时，开工后只少几秒。
    # 以前这条被当成「本来就在制造」，把真开工记成 failed（TTV / 防弹背心两批）。
    flows._timer = 10
    check("craft adapter 提交后计时未变化也算开工（不再误判 already）",
          craft_backend.verify_started(10) == "ok")
    check("craft adapter 空闲页 prepare 不把配方耗时当 pre_timer",
          craft_backend.prepare().get("timer") is None)
    flows._kind = "abort"
    check("craft adapter 设施在制时才读 pre_timer",
          craft_backend.prepare().get("timer") == 10)
    flows._kind = "idle"
    flows._kind = "claim"
    check("craft adapter 可领取状态", craft_backend.read_state()["state"] == "claimable")
    check("craft adapter 领取映射", craft_backend.claim() is True)

    ex_backend = compat.GameFlowsExchangeBackend(flows)
    check("exchange adapter 定位", ex_backend.find_item("手术刀").get("found") is True)
    ex_backend.cancel()
    check("exchange adapter 取消", ("dismiss",) in flows.events)
    ex_backend.submit()
    # 2026-12-04：改成在弹窗安全区里精确点「确认」（click_norm），不再全屏
    # click_text 模糊匹配——那次点到了按钮外，材料没动却报"已点确认"。
    check("exchange adapter 提交走弹窗确认",
          any(c[0] in ("click_text", "click_norm") for c in flows.s.clicks))
    check("exchange adapter 验证", ex_backend.verify_received("手术刀") == "ok")


def test_service_constructors() -> None:
    flows = StubGameFlows()
    ctx = ServiceContext.build({}, dry_run=True)
    services = compat.services_for_flows(flows, ctx)
    check("services_for_flows 返回三类服务",
          set(services) == {"buy", "craft", "exchange"}, str(set(services)))
    check("compat 构造 sell 服务", compat.sell_service(StubSellFlow(ROOT / "data" / "templates"), ctx)
          .business == "sell")


def test_import_boundary() -> None:
    code = (
        "import sys; sys.path.insert(0, r'%s');"
        "import dfauto.services, dfauto.services.compat;"
        "assert 'dfauto.flows' not in sys.modules, 'flows imported';"
        "assert 'dfauto.sellflow' not in sys.modules, 'sellflow imported';"
        "assert 'dfauto.fastio' not in sys.modules, 'fastio imported';"
        "print('boundary-ok')" % (ROOT / "src")
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    check("services 导入不加载 legacy/L0", proc.returncode == 0 and "boundary-ok" in proc.stdout,
          proc.stdout + proc.stderr)


def test_exchange_verify_by_holdings() -> None:
    """2026-12-04：以物换物成交不弹任何成功提示，只能看材料栏数字变小。

    事故：机械工蜂每次换完金币 4→3、咖啡豆 2→1，旧 verify_received 只等弹窗，
    永远 unknown → 每轮重复兑换，材料被反复消耗。
    """
    flows = StubGameFlows()
    ex = compat.GameFlowsExchangeBackend(flows)
    ex.find_item("机械工蜂")

    flows.holds = [4, 2]
    ex.read_action(focus=True)                 # 提交前记下 (4, 2)
    check("exchange 提交前记下持有指纹", ex._holds_before == (4, 2), str(ex._holds_before))

    flows.holds = [3, 1]
    check("exchange 持有数变小即判成交", ex.verify_received("机械工蜂") == "ok")

    # 持有没动 → 不能报 ok，必须继续等弹窗；弹窗也没有就如实说 unknown
    flows.holds = [3, 1]
    ex.read_action(focus=True)
    flows.holds = [3, 1]
    flows.s.popup = None
    check("exchange 材料没动且无弹窗 → unknown",
          ex.verify_received("机械工蜂") == "unknown")


def test_exchange_verify_by_button_flip() -> None:
    """持有数字读不出来时，靠「兑换 → 一键补齐」翻面判成交.

    2026-12-04 04:24 实跑：确认点了、材料其实扣了，但材料栏那排小字没读到，
    持有前后都是空 → 又报 unknown_hold。游戏自己的按钮才是现成的信号：
    料够时是「兑换」，扣完料就变「一键补齐」。
    """
    flows = StubGameFlows()
    ex = compat.GameFlowsExchangeBackend(flows)
    ex.find_item("机械工蜂模型")

    flows.ocr.present = {"确认", "兑换"}
    ex.read_action(focus=True)              # 提交前：按钮是「兑换」
    check("exchange 提交前按钮读到「兑换」", ex._label_before == "exchange")

    flows.holds = []                        # 材料栏读不出来（实跑发生过）
    flows.ocr.present = {"确认", "一键补齐"}
    flows.s.popup = None
    check("exchange 按钮翻成「一键补齐」即判成交",
          ex.verify_received("机械工蜂模型") == "ok")


def test_exchange_flip_not_evidence_when_already_fill() -> None:
    """提交前就是「一键补齐」（料不够）→ 之后读到补齐不算成交证据."""
    flows = StubGameFlows()
    ex = compat.GameFlowsExchangeBackend(flows)
    ex.find_item("机械工蜂模型")
    flows.ocr.present = {"确认", "一键补齐"}
    ex.read_action(focus=True)
    flows.holds = []
    flows.s.popup = None
    check("exchange 一直是一键补齐 → 不判成交",
          ex.verify_received("机械工蜂模型") == "unknown")


def main() -> int:
    test_legacy_entrypoints()
    test_legacy_signatures()
    test_buy_backend_mapping()
    test_sell_backend_and_dryrun()
    test_craft_exchange_backend_mapping()
    test_exchange_verify_by_holdings()
    test_exchange_verify_by_button_flip()
    test_exchange_flip_not_evidence_when_already_fill()
    test_service_constructors()
    test_import_boundary()
    print(f"[test_services_compat] pass={len(PASS)} fail={len(FAIL)}")
    for f in FAIL:
        print("  FAIL:", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
