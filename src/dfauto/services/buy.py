"""交易行购买服务（L3，阶段 4）.

旧实现：``flows.GameFlows.market_buy``（全流程内联）、``tools/buy_coolant.py``。
本服务是**唯一**的购买编排/成功判据实现；底层读价、点「+」、弹窗识别由
注入的 backend（``services.compat.GameFlowsBackend`` 或测试 fake）完成。

dry-run 与实跑的差异只在最后「确认」提交一步：dry-run 打开确认弹窗、
核对总价后取消；实跑只由 ``SubmitGate`` 调用一次提交，并在提交后验证。
"""

from __future__ import annotations

import time
from typing import Any

from .base import ServiceContext, ServiceResult, ServiceStatus, make_result, ms_since


class BuyService:
    """交易行购买（材料/物品）。"""

    business = "buy"
    action = "market_buy"

    def __init__(self, ctx: ServiceContext, backend: Any) -> None:
        self.ctx = ctx
        self.backend = backend

    # ------------------------------------------------------------------ 主流程
    def run(
        self,
        name: str,
        qty: int = 1,
        *,
        max_unit_price: int = 0,
        max_total: int = 0,
        confirm: bool = False,
    ) -> ServiceResult:
        start = time.monotonic()
        if not name or not str(name).strip():
            return self._fail("invalid_item", "物品名为空")
        try:
            qty = int(qty)
        except (TypeError, ValueError):
            return self._fail("invalid_qty", f"数量非法: {qty!r}")
        if qty <= 0:
            return self._fail("invalid_qty", f"数量必须 > 0: {qty}")
        if max_unit_price < 0 or max_total < 0:
            return self._fail("invalid_limit", "价格上限不能为负")

        steps: list[dict] = []
        # 1) 定位物品：模板缺失/未校准必须显式 unknown，不能猜坐标
        found = self._call("find_item", name)
        steps.append({"step": "find_item", "name": name, "result": _safe(found)})
        if not found:
            return self._fail("not_found", "交易行未找到该物品", steps=steps,
                              evidence={"backend": "find_item"})
        reason = str(found.get("reason") or "") if isinstance(found, dict) else ""
        if reason in ("template_missing", "uncalibrated", "roi_uncalibrated"):
            return make_result(self.business, self.action, ServiceStatus.UNKNOWN,
                               f"缺少该物品模板/ROI 未校准，拒绝猜测定位: {reason}",
                               data={"steps": steps}, duration_ms=ms_since(start))
        if reason == "nav_fail":
            return self._fail("nav_fail", "无法进入交易行购买页", steps=steps)
        if isinstance(found, dict) and not found.get("found", True):
            return self._fail("not_found", f"交易行未找到该物品: {reason or 'unknown'}",
                              steps=steps)

        # 2) 读单价（只读，不做任何点击提交）
        quote = self._call("quote")
        steps.append({"step": "quote", "result": _safe(quote)})
        if not isinstance(quote, dict):
            return make_result(self.business, self.action, ServiceStatus.UNKNOWN,
                               "无法读取单价，拒绝继续", data={"steps": steps},
                               duration_ms=ms_since(start))
        unit_price = quote.get("unit_price")
        if quote.get("reason") in ("uncalibrated", "roi_uncalibrated", "template_missing"):
            return make_result(self.business, self.action, ServiceStatus.UNKNOWN,
                               f"价格区域未校准/无法识别: {quote['reason']}",
                               data={"steps": steps}, duration_ms=ms_since(start))
        if not isinstance(unit_price, int) or unit_price <= 0:
            return make_result(self.business, self.action, ServiceStatus.UNKNOWN,
                               f"单价不可读或非正数: {unit_price!r}",
                               data={"steps": steps}, duration_ms=ms_since(start))
        if max_unit_price and unit_price > max_unit_price:
            return self._blocked(f"单价 {unit_price} 超过上限 {max_unit_price}",
                                 steps=steps, data={"unit_price": unit_price})
        total = unit_price * qty
        if max_total and total > max_total:
            return self._blocked(f"总价 {total} 超过上限 {max_total}",
                                 steps=steps, data={"unit_price": unit_price, "total": total})

        # 3) 准备订单：点数量 + → 点「购买」→ 等确认弹窗（都不是提交）
        order = self._call("prepare_order", qty)
        steps.append({"step": "prepare_order", "qty": qty, "result": _safe(order)})
        if not isinstance(order, dict) or not order.get("dialog_open"):
            return self._fail("confirm_missing", "购买确认弹窗未出现（不重复点击）",
                              steps=steps)
        confirm_total = order.get("confirm_total")
        if confirm_total is None:
            self._cancel()
            return make_result(self.business, self.action, ServiceStatus.UNKNOWN,
                               "确认弹窗总价不可读，无法核对金额，已取消（不提交）",
                               data={"steps": steps, "would_submit": False},
                               duration_ms=ms_since(start))
        if int(confirm_total) != total:
            self._cancel()
            return self._fail(
                "total_mismatch",
                f"确认弹窗总价 {confirm_total} 与预期 {total} 不一致，已取消",
                steps=steps, evidence={"confirm_total": confirm_total, "expected": total})

        payload = {"item": name, "qty": qty, "unit_price": unit_price,
                   "total": total, "confirm_total": int(confirm_total)}
        outcome, decision = self.ctx.gate.perform(
            self.business, self.action, payload,
            submit=lambda: self._call("submit"),
            verify=lambda: self._call("verify_bought", name, qty),
            confirm=confirm, cost=total,
        )
        submit_info = outcome.to_dict()
        steps.append({"step": "submit_gate", "decision": decision.status.value,
                      "submit": submit_info})
        # 未真实提交时关闭弹窗（清理，不是业务步骤；dry-run 也不留下悬空弹窗）
        if not outcome.submitted:
            self._cancel()
            steps.append({"step": "cancel_cleanup"})
        if outcome.status is ServiceStatus.DRY_RUN:
            return make_result(self.business, self.action, ServiceStatus.DRY_RUN,
                               outcome.reason, data={"steps": steps,
                                                     "would_submit": payload,
                                                     "unit_price": unit_price,
                                                     "total": total},
                               evidence={"gate": submit_info},
                               submit=submit_info, duration_ms=ms_since(start))
        if outcome.status is ServiceStatus.OK:
            return make_result(self.business, self.action, ServiceStatus.OK,
                               "购买成功（提交后验证通过）",
                               data={"steps": steps, "unit_price": unit_price,
                                     "total": total},
                               evidence={"gate": submit_info},
                               submit=submit_info, duration_ms=ms_since(start))
        status = outcome.status
        return make_result(self.business, self.action, status, outcome.reason,
                           data={"steps": steps, "unit_price": unit_price, "total": total},
                           evidence={"gate": submit_info}, submit=submit_info,
                           duration_ms=ms_since(start))

    # ------------------------------------------------------------------ 辅助
    def _call(self, method: str, *args: Any) -> Any:
        return getattr(self.backend, method)(*args)

    def _cancel(self) -> None:
        try:
            self._call("cancel")
        except Exception:  # noqa: BLE001 - 清理失败不改变主结果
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
