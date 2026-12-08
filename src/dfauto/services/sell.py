"""交易行上架出售服务（L3，阶段 4）.

旧实现（并行存在、兼容保留）：
* ``sellflow.SellFlow.batch_sell`` / ``submit_listing``（批量表单路径，两个提交点都在
  ``LIST_BTN``）；
* ``flows.GameFlows.market_sell``（搜索物品→输入单价路径）；
* ``tools/sell_*.py``（扫描/研究/单件验证等工具，不是生产入口）。

本服务是唯一的生产出售编排：开表单 → 全选 → 压价 → 读回单价/到手价 →
价格闸门 → 提交闸门（dry-run 不点「上架」）→ 提交后验证。
"""

from __future__ import annotations

import time
from typing import Any

from .base import ServiceContext, ServiceResult, ServiceStatus, make_result, ms_since


class SellService:
    """交易行批量上架出售。"""

    business = "sell"
    action = "market_sell"

    def __init__(self, ctx: ServiceContext, backend: Any) -> None:
        self.ctx = ctx
        self.backend = backend

    # ------------------------------------------------------------------ 主流程
    def run(
        self,
        item: str = "",
        *,
        cell: dict | None = None,
        price_floor: int = 0,
        undercut: bool = True,
        confirm: bool = False,
    ) -> ServiceResult:
        start = time.monotonic()
        if not item and not cell:
            return self._fail("invalid_target", "必须给出物品名或网格坐标")
        steps: list[dict] = []
        if cell is None:
            cell = self._call("find_item", item)
            steps.append({"step": "find_item", "item": item, "result": _safe(cell)})
        if not cell:
            return self._fail("not_found", "出售网格中未找到该物品（空/已上架/模板缺失）",
                              steps=steps)
        if isinstance(cell, dict) and cell.get("reason") in (
                "template_missing", "uncalibrated", "roi_uncalibrated"):
            return make_result(self.business, self.action, ServiceStatus.UNKNOWN,
                               f"缺少模板/网格未校准，拒绝猜测定位: {cell.get('reason')}",
                               data={"steps": steps}, duration_ms=ms_since(start))
        if isinstance(cell, dict) and cell.get("reason") == "not_found":
            return self._fail("not_found", "出售网格中未找到该物品", steps=steps)

        # 1) 开表单 → 全选 → 压价 → 读字段（batch_probe 语义；全程不提交）
        probe = self._call("probe", cell, undercut=undercut)
        steps.append({"step": "probe", "result": _safe(probe)})
        if not isinstance(probe, dict):
            return make_result(self.business, self.action, ServiceStatus.UNKNOWN,
                               "表单探测失败，无法判断可售状态",
                               data={"steps": steps}, duration_ms=ms_since(start))
        if not probe.get("ok"):
            reason = str(probe.get("reason") or "form_not_open")
            self._close_form()
            if reason in ("template_missing", "uncalibrated", "roi_uncalibrated"):
                return make_result(self.business, self.action, ServiceStatus.UNKNOWN,
                                   f"探测返回未知/未校准: {reason}",
                                   data={"steps": steps}, duration_ms=ms_since(start))
            return self._fail(reason, "出售表单未打开（空格/不可售/已上架）", steps=steps)

        form = probe.get("form") or {}
        qty = form.get("qty")
        # legacy FormFields.to_dict 用 price_input/lowest_price 表示单价
        unit_price = (form.get("unit_price") or form.get("price_input")
                      or form.get("lowest_price"))
        expected_income = form.get("expected_income")
        net_per_unit = form.get("net_per_unit") or probe.get("net_per_unit")

        # 2) 统一成功判据（旧实现分散在 batch_sell/price_floor 里）
        if not form.get("selected_all", True):
            self._close_form()
            return self._fail("not_selected_all", f"出售数量未全选: {form.get('selected')}",
                              steps=steps, evidence={"form": form})
        if not isinstance(qty, int) or qty <= 0:
            self._close_form()
            return make_result(self.business, self.action, ServiceStatus.UNKNOWN,
                               f"出售数量不可读: {qty!r}", data={"steps": steps},
                               duration_ms=ms_since(start))
        if not isinstance(unit_price, int) or unit_price <= 0:
            self._close_form()
            return make_result(self.business, self.action, ServiceStatus.UNKNOWN,
                               f"回读单价不可读/非正数: {unit_price!r}",
                               data={"steps": steps}, duration_ms=ms_since(start))
        if price_floor and net_per_unit is not None and net_per_unit < price_floor:
            self._close_form()
            return self._blocked(
                f"到手单价 {net_per_unit:.1f} 低于策略下限 {price_floor}",
                steps=steps, data={"net_per_unit": net_per_unit, "form": form})

        payload = {"item": item or (cell or {}).get("name", ""), "qty": qty,
                   "unit_price": unit_price, "expected_income": expected_income,
                   "net_per_unit": net_per_unit}
        outcome, decision = self.ctx.gate.perform(
            self.business, self.action, payload,
            submit=lambda: self._call("submit", cell, unit_price, qty),
            verify=lambda: self._call("verify_listed", payload["item"], qty),
            confirm=confirm, cost=0,
        )
        submit_info = outcome.to_dict()
        steps.append({"step": "submit_gate", "decision": decision.status.value,
                      "submit": submit_info})
        assist = bool(getattr(self.ctx.gate, "assist", False))
        if not outcome.submitted and not assist:
            self._close_form()
            steps.append({"step": "close_form_cleanup"})
        elif assist:
            steps.append({"step": "assist_hold",
                          "note": "上架表单已填好，保留现场，等待人工点击上架"})
        if outcome.status is ServiceStatus.ASSIST:
            return make_result(self.business, self.action, ServiceStatus.ASSIST,
                               "assist：上架表单已填好并核对，等待人工点击「上架」",
                               data={"steps": steps, "form": form,
                                     "would_submit": payload, "assist": True},
                               evidence={"gate": submit_info},
                               submit=submit_info, duration_ms=ms_since(start))
        if outcome.status is ServiceStatus.DRY_RUN:
            return make_result(self.business, self.action, ServiceStatus.DRY_RUN,
                               outcome.reason,
                               data={"steps": steps, "form": form,
                                     "would_submit": payload},
                               evidence={"gate": submit_info},
                               submit=submit_info, duration_ms=ms_since(start))
        if outcome.status is ServiceStatus.OK:
            return make_result(self.business, self.action, ServiceStatus.OK,
                               "上架成功（提交后验证通过）",
                               data={"steps": steps, "form": form},
                               evidence={"gate": submit_info},
                               submit=submit_info, duration_ms=ms_since(start))
        return make_result(self.business, self.action, outcome.status, outcome.reason,
                           data={"steps": steps, "form": form},
                           evidence={"gate": submit_info}, submit=submit_info,
                           duration_ms=ms_since(start))

    # ------------------------------------------------------------------ 辅助
    def _call(self, method: str, *args: Any, **kwargs: Any) -> Any:
        return getattr(self.backend, method)(*args, **kwargs)

    def _close_form(self) -> None:
        try:
            self._call("close_form")
        except Exception:  # noqa: BLE001
            pass

    def _fail(self, reason: str, detail: str = "", *, steps: list | None = None,
              evidence: dict | None = None) -> ServiceResult:
        return make_result(self.business, self.action, ServiceStatus.FAILED,
                           f"{reason}: {detail}" if detail else reason,
                           data={"steps": steps or [], "reason": reason},
                           evidence=evidence or {})

    def _blocked(self, detail: str, *, steps: list | None = None,
                 data: dict | None = None) -> ServiceResult:
        return make_result(self.business, self.action, ServiceStatus.BLOCKED, detail,
                           data={"steps": steps or [], **(data or {})})


def _safe(value: Any) -> Any:
    if isinstance(value, (dict, list, str, int, float, bool)) or value is None:
        return value
    return repr(value)
