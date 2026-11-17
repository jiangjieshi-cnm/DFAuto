"""兼容适配层：把 legacy driver（flows / sellflow）包装成服务 backend.

阶段 4 的迁移策略（ADR-0013）：
* **不删除**旧实现：``flows.GameFlows.market_buy/market_sell/craft_one/
  buy_department_item``、``sellflow.SellFlow.batch_sell/submit_listing``、
  ``tools/sell_*.py`` 全部保留，旧入口可继续工作；
* 服务层是唯一的**生产编排**：业务决策、成功判据、提交闸门都在 services 内；
  旧实现降级为“底层原语 driver”，只在本模块被适配调用；
* 旧入口与新服务并存一个版本，配置开关为 ``automation.dry_run`` 与
  ``safety.allow_market_*``；阶段 5 监督层接入后再评估停用旧入口；
* 本模块是唯一允许 import legacy 模块的文件；其他 services 文件只依赖
  ``base`` 与注入的 backend（由测试静态检查保证）。

注意：本模块的方法都是“动作原语”的转接，不在本模块做提交；提交只发生在
``SubmitGate.perform`` 内。真实游戏运行本阶段不做（D 类测试未授权）。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from . import get_service
from .base import ServiceContext


# 旧入口清单（供验收/文档一致性检查；role: canonical / legacy_driver / tool）
LEGACY_ENTRYPOINTS: dict[str, list[dict[str, str]]] = {
    "buy": [
        {"module": "dfauto.flows", "symbol": "GameFlows.market_buy",
         "role": "legacy_driver", "canonical": "services.buy.BuyService"},
        {"module": "tools.buy_coolant", "symbol": "main",
         "role": "tool", "canonical": "services.buy.BuyService"},
    ],
    "sell": [
        {"module": "dfauto.flows", "symbol": "GameFlows.market_sell",
         "role": "legacy_driver", "canonical": "services.sell.SellService"},
        {"module": "dfauto.sellflow", "symbol": "SellFlow.batch_sell",
         "role": "legacy_driver", "canonical": "services.sell.SellService"},
        {"module": "dfauto.sellflow", "symbol": "SellFlow.submit_listing",
         "role": "legacy_driver", "canonical": "services.sell.SellService"},
        {"module": "tools.sell_ttv", "symbol": "main", "role": "tool",
         "canonical": "services.sell.SellService"},
    ],
    "craft": [
        {"module": "dfauto.flows", "symbol": "GameFlows.craft_one",
         "role": "legacy_driver", "canonical": "services.craft.CraftService"},
        {"module": "dfauto.flows", "symbol": "GameFlows.claim_from_production",
         "role": "legacy_driver", "canonical": "services.craft.CraftService"},
        {"module": "tools.craft_cycle", "symbol": "main", "role": "tool",
         "canonical": "services.craft.CraftService"},
    ],
    "exchange": [
        {"module": "dfauto.flows", "symbol": "GameFlows.buy_department_item",
         "role": "legacy_driver", "canonical": "services.exchange.ExchangeService"},
    ],
}


# --------------------------------------------------------------------- 交易行购买
class GameFlowsBuyBackend:
    """购买 backend：复用 ``GameFlows`` 的读价/点按/弹窗原语。"""

    def __init__(self, flows: Any) -> None:
        self.flows = flows
        self._cell: dict | None = None

    def find_item(self, name: str) -> dict:
        f = self.flows
        if not f._market_ensure("buy"):
            return {"found": False, "reason": "nav_fail"}
        hit = f.market_find_item(name, tab="buy")
        if hit is None:
            return {"found": False, "reason": "not_found"}
        nx, ny = f.s._frame.ncenter(hit)
        self._cell = {"x": nx, "y": ny}
        return {"found": True, "cell": self._cell}

    def quote(self) -> dict:
        f = self.flows
        if self._cell is None:
            return {"unit_price": None, "reason": "no_cell"}
        f.s.click_norm(self._cell["x"], self._cell["y"], tag="market_item")
        time.sleep(0.9)
        price = f._market_unit_price()
        if price is None:
            return {"unit_price": None, "reason": "unreadable"}
        return {"unit_price": int(price)}

    def prepare_order(self, qty: int) -> dict:
        f = self.flows
        if qty > 1:
            pt = f._market_qty_plus_point()
            for _ in range(qty - 1):
                if pt is not None:
                    f.s.click_norm(*pt, tag="market_qty_plus")
                else:
                    f.s.click_norm(*f.A.ANCHORS["market"]["points"]["qty_plus"],
                                   tag="market_qty_plus(anchor)")
                time.sleep(0.3)
        act_roi = f.A.ANCHORS["market"]["rois"]["detail_action"]
        if not f._market_click(r"^购买$", act_roi, "market_buy_button", timeout=0.8):
            f.s.click_norm(*f.A.ANCHORS["market"]["points"]["buy_button"],
                           tag="market_buy_button(anchor)")
        time.sleep(1.0)
        lines = f.s.read(force=True)
        if not (f.ocr.one(lines, "确认") or f.ocr.one(lines, "确定")):
            if f.s.wait_for("确认|确定", timeout=2.5) is None:
                return {"dialog_open": False}
            lines = f.s.read()
        return {"dialog_open": True, "confirm_total": f._market_popup_total(lines)}

    def cancel(self) -> None:
        self.flows._market_cancel_confirm()

    def submit(self) -> None:
        f = self.flows
        btn_roi = f.A.ANCHORS["market"]["rois"]["confirm_buttons"]
        if not f._market_click(r"^确认$", btn_roi, "market_confirm_ok", timeout=1.0):
            if not f._market_click(r"^确定$", btn_roi, "market_confirm_ok", timeout=1.0):
                f.s.click_norm(*f.A.ANCHORS["market"]["points"]["confirm"],
                               tag="market_confirm_ok(anchor)")

    def verify_bought(self, name: str, qty: int) -> str:
        # GameFlows 用 wait_for 等成功的文本；等不到不猜测为失败 → unknown
        return "ok" if self.flows.s.wait_for("购买成功", timeout=6.0) else "unknown"


# --------------------------------------------------------------------- 批量出售
class SellFlowBackend:
    """出售 backend：复用 ``SellFlow`` 的网格/表单原语。"""

    def __init__(self, flow: Any, templates_dir: str | Path | None = None) -> None:
        self.flow = flow
        if templates_dir is None:
            from ..sellflow import ROOT  # 延迟 import，保持 services 包导入轻量
            templates_dir = ROOT / "data" / "templates"
        self.templates_dir = Path(templates_dir)

    def _template(self, item: str) -> Path | None:
        tpl_sell = self.templates_dir / f"{item}_sell.png"
        if tpl_sell.exists():
            return tpl_sell
        tpl = self.templates_dir / f"{item}.png"
        return tpl if tpl.exists() else None

    def find_item(self, item: str) -> dict | None:
        tpl = self._template(item)
        if tpl is None:
            return {"reason": "template_missing"}
        img = self.flow.io.shot()
        if tpl.name.endswith("_sell.png"):
            hits = self.flow.identify_cells(img, tpl, threshold=0.80)
        else:
            hits = self.flow.match_icon(img, tpl)
        if not hits:
            return {"reason": "not_found"}
        return dict(hits[0])

    def probe(self, cell: dict, undercut: bool = True) -> dict:
        return self.flow.batch_probe(cell, undercut=undercut)

    def submit(self, cell: dict, unit_price: int, qty: int) -> None:
        # submit_listing 内部会复核表单仍在，再点唯一提交按钮 LIST_BTN
        self.flow.submit_listing(price=unit_price, qty=qty, confirm=True)

    def verify_listed(self, item: str, qty: int) -> str:
        # SellFlow 没有“上架成功”OCR 原语；显式 unknown，绝不猜测成功
        return "unknown"

    def close_form(self) -> None:
        self.flow.close_form()


# --------------------------------------------------------------------- 制造
class GameFlowsCraftBackend:
    """制造 backend：复用 ``GameFlows`` 的设施/配方/主按钮原语。"""

    def __init__(self, flows: Any) -> None:
        self.flows = flows

    def open_facility(self, facility: str) -> bool:
        return bool(self.flows.open_facility(facility))

    def read_state(self) -> dict:
        f = self.flows
        kind, _ = f.action_kind()
        # 生产页未选配方时主按钮 OCR 可能为 unknown；此时页面仍是生产页，
        # 应按 idle 继续「选配方」，不能直接判 UNKNOWN 卡死（真实链路实测）。
        if kind == "unknown":
            try:
                if f.s.classify() == "production":
                    kind = "idle"
            except Exception:  # noqa: BLE001
                pass
        mapping = {"abort": "crafting", "claim": "claimable",
                   "replenish": "idle", "craft": "idle", "fixed": "idle",
                   "idle": "idle"}
        return {"state": mapping.get(kind, "unknown"), "kind": kind,
                "timer": f._read_timer()}

    def select_recipe(self, item: str) -> bool:
        return bool(self.flows.select_recipe(item))

    def prepare(self) -> dict:
        f = self.flows
        kind, _ = f.action_kind()
        return {"kind": kind, "timer": f._read_timer()}

    def submit_craft(self) -> Any:
        return self.flows.click_action(expect="craft")

    def verify_started(self, pre_timer: Any) -> str:
        f = self.flows
        started = bool(f._verify_started())
        post = f._read_timer()
        if started and pre_timer is not None and post is not None and abs(post - pre_timer) < 5:
            return "already"
        return "ok" if started else "failed"

    def claim(self) -> bool:
        return bool(self.flows.claim_from_production())

    def close(self) -> None:
        try:
            self.flows.esc()
        except Exception:  # noqa: BLE001
            pass


# --------------------------------------------------------------------- 部门兑换
class GameFlowsExchangeBackend:
    """兑换 backend：复用 ``GameFlows`` 的部门导航/卡片/价格原语。"""

    def __init__(self, flows: Any) -> None:
        self.flows = flows
        self._hit: Any = None

    def open_department(self, department: str) -> bool:
        return bool(self.flows.open_department(department))

    def find_item(self, name: str) -> dict:
        hit = self.flows.find_department_item(name)
        if hit is None:
            return {"found": False, "reason": "not_found"}
        self._hit = hit
        return {"found": True}

    def read_price(self) -> dict:
        f = self.flows
        if self._hit is None:
            return {"unit_price": None, "reason": "no_item"}
        fr = f.s._frame
        nx, ny = fr.ncenter(self._hit)
        f.s.click_norm(nx, ny, tag="dept_item")
        time.sleep(0.9)
        det = f.A.ANCHORS["department"]["rois"]["detail"]
        plines = f.s.read(force=True,
                          roi=(det[0], det[1], det[2] + 0.06, det[3] + 0.15),
                          scale=1.4)
        from ..ocr import parse_int
        price = None
        for ln in plines:
            v = parse_int(ln.text)
            if v and v > 100 and (price is None or v > price):
                price = v
        if price is None:
            return {"unit_price": None, "reason": "unreadable"}
        return {"unit_price": int(price)}

    def prepare_exchange(self) -> dict:
        f = self.flows
        got = False
        for word in ("兑换", "购买", "一键补齐"):
            if f.s.click_text(word, timeout=0.6):
                got = True
                break
        if not got:
            f.s.click_norm(*f.A.ANCHORS["department"]["points"]["buy_button"],
                           tag="dept_buy(anchor)")
        time.sleep(1.3)
        lines = f.s.read(force=True)
        if f.ocr.one(lines, "仓库") and f.ocr.one(lines, "不足"):
            return {"confirm_open": False, "reason": "warehouse_full"}
        return {"confirm_open": bool(f.ocr.one(lines, "数量") or f.ocr.one(lines, "确认"))}

    def cancel(self) -> None:
        try:
            self.flows.dismiss_any_popup()
        except Exception:  # noqa: BLE001
            pass

    def submit(self) -> None:
        f = self.flows
        if not f.s.click_text("确认", timeout=1.0):
            f.s.click_text("确定", timeout=1.0)

    def verify_received(self, item: str) -> str:
        wait = self.flows.s.wait_for("获得|兑换成功|购买成功", timeout=6.0)
        return "ok" if wait else "unknown"

    def close(self) -> None:
        try:
            self.flows.esc()
        except Exception:  # noqa: BLE001
            pass


# --------------------------------------------------------------------- 构造入口
def buy_service(flows: Any, ctx: ServiceContext) -> Any:
    return get_service("buy", ctx, GameFlowsBuyBackend(flows))


def sell_service(flow: Any, ctx: ServiceContext) -> Any:
    return get_service("sell", ctx, SellFlowBackend(flow))


def craft_service(flows: Any, ctx: ServiceContext) -> Any:
    return get_service("craft", ctx, GameFlowsCraftBackend(flows))


def exchange_service(flows: Any, ctx: ServiceContext) -> Any:
    return get_service("exchange", ctx, GameFlowsExchangeBackend(flows))


def services_for_flows(flows: Any, ctx: ServiceContext) -> dict[str, Any]:
    """同一份 GameFlows 上的 buy/craft/exchange 服务集合（sell 需 SellFlow）。"""
    return {
        "buy": get_service("buy", ctx, GameFlowsBuyBackend(flows)),
        "craft": get_service("craft", ctx, GameFlowsCraftBackend(flows)),
        "exchange": get_service("exchange", ctx, GameFlowsExchangeBackend(flows)),
    }
