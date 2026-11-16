"""阶段 5A：ServiceAdapter（L5 -> L3 的唯一入口）。

约定：
* 只通过阶段 4 的 ``services.{buy,sell,craft,exchange}`` 的 ``run()`` 执行业务；
* 不直接 import/调用 Controller、GameSession、GameFlows、SellFlow、键鼠；
* 本模块是 supervisor 内**唯一**允许 import ``dfauto.services`` 的文件；
* 默认 dry_run=True；真实路径仅用于 5B 的离线 fake-backend 钩子测试，
  运行时 ``SupervisorRun`` 强制 dry_run=True，不允许真实提交。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .models import SupervisorScopeError, Task, TaskKind

__all__ = ["AdapterError", "AdapterOutcome", "ServiceAdapter", "SUPPORTED_KINDS"]

_SUPPORTED = {
    TaskKind.BUY: ("buy", "market_buy"),
    TaskKind.SELL: ("sell", "market_sell"),
    TaskKind.CRAFT: ("craft", "craft_start"),
    TaskKind.EXCHANGE: ("exchange", "department_exchange"),
}
SUPPORTED_KINDS = tuple(_SUPPORTED)


class AdapterError(RuntimeError):
    """适配器/服务调用错误（不含业务失败；业务失败以 AdapterOutcome 返回）。"""


@dataclass
class AdapterOutcome:
    """归一化后的服务结果（避免 executor 依赖 services 类型）。"""

    status: str                 # ok | dry_run | blocked | unknown | failed | unsupported
    reason: str = ""
    submitted: bool = False
    data: dict = field(default_factory=dict)
    raw: Any = None

    def to_dict(self) -> dict:
        return {"status": self.status, "reason": self.reason,
                "submitted": bool(self.submitted), "data": self.data}


class ServiceAdapter:
    """把 Task 映射到阶段 4 服务；backend 由调用者注入（生产/测试均不直接触游戏）。"""

    def __init__(
        self,
        backends: dict[str, Any],
        *,
        cfg: dict | None = None,
        safety: Any = None,
        dry_run: bool = True,
        business_allow: dict[str, bool] | None = None,
    ) -> None:
        if not backends:
            raise AdapterError("ServiceAdapter 需要至少一个 backend")
        self.backends = dict(backends)
        self.cfg = cfg or {}
        self.safety = safety
        self.dry_run = bool(dry_run)
        self.business_allow = dict(business_allow or {})

    # ------------------------------------------------------------------ 执行
    def run(self, task: Task, *, dry_run: bool | None = None,
            hooks: Any = None, confirm: bool = False) -> AdapterOutcome:
        if task.kind not in _SUPPORTED:
            return AdapterOutcome("unsupported",
                                  f"5A 不支持的任务类型: {task.kind.value}")
        business, action = _SUPPORTED[task.kind]
        backend = self.backends.get(business)
        if backend is None:
            raise AdapterError(f"缺少 {business} backend")
        effective_dry = self.dry_run if dry_run is None else bool(dry_run)
        # 延迟 import：保持 supervisor 其他模块不依赖 services
        from dfauto.services import ServiceContext, get_service  # noqa: PLC0415

        ctx = ServiceContext.build(
            self.cfg, safety=self.safety, dry_run=effective_dry,
            business_allow=self.business_allow,
            hooks=hooks if not effective_dry else None,
        )
        service = get_service(business, ctx, backend)
        kwargs = self._kwargs(task)
        try:
            if effective_dry:
                result = service.run(**kwargs, confirm=confirm)
            else:
                # 真实路径（5E 关闭）：Supervisor 自身是提交授权上下文，
                # 旧业务守卫识别后放行；真实权限仍由 allow_real/real_enabled 控制。
                from dfauto.submit_guard import supervisor_operation  # noqa: PLC0415
                with supervisor_operation(operation_id=f"task:{task.task_id}",
                                          business=business, action=action):
                    result = service.run(**kwargs, confirm=confirm)
        except Exception as exc:  # noqa: BLE001 - 统一转为适配器异常
            raise AdapterError(f"{business}.run 异常: {exc}") from exc
        submit = getattr(result, "submit", None) or {}
        return AdapterOutcome(
            status=getattr(result.status, "value", str(result.status)),
            reason=str(getattr(result, "reason", "")),
            submitted=bool(submit.get("submitted")),
            data=dict(getattr(result, "data", {}) or {}),
            raw=result,
        )

    # ------------------------------------------------------------------ 映射
    @staticmethod
    def _kwargs(task: Task) -> dict:
        p = task.payload or {}
        if task.kind is TaskKind.BUY:
            return {"name": str(p.get("name", "")),
                    "qty": int(p.get("qty", 1) or 1),
                    "max_unit_price": int(p.get("max_unit_price", 0) or 0),
                    "max_total": int(p.get("max_total", 0) or 0)}
        if task.kind is TaskKind.SELL:
            return {"item": str(p.get("name", "")),
                    "cell": p.get("cell"),
                    "price_floor": int(p.get("min_unit_price", 0) or 0),
                    "undercut": bool(p.get("undercut", True))}
        if task.kind is TaskKind.CRAFT:
            return {"facility": str(p.get("facility", "")),
                    "item": str(p.get("item", "")),
                    "allow_materials": bool(p.get("allow_materials", False))}
        if task.kind is TaskKind.EXCHANGE:
            return {"item": str(p.get("name", "")),
                    "department": str(p.get("department", "医疗部门")),
                    "qty": int(p.get("qty", 1) or 1),
                    "max_total": int(p.get("max_total", 0) or 0)}
        raise SupervisorScopeError(f"未支持的任务类型: {task.kind}")
