"""L3 业务服务层公共设施：统一结果、上下文、提交闸门（阶段 4）.

设计要点（见 docs/decisions/ADR-0012-services-submit-gate.md）：

* ``ServiceResult`` 统一 5 种状态：``ok`` / ``dry_run`` / ``blocked`` /
  ``unknown`` / ``failed``，替代旧实现里各自不同的返回值字符串；
* 业务服务只负责编排与成功判据，底层 IO / OCR / 点击由 legacy driver
  （``flows`` / ``sellflow``）或测试用 fake backend 提供；
* **所有提交动作必须经过** :meth:`SubmitGate.perform`：
  提交前检查（Safety 停止态 / dry-run / 授权开关 / 显式 confirm / 金额上限）
  → 隔离执行（只调用一次，异常不重试）→ 提交后验证 → 结果映射；
* dry-run 与实跑共用同一段编排，差异只在闸门是否真正调用提交函数；
* 未知/未校准能力显式返回 ``blocked`` / ``unknown``，绝不猜测执行。
"""

from __future__ import annotations

import time
import traceback
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable


class ServiceStatus(str, Enum):
    """业务结果状态。"""

    OK = "ok"
    DRY_RUN = "dry_run"
    # ASSIST：完整流程执行到提交点，但**不提交**、也不清理现场，留给人工点最后一下。
    ASSIST = "assist"
    BLOCKED = "blocked"
    UNKNOWN = "unknown"
    FAILED = "failed"


# ASSIST 不算成功：没有提交、没有结果，只是“停在提交点”。
_SUCCESS = (ServiceStatus.OK, ServiceStatus.DRY_RUN)


@dataclass(frozen=True)
class ServiceResult:
    """一次业务动作的统一结果。"""

    business: str
    action: str
    status: ServiceStatus
    reason: str = ""
    data: dict = field(default_factory=dict)
    evidence: dict = field(default_factory=dict)
    submit: dict | None = None
    duration_ms: int = 0

    @property
    def ok(self) -> bool:
        return self.status in _SUCCESS

    @property
    def submitted(self) -> bool:
        return bool((self.submit or {}).get("submitted"))

    def to_dict(self) -> dict:
        return {
            "business": self.business,
            "action": self.action,
            "status": self.status.value,
            "ok": self.ok,
            "reason": self.reason,
            "data": self.data,
            "evidence": self.evidence,
            "submit": self.submit,
            "duration_ms": self.duration_ms,
        }

    def __str__(self) -> str:  # 便于日志/测试失败信息
        return f"<{self.business}.{self.action} {self.status.value} {self.reason}>"


@dataclass(frozen=True)
class SubmitDecision:
    """闸门对某次提交的裁决（尚未执行）。"""

    allowed: bool
    status: ServiceStatus
    reason: str
    real: bool
    payload: dict = field(default_factory=dict)

    @property
    def dry_run(self) -> bool:
        return self.status is ServiceStatus.DRY_RUN

    @property
    def assist(self) -> bool:
        return self.status is ServiceStatus.ASSIST


@dataclass(frozen=True)
class SubmitOutcome:
    """闸门执行后的结果。"""

    status: ServiceStatus
    submitted: bool
    reason: str = ""
    verify: str = "not_run"
    attempts: int = 1
    data: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "status": self.status.value,
            "submitted": self.submitted,
            "reason": self.reason,
            "verify": self.verify,
            "attempts": self.attempts,
            "data": self.data,
        }


