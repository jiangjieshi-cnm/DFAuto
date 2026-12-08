"""设施制造/领取服务（L3，阶段 4）.

旧实现（兼容保留）：``flows.GameFlows.craft_one`` / ``claim_from_production``、
``automation.py`` 内的制造任务、``tools/craft_cycle.py``、``tools/craft_observe.py``。

本服务统一制造编排与成功判据：
进入设施 → 读设施状态 → （可领取时）领取 → 选配方 → 材料检查
→ 提交闸门（dry-run 不点「制造」）→ 提交后验证（按钮变「中止/收货」或倒计时变化）。
"""

from __future__ import annotations

import time
from typing import Any

from .base import ServiceContext, ServiceResult, ServiceStatus, make_result, ms_since


class CraftService:
    """设施制造（含领取）。"""

    business = "craft"
    action = "craft_start"

    def __init__(self, ctx: ServiceContext, backend: Any) -> None:
        self.ctx = ctx
        self.backend = backend

    # ------------------------------------------------------------------ 主流程
    def run(
        self,
        facility: str,
        item: str,
        *,
        confirm: bool = False,
        allow_materials: bool = False,
    ) -> ServiceResult:
        start = time.monotonic()
        if not facility or not item:
            return self._fail("invalid_params", "设施/物品不能为空")
        steps: list[dict] = []
        if not self._call("open_facility", facility):
            return self._fail("nav_fail", f"无法进入设施: {facility}", steps=steps)

        state = self._call("read_state")
        steps.append({"step": "read_state", "result": _safe(state)})
        if not isinstance(state, dict):
            return make_result(self.business, self.action, ServiceStatus.UNKNOWN,
                               "无法读取设施状态", data={"steps": steps},
                               duration_ms=ms_since(start))
        name = str(state.get("state") or "unknown")
        if name == "crafting":
            self._close()
            return self._blocked("设施正在制造中，跳过（不中止在制品）", steps=steps,
                                 data={"state": state})
        if name == "claimable":
            return self._claim(steps, state, start, confirm=confirm)
        if name == "unknown":
            self._close()
            return make_result(self.business, self.action, ServiceStatus.UNKNOWN,
                               "设施状态无法识别，拒绝猜测操作",
                               data={"steps": steps, "state": state},
                               duration_ms=ms_since(start))

        # 选配方（未解锁/等级不足：跳过而不是硬点）
        selected = self._call("select_recipe", item)
        steps.append({"step": "select_recipe", "item": item, "result": _safe(selected)})
        if not selected:
            self._close()
            return self._blocked(f"配方列表选不到 {item}（未解锁/等级不足/列表未找到）",
                                 steps=steps)

        prepared = self._call("prepare")
        steps.append({"step": "prepare", "result": _safe(prepared)})
        if not isinstance(prepared, dict):
            self._close()
            return make_result(self.business, self.action, ServiceStatus.UNKNOWN,
                               "无法读取制造页主按钮状态", data={"steps": steps},
                               duration_ms=ms_since(start))
        kind = str(prepared.get("kind") or "unknown")
        if kind == "claim":
            return self._claim(steps, prepared, start, confirm=confirm)
        if kind == "abort":
            self._close()
            return self._blocked("设施正在制造中，跳过", steps=steps)
        if kind == "replenish":
            self._close()
            if allow_materials:
                return make_result(
                    self.business, self.action, ServiceStatus.BLOCKED,
                    "材料不足且允许补齐：补齐属于 buy 服务职责，阶段 4 不在此自动购买",
                    data={"steps": steps}, duration_ms=ms_since(start))
            return self._blocked("材料不足（未开启自动补齐材料，需人工处理）", steps=steps)
        if kind not in ("craft", "fixed"):
            self._close()
            return make_result(self.business, self.action, ServiceStatus.UNKNOWN,
                               f"主按钮状态未知: {kind}", data={"steps": steps},
                               duration_ms=ms_since(start))

        pre_timer = prepared.get("timer")
        payload = {"facility": facility, "item": item, "button": kind,
                   "pre_timer": pre_timer}
        outcome, decision = self.ctx.gate.perform(
            self.business, self.action, payload,
            submit=lambda: self._call("submit_craft"),
            # item 一并传下去：提交后核验失败时 backend 要用「总览槽位在做这件东西」
            # 兜底复核（8h 长工时转场慢，生产页 OCR 会假失败）。
            verify=lambda: self._call("verify_started", pre_timer, item),
            confirm=confirm,
        )
        submit_info = outcome.to_dict()
        steps.append({"step": "submit_gate", "decision": decision.status.value,
                      "submit": submit_info})
        if not outcome.submitted and not bool(getattr(self.ctx.gate, "assist", False)):
            self._close()
            steps.append({"step": "close_cleanup"})
        elif bool(getattr(self.ctx.gate, "assist", False)):
            steps.append({"step": "assist_hold",
                          "note": "配方已选好，设施页保留，等待人工点击制造"})
        return self._assemble(outcome, decision, steps, start,
                              extra={"facility": facility, "item": item})

    # ------------------------------------------------------------------ 领取子流程
    def _claim(self, steps: list[dict], state: dict, start: float, *,
               confirm: bool) -> ServiceResult:
        self.ctx.log(f"设施状态可领取: {state.get('state')}")
        holder: dict = {}
        outcome, decision = self.ctx.gate.perform(
            self.business, "craft_claim", {"facility": state.get("facility", "")},
            submit=lambda: holder.setdefault("ok", self._call("claim")),
            verify=lambda: "ok" if holder.get("ok") else "unknown",
            confirm=confirm,
        )
        submit_info = outcome.to_dict()
        steps.append({"step": "claim_gate", "decision": decision.status.value,
                      "submit": submit_info})
        if not outcome.submitted and not bool(getattr(self.ctx.gate, "assist", False)):
            self._close()
        status = outcome.status
        if status is ServiceStatus.DRY_RUN:
            return make_result(self.business, "craft_claim", ServiceStatus.DRY_RUN,
                               "dry_run：已到领取提交点，未点击领取",
                               data={"steps": steps, "would_submit": True},
                               evidence={"gate": submit_info}, submit=submit_info,
                               duration_ms=ms_since(start))
        if status is ServiceStatus.ASSIST:
            return make_result(self.business, "craft_claim", ServiceStatus.ASSIST,
                               "assist：已到领取提交点，设施页保留，等待人工点击收货",
                               data={"steps": steps, "would_submit": True,
                                     "assist": True},
                               evidence={"gate": submit_info}, submit=submit_info,
                               duration_ms=ms_since(start))
        return self._assemble(outcome, decision, steps, start,
                              action="craft_claim",
                              extra={"facility": state.get("facility", "")})

    # ------------------------------------------------------------------ 辅助
    def _assemble(self, outcome: Any, decision: Any, steps: list[dict],
                  start: float, *, action: str | None = None,
                  extra: dict | None = None) -> ServiceResult:
        submit_info = outcome.to_dict()
        action = action or self.action
        data = {"steps": steps, **(extra or {})}
        if outcome.status is ServiceStatus.DRY_RUN:
            return make_result(self.business, action, ServiceStatus.DRY_RUN,
                               outcome.reason, data=data,
                               evidence={"gate": submit_info},
                               submit=submit_info, duration_ms=ms_since(start))
        if outcome.status is ServiceStatus.ASSIST:
            return make_result(self.business, action, ServiceStatus.ASSIST,
                               outcome.reason, data={**data, "assist": True},
                               evidence={"gate": submit_info},
                               submit=submit_info, duration_ms=ms_since(start))
        if outcome.status is ServiceStatus.OK:
            return make_result(self.business, action, ServiceStatus.OK,
                               "操作成功（提交后验证通过）", data=data,
                               evidence={"gate": submit_info},
                               submit=submit_info, duration_ms=ms_since(start))
        return make_result(self.business, action, outcome.status, outcome.reason,
                           data=data, evidence={"gate": submit_info},
                           submit=submit_info, duration_ms=ms_since(start))

    def _call(self, method: str, *args: Any, **kwargs: Any) -> Any:
        return getattr(self.backend, method)(*args, **kwargs)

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
