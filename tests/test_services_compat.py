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

    def click_norm(self, *args, **kwargs):
        self.clicks.append(args)

    def read(self, force=True, roi=None, scale=None):
        return [{"text": "确认 总价 200"}]

    def wait_for(self, pattern, timeout=0):
        return pattern if "购买成功" in pattern else None

    def click_text(self, word, timeout=1.0):
        self.clicks.append(("click_text", word))
        return word in ("兑换", "确认")


class _Ocr:
    def one(self, lines, pattern):
        return pattern == "确认"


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
        self._timer = None
        self._facility_open = True
        self._recipe_ok = True
        self._hit = object()
        self._price = 500

    # --- market primitives ---
    def _market_ensure(self, tab):
        return True

    def market_find_item(self, name, tab="buy"):
        return object()

    def _market_unit_price(self):
        return 100

    def _market_qty_plus_point(self):
        return None

    def _market_click(self, pattern, roi, tag, timeout=1.0):
        self.events.append(("click", pattern, tag))
        return True

    def _market_popup_total(self, lines):
        return 200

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
    check("buy adapter 准备订单", order.get("dialog_open") is True and
          order.get("confirm_total") == 200, str(order))
    backend.cancel()
    check("buy adapter 取消", ("cancel",) in flows.events)
    backend.submit()
    check("buy adapter 提交走原语", any(e[0] == "click" for e in flows.events))
    check("buy adapter 验证映射", backend.verify_bought("x", 1) == "ok")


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
    flows._timer = 10
    check("craft adapter 倒计时未变化=already",
          craft_backend.verify_started(10) == "already")
    flows._kind = "claim"
    check("craft adapter 可领取状态", craft_backend.read_state()["state"] == "claimable")
    check("craft adapter 领取映射", craft_backend.claim() is True)

    ex_backend = compat.GameFlowsExchangeBackend(flows)
    check("exchange adapter 定位", ex_backend.find_item("手术刀").get("found") is True)
    ex_backend.cancel()
    check("exchange adapter 取消", ("dismiss",) in flows.events)
    ex_backend.submit()
    check("exchange adapter 提交走确认", any(c[0] == "click_text" for c in flows.s.clicks))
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


def main() -> int:
    test_legacy_entrypoints()
    test_legacy_signatures()
    test_buy_backend_mapping()
    test_sell_backend_and_dryrun()
    test_craft_exchange_backend_mapping()
    test_service_constructors()
    test_import_boundary()
    print(f"[test_services_compat] pass={len(PASS)} fail={len(FAIL)}")
    for f in FAIL:
        print("  FAIL:", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