class SubmitGate:
    """统一提交闸门：dry-run / 授权 / 金额 / Safety / 提交隔离 / 提交后验证。"""

    _ALLOW_KEYS = {
        "buy": "allow_market_buy",
        "sell": "allow_market_sell",
        "exchange": "allow_department_exchange",
        # 制造此前没有授权键，导致无论配置如何都恒为 False（永远无法授权）。
        "craft": "allow_craft",
    }

    def __init__(
        self,
        cfg: dict | None = None,
        *,
        safety: Any = None,
        dry_run: bool | None = None,
        business_allow: dict[str, bool] | None = None,
        hooks: Any = None,
        assist: bool = False,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.cfg = cfg or {}
        self.safety = safety
        self._dry_run = True if dry_run is None else bool(dry_run)
        # ASSIST 只在 dry-run 下有意义：停在提交点不提交、不做清理，由人工点确认。
        # 它**不会**让闸门走真实提交分支，因此不改变 5E 的安全不变量。
        self._assist = bool(assist)
        # 显式覆盖（测试/受限场景），优先于 config
        self.business_allow = dict(business_allow or {})
        # 阶段 5B：可选提交钩子（默认 None = 阶段 4 行为不变；由 L5 注入检查点记录）
        self.hooks = hooks
        self.clock = clock
        self.events: list[dict] = []

    # ------------------------------------------------------------- 基础属性
    @property
    def dry_run(self) -> bool:
        return self._dry_run

    def set_dry_run(self, value: bool) -> None:
        self._dry_run = bool(value)

    @property
    def assist(self) -> bool:
        """是否处于「半自动」：仍干跑，但保留现场等人工提交。"""
        return bool(self._assist and self._dry_run)

    def set_assist(self, value: bool) -> None:
        self._assist = bool(value)

    def allow_flag(self, business: str) -> bool:
        if business in self.business_allow:
            return bool(self.business_allow[business])
        key = self._ALLOW_KEYS.get(business)
        if not key:
            # 未登记授权键的业务：默认不授权，必须由调用方显式 business_allow 打开。
            return False
        return bool((self.cfg.get("safety") or {}).get(key, False))

    # ------------------------------------------------------------- 检查
    def check(
        self,
        business: str,
        action: str,
        payload: dict | None = None,
        *,
        confirm: bool = False,
        blocked_reason: str = "",
        unknown_reason: str = "",
        cost: int = 0,
    ) -> SubmitDecision:
        """提交前检查。返回裁决，不产生任何副作用。"""
        payload = dict(payload or {})
        self.events.append({"phase": "check", "business": business,
                            "action": action, "cost": cost, "dry_run": self._dry_run})
        if blocked_reason:
            return SubmitDecision(False, ServiceStatus.BLOCKED, blocked_reason, False, payload)
        if unknown_reason:
            return SubmitDecision(False, ServiceStatus.UNKNOWN, unknown_reason, False, payload)

        # Safety 停止态在 dry-run 下也阻断（避免在急停后继续操作）
        if self.safety is not None:
            try:
                self.safety.raise_if_stopped()
            except Exception as exc:  # SafetyError 或兼容异常
                return SubmitDecision(False, ServiceStatus.BLOCKED,
                                      f"安全阀已停止: {exc}", False, payload)

        if self._dry_run:
            if self._assist:
                return SubmitDecision(
                    True, ServiceStatus.ASSIST,
                    "assist：流程已到提交点，程序不提交、保留现场等待人工确认",
                    False, payload)
            return SubmitDecision(True, ServiceStatus.DRY_RUN,
                                  "dry_run=true：执行完整业务编排，提交动作被闸门拦截",
                                  False, payload)

        if not confirm:
            return SubmitDecision(False, ServiceStatus.BLOCKED,
                                  "真实提交必须显式 confirm=True", False, payload)
        if not self.allow_flag(business):
            key = self._ALLOW_KEYS.get(business)
            hint = f"safety.{key}=false" if key else "未显式授权"
            return SubmitDecision(False, ServiceStatus.BLOCKED,
                                  f"{business} 真实提交未授权（{hint}）", False, payload)
        if cost and self.safety is not None:
            try:
                self.safety.check_spend(int(cost), label=f"{business}.{action}")
            except Exception as exc:
                return SubmitDecision(False, ServiceStatus.BLOCKED,
                                      f"Safety 金额检查未通过: {exc}", False, payload)
        return SubmitDecision(True, ServiceStatus.OK, "允许真实提交", True, payload)

    # ------------------------------------------------------------- 执行
    def perform(
        self,
        business: str,
        action: str,
        payload: dict | None = None,
        *,
        submit: Callable[[], Any],
        verify: Callable[[], str],
        confirm: bool = False,
        cost: int = 0,
        blocked_reason: str = "",
        unknown_reason: str = "",
    ) -> tuple[SubmitOutcome, SubmitDecision]:
        """按裁决执行提交。dry-run/阻断时不调用 ``submit``；真实路径只调用一次。"""
        decision = self.check(
            business, action, payload, confirm=confirm,
            blocked_reason=blocked_reason, unknown_reason=unknown_reason, cost=cost,
        )
        if decision.status in (ServiceStatus.DRY_RUN, ServiceStatus.ASSIST):
            reason = (decision.reason if decision.status is ServiceStatus.ASSIST
                      else "dry_run：完整流程已执行，提交动作被拦截（未点击提交）")
            return SubmitOutcome(
                decision.status, False, reason,
                verify="not_run", data={"would_submit": decision.payload},
            ), decision
        if not decision.allowed:
            return SubmitOutcome(decision.status, False, decision.reason,
                                 verify="not_run", data={"would_submit": decision.payload}), decision

        # ---- 以下为真实提交路径：隔离、单次、异常不重试 ----
        # 阶段 5B：提交前钩子（持久化 INTENT/SUBMITTING）；失败则禁止提交。
        if self.hooks is not None:
            try:
                self.hooks.before_submit(business=business, action=action,
                                         payload=decision.payload, cost=cost)
            except Exception as exc:  # noqa: BLE001 - 钩子失败必须阻止提交
                return SubmitOutcome(
                    ServiceStatus.BLOCKED, False,
                    f"提交前检查点失败（未提交）: {exc}",
                    verify="not_run", attempts=0,
                    data={"hook_error": repr(exc)},
                ), decision
        try:
            submit()
        except Exception as exc:  # noqa: BLE001 - 提交异常必须显式上报
            if self.hooks is not None:
                try:
                    self.hooks.after_submit(business=business, action=action,
                                            submit_returned=False, error=repr(exc))
                except Exception:  # noqa: BLE001 - 记录失败不改变"结果不确定"
                    pass
            return SubmitOutcome(
                ServiceStatus.UNKNOWN, True,
                f"提交动作抛出异常，结果不确定（按规则不自动重试）: {exc}",
                verify="not_run",
                data={"error": repr(exc), "traceback": traceback.format_exc(limit=3)},
            ), decision
        if self.hooks is not None:
            try:
                self.hooks.after_submit(business=business, action=action,
                                        submit_returned=True, error="")
            except Exception as exc:  # noqa: BLE001 - 提交已发生但记录失败 → 不确定
                return SubmitOutcome(
                    ServiceStatus.UNKNOWN, True,
                    f"提交已发生但检查点记录失败，结果按 UNKNOWN 处理: {exc}",
                    verify="not_run", data={"hook_error": repr(exc)},
                ), decision

        try:
            verify_text = verify()
        except Exception as exc:  # noqa: BLE001 - 验证失败也不能重试提交
            verify_text = f"error:{exc}"
        text = str(verify_text or "").strip().lower()
        outcome: SubmitOutcome | None = None
        if text == "ok":
            outcome = SubmitOutcome(ServiceStatus.OK, True, "提交成功且验证通过",
                                    verify="ok")
        elif text in ("unknown", "unverified", "not_supported", ""):
            outcome = SubmitOutcome(
                ServiceStatus.UNKNOWN, True,
                "已提交，但当前无法验证结果（不猜测、不重试）",
                verify=text or "unknown",
            )
        elif text in ("failed", "already"):
            # already = 提交后复核发现设施本就在运行/目标状态未按预期改变
            outcome = SubmitOutcome(ServiceStatus.FAILED, True,
                                    "提交后验证失败", verify=text)
        else:
            outcome = SubmitOutcome(ServiceStatus.UNKNOWN, True,
                                    f"提交后验证返回未知结果: {verify_text}",
                                    verify=str(verify_text))
        if outcome.status is ServiceStatus.OK and self.safety is not None:
            try:
                self.safety.note_action(label=f"{business}.{action}")
                if cost:
                    self.safety.note_spend(int(cost), label=f"{business}.{action}")
            except Exception:  # noqa: BLE001 - 记账失败不影响已提交事实
                pass
        if self.hooks is not None:
            try:
                self.hooks.after_verify(business=business, action=action,
                                        status=outcome.status.value,
                                        verify=outcome.verify,
                                        reason=outcome.reason)
            except Exception as exc:  # noqa: BLE001 - 提交后记录失败 → 结果按未知
                return SubmitOutcome(
                    ServiceStatus.UNKNOWN, outcome.submitted,
                    f"提交后检查点记录失败，结果按 UNKNOWN 处理: {exc}",
                    verify=outcome.verify, data={"hook_error": repr(exc)},
                ), decision
        return outcome, decision


@dataclass
class ServiceContext:
    """服务运行时上下文：配置、闸门、dry-run 开关、日志。"""

    cfg: dict = field(default_factory=dict)
    gate: SubmitGate | None = None
    dry_run: bool = True
    perception: Any = None
    logger: Callable[[str, str], None] | None = None

    def __post_init__(self) -> None:
        if self.gate is None:
            self.gate = SubmitGate(self.cfg, dry_run=self.dry_run)
        self.dry_run = self.gate.dry_run

    @classmethod
    def build(
        cls,
        cfg: dict | None = None,
        *,
        safety: Any = None,
        dry_run: bool | None = None,
        perception: Any = None,
        business_allow: dict[str, bool] | None = None,
        hooks: Any = None,
        assist: bool = False,
        logger: Callable[[str, str], None] | None = None,
    ) -> "ServiceContext":
        cfg = cfg or {}
        gate = SubmitGate(cfg, safety=safety, dry_run=dry_run,
                          business_allow=business_allow, hooks=hooks,
                          assist=assist)
        return cls(cfg=cfg, gate=gate, dry_run=gate.dry_run,
                   perception=perception, logger=logger)

    def log(self, msg: str, level: str = "info") -> None:
        if self.logger is not None:
            self.logger(msg, level)


def ms_since(start: float, clock: Callable[[], float] = time.monotonic) -> int:
    return int((clock() - start) * 1000)


def make_result(
    business: str,
    action: str,
    status: ServiceStatus,
    reason: str = "",
    *,
    data: dict | None = None,
    evidence: dict | None = None,
    submit: dict | None = None,
    duration_ms: int = 0,
) -> ServiceResult:
    return ServiceResult(business=business, action=action, status=status,
                         reason=reason, data=dict(data or {}),
                         evidence=dict(evidence or {}), submit=submit,
                         duration_ms=duration_ms)
