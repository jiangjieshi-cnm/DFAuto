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
        barter: bool | None = None,
    ) -> ServiceResult:
        """部门兑换。

        ``barter``（以物换物）判据模式：None=按 backend 能力自动判定
        （提供 ``read_action`` 就开启）。该模式下**不看币价**——以物换物的详情
        本来就没有哈夫币单价——改用游戏自己算好的按钮文字：

        * 「兑换」= 仓库材料够 → 达成兑换条件，继续；
        * 「一键补齐」= 材料不足 → **BLOCKED，绝不点击**（点了游戏会自动从交易行
          买料补齐，绕过我们配置的材料价格上限）；
        * 读不到按钮 → UNKNOWN，拒绝猜测。

        提交后的完成判据同样用按钮：兑换消耗材料后按钮由「兑换」翻成「一键补齐」
        即为成功证据；与成功弹窗取「或」，避免材料仍够时按钮不翻转造成假失败。
        传 ``False`` 可强制回到旧的币价判据（兼容旧 backend / 离线测试）。
        """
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

        # barter 模式：backend 能读按钮就自动开启（以物换物没有币价）。
        if barter is None:
            barter = callable(getattr(self.backend, "read_action", None))
        action_before: str | None = None  # 提交前的按钮文字（exchange / one_click_fill）

        if barter:
            # ---- 以物换物：按钮文字就是达成条件 ----
            # focus=True：barter 跳过了 read_price，需先点开物品详情才能读到按钮。
            state = self._call("read_action", True)
            steps.append({"step": "read_action", "result": _safe(state)})
            if not isinstance(state, dict) or not state.get("action"):
                self._close()
                return make_result(
                    self.business, self.action, ServiceStatus.UNKNOWN,
                    f"兑换按钮状态不可读，拒绝猜测: {_safe(state)}",
                    data={"steps": steps}, duration_ms=ms_since(start))
            before = str(state["action"])
            label = str(state.get("label") or "")
            if before == "one_click_fill":
                # 材料不足：绝不能点「一键补齐」——游戏会自动买料，绕过价格上限。
                self._close()
                return self._blocked(
                    f"材料不足（按钮显示「{label or '一键补齐'}」），暂缓兑换；"
                    "不点一键补齐，避免游戏自动买料绕过材料价格上限",
                    steps=steps, data={"action": before, "button": _safe(state)})
            if before != "exchange":
                self._close()
                return make_result(
                    self.business, self.action, ServiceStatus.UNKNOWN,
                    f"兑换按钮状态未知: {before}",
                    data={"steps": steps}, duration_ms=ms_since(start))
            action_before = before
            unit_price = 0   # 以物换物无币价；不作为金额闸门依据
            total = 0
        else:
            # ---- 旧路径：币价判据（兼容无 read_action 的 backend / 离线测试）----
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
        if (not barter and confirm_total is not None
                and int(confirm_total) != total):
            self._cancel()
            return self._fail(
                "total_mismatch",
                f"确认弹窗金额 {confirm_total} 与预期 {total} 不一致，已取消",
                steps=steps)

        payload = {"item": item, "department": department, "qty": qty,
                   "unit_price": unit_price, "total": total}
        if barter:
            payload["barter"] = True
            payload["action_before"] = action_before
        verify = (lambda: self._verify_barter(item, action_before)
                  ) if barter else (lambda: self._call("verify_received", item))
        outcome, decision = self.ctx.gate.perform(
            self.business, self.action, payload,
            submit=lambda: self._call("submit"),
            verify=verify,
            confirm=confirm, cost=total,
        )
        submit_info = outcome.to_dict()
        steps.append({"step": "submit_gate", "decision": decision.status.value,
                      "submit": submit_info})
        assist = bool(getattr(self.ctx.gate, "assist", False))
        if not outcome.submitted and not assist:
            self._cancel()
            steps.append({"step": "cancel_cleanup"})
        elif assist:
            steps.append({"step": "assist_hold",
                          "note": "兑换确认弹窗已保留，等待人工点击确认"})
        data = {"steps": steps, "unit_price": unit_price, "total": total}
        if barter:
            data["barter"] = True
            data["action_before"] = action_before
            # 提交后只读当前屏幕（focus=False），避免弹窗还开着时乱点误触
            after = self._call("read_action", False)
            steps.append({"step": "read_action_after", "result": _safe(after)})
            data["action_after"] = _safe(after)
        if outcome.status is ServiceStatus.ASSIST:
            return make_result(self.business, self.action, ServiceStatus.ASSIST,
                               "assist：兑换确认弹窗已打开并核对金额，等待人工点击确认",
                               data={**data, "would_submit": payload,
                                     "assist": True},
                               evidence={"gate": submit_info}, submit=submit_info,
                               duration_ms=ms_since(start))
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

    def _verify_barter(self, item: str, before: str | None) -> str:
        """以物换物的完成判据：成功弹窗 或 按钮由「兑换」翻成「一键补齐」。

        兑换消耗材料后，若仓库材料掉到不足，详情按钮会从「兑换」变成「一键补齐」，
        这是游戏给出的、无需读币价的完成证据。取「或」是必要的：材料仍够多组时
        按钮不会翻转，此时仍以成功弹窗为准，避免把成功误判为失败。
        """
        # 先按原有弹窗判据（等待成功/获得提示）
        try:
            got = str(self._call("verify_received", item) or "").strip().lower()
        except Exception:  # noqa: BLE001 - 验证异常按未知处理，不猜测
            got = "unknown"
        if got == "ok":
            return "ok"
        # 弹窗没抓到 → 用按钮翻转复核
        if callable(getattr(self.backend, "read_action", None)):
            try:
                state = self._call("read_action", False)  # 复核只读，不点开详情
            except Exception:  # noqa: BLE001
                state = None
            if isinstance(state, dict):
                after = str(state.get("action") or "")
                if before == "exchange" and after == "one_click_fill":
                    return "ok"
        return got if got in ("failed", "already", "unknown", "") else "unknown"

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
