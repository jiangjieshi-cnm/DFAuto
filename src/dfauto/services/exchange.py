"""部门（军需处）兑换/购买服务（L3，阶段 4）.

旧实现（兼容保留）：``flows.GameFlows.buy_department_item``（兑换/购买混在一个方法里，
提交点是 ``click_text("确认")`` 与 ``buy_button`` 锚点兜底）、``automation.py`` 的部门任务。

本服务统一：进入部门 → 找物品 → 读价 → 预算检查 → 打开兑换确认 → 提交闸门
（dry-run 不点确认）→ 提交后验证（获得/兑换成功弹窗）。

注意：``safety.allow_department_exchange`` 在 config 中不存在，因此真实提交默认
**BLOCKED**（未授权能力）；dry-run 不受影响。这是刻意的显式失败策略。
"""

from __future__ import annotations

import time
from typing import Any

from .base import ServiceContext, ServiceResult, ServiceStatus, make_result, ms_since


class ExchangeService:
    """部门兑换/购买。"""

    business = "exchange"
    action = "department_exchange"

    def __init__(self, ctx: ServiceContext, backend: Any) -> None:
        self.ctx = ctx
        self.backend = backend

    def run(
        self,
        item: str,
        department: str = "医疗部门",
        qty: int = 1,
        *,
        max_total: int = 0,
        confirm: bool = False,
    ) -> ServiceResult:
        start = time.monotonic()
        if not item or not department:
            return self._fail("invalid_params", "物品/部门不能为空")
        try:
            qty = int(qty)
        except (TypeError, ValueError):
            return self._fail("invalid_qty", f"数量非法: {qty!r}")
        if qty <= 0:
            return self._fail("invalid_qty", f"数量必须 > 0: {qty}")
        steps: list[dict] = []
        if not self._call("open_department", department):
            return self._fail("nav_fail", f"无法进入部门: {department}", steps=steps)

        hit = self._call("find_item", item)
        steps.append({"step": "find_item", "item": item, "result": _safe(hit)})
        if not hit:
            return self._fail("not_found", f"部门商店未找到 {item}", steps=steps)
        reason = str(hit.get("reason") or "") if isinstance(hit, dict) else ""
        if reason in ("template_missing", "uncalibrated", "roi_uncalibrated"):
            self._close()
            return make_result(self.business, self.action, ServiceStatus.UNKNOWN,
                               f"物品/详情区域未校准，拒绝猜测定位: {reason}",
                               data={"steps": steps}, duration_ms=ms_since(start))
        if isinstance(hit, dict) and not hit.get("found", True):
            self._close()
            return self._fail("not_found", f"部门商店未找到 {item}: {reason or 'unknown'}",
                              steps=steps)

        price = self._call("read_price")
        steps.append({"step": "read_price", "result": _safe(price)})
        if not isinstance(price, dict):
            self._close()
            return make_result(self.business, self.action, ServiceStatus.UNKNOWN,
                               "部门商品价格不可读", data={"steps": steps},
                               duration_ms=ms_since(start))
        if str(price.get("reason") or "") in ("uncalibrated", "roi_uncalibrated"):
            self._close()
            return make_result(self.business, self.action, ServiceStatus.UNKNOWN,
                               f"价格区域未校准: {price['reason']}",
                               data={"steps": steps}, duration_ms=ms_since(start))
        unit_price = price.get("unit_price")
        if not isinstance(unit_price, int) or unit_price <= 0:
            self._close()
            return make_result(self.business, self.action, ServiceStatus.UNKNOWN,
                               f"价格不可读/非正数: {unit_price!r}",
                               data={"steps": steps}, duration_ms=ms_since(start))
        total = unit_price * qty
        if max_total and total > max_total:
            self._close()
            return self._blocked(f"总价 {total} 超过预算 {max_total}",
                                 steps=steps, data={"unit_price": unit_price,
                                                    "total": total})

        prepared = self._call("prepare_exchange")
        steps.append({"step": "prepare_exchange", "result": _safe(prepared)})
        if not isinstance(prepared, dict) or not prepared.get("confirm_open"):
            self._close()
            return self._fail("confirm_missing", "兑换确认弹窗未出现（不重复点击）",
                              steps=steps)
        confirm_total = prepared.get("cost")
        if confirm_total is not None and int(confirm_total) != total:
            self._cancel()
            return self._fail(
                "total_mismatch",
                f"确认弹窗金额 {confirm_total} 与预期 {total} 不一致，已取消",
                steps=steps)

        payload = {"item": item, "department": department, "qty": qty,
                   "unit_price": unit_price, "total": total}
        outcome, decision = self.ctx.gate.perform(
            self.business, self.action, payload,
            submit=lambda: self._call("submit"),
            verify=lambda: self._call("verify_received", item),
            confirm=confirm, cost=total,
        )
        submit_info = outcome.to_dict()
        steps.append({"step": "submit_gate", "decision": decision.status.value,
                      "submit": submit_info})
        if not outcome.submitted:
            self._cancel()
            steps.append({"step": "cancel_cleanup"})
        data = {"steps": steps, "unit_price": unit_price, "total": total}
        if outcome.status is ServiceStatus.DRY_RUN:
            return make_result(self.business, self.action, ServiceStatus.DRY_RUN,
                               outcome.reason,
                               data={**data, "would_submit": payload},
                               evidence={"gate": submit_info}, submit=submit_info,
                               duration_ms=ms_since(start))
        if outcome.status is ServiceStatus.OK:
            return make_result(self.business, self.action, ServiceStatus.OK,
                               "兑换成功（提交后验证通过）", data=data,
                               evidence={"gate": submit_info}, submit=submit_info,
                               duration_ms=ms_since(start))
        return make_result(self.business, self.action, outcome.status, outcome.reason,
                           data=data, evidence={"gate": submit_info},
                           submit=submit_info, duration_ms=ms_since(start))

    # ------------------------------------------------------------------ 辅助
    def _call(self, method: str, *args: Any, **kwargs: Any) -> Any:
        return getattr(self.backend, method)(*args, **kwargs)

    def _cancel(self) -> None:
        try:
            self._call("cancel")
        except Exception:  # noqa: BLE001
            pass

    def _close(self) -> None:
        try:
            self._call("close")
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
