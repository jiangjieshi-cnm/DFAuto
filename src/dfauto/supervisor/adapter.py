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

#: 设施别名归一（配置/任务里写中文或英文 key 都认）
_FAC_ALIAS = {
    "技术中心": "tech", "技术": "tech", "tech": "tech",
    "工作台": "workbench", "workbench": "workbench",
    "制药台": "pharmacy", "pharmacy": "pharmacy",
    "防具台": "armory", "装甲台": "armory", "armory": "armory",
}


def _norm_fac(value: Any) -> str:
    s = str(value or "").strip()
    return _FAC_ALIAS.get(s.lower(), _FAC_ALIAS.get(s, s.lower()))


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
        assist: bool = False,
        enable_exchange: bool = False,
    ) -> None:
        if not backends:
            raise AdapterError("ServiceAdapter 需要至少一个 backend")
        self.backends = dict(backends)
        self.cfg = cfg or {}
        self.safety = safety
        self.dry_run = bool(dry_run)
        self.business_allow = dict(business_allow or {})
        # ASSIST 仅在 dry_run 下生效：服务执行完整编排到提交点，但不提交、不清理现场。
        self.assist = bool(assist)
        # 兑换（以物换物）没有币价可核对，服务层现有金额闸门无法套用；
        # 默认关闭，计划里的兑换项会以 blocked 快速跳过，不占键鼠、不计失败。
        self.enable_exchange = bool(enable_exchange)
        # 停用设施（planner.disabled_facilities）：适配器层再兜一道，
        # 防止旧计划/外部注入的任务把技术中心重新带进队列。
        raw_disabled = ((self.cfg.get("planner") or {}).get("disabled_facilities") or [])
        self.disabled_facilities = {_norm_fac(x) for x in raw_disabled if str(x).strip()}

    # ------------------------------------------------------------------ 执行
    def run(self, task: Task, *, dry_run: bool | None = None,
            hooks: Any = None, confirm: bool = False) -> AdapterOutcome:
        if task.kind not in _SUPPORTED:
            return AdapterOutcome("unsupported",
                                  f"5A 不支持的任务类型: {task.kind.value}")
        if task.kind is TaskKind.CRAFT:
            fac = _norm_fac((task.payload or {}).get("facility"))
            if fac and fac in self.disabled_facilities:
                return AdapterOutcome(
                    "blocked", f"设施已停用（{fac}）：不排产、不点键鼠，任务跳过")
            # 开工窗口（每日窗口）：窗口判定由自定义决策层算好放进 payload。
            # custom_craft.respect_windows=advise（默认，只记录）/ enforce（真延后）。
            # 旧 planner 链路不用这个键，仍由 automation.respect_daily_windows 管。
            cmode = str((self.cfg.get("custom_craft") or {}).get(
                "respect_windows", "advise")).lower()
            cwin = (task.payload or {}).get("window") or {}
            if cmode == "enforce" and cwin.get("available") and not cwin.get("in_window"):
                starts = "、".join(f"{int(h):02d}:00"
                                  for h in (cwin.get("best_start_hours") or []))
                return AdapterOutcome(
                    "blocked",
                    f"未到最佳开工窗口（{starts or '未知'}，约 "
                    f"{cwin.get('next_start_in_hours', '?')} 小时后），已延后开工")
        # 兑换任务必须先知道去哪个部门；兑换表没收录时直接跳过，
        # 而不是带着默认部门乱点（默认值会把医疗部门的商品当成目标）。
        if task.kind is TaskKind.EXCHANGE:
            if not self.enable_exchange:
                return AdapterOutcome(
                    "blocked",
                    "兑换未开启（以物换物无币价，金额闸门不适用），已跳过，需人工兑换")
            dept = str((task.payload or {}).get("department") or "").strip()
            if not dept:
                return AdapterOutcome(
                    "blocked", f"兑换缺少部门信息（兑换表未收录 {task.payload.get('name', '')}），跳过")
        # 材料低价买入时段：与产物「每日窗口」同一套 72h 逐小时价口径。
        # 默认 advise（只记录不拦），改成 enforce 才会真的延后到低价时段再买。
        if task.kind is TaskKind.BUY:
            mode = str((self.cfg.get("automation") or {}).get(
                "respect_material_windows", "advise")).lower()
            win = (task.payload or {}).get("window") or {}
            if mode == "enforce" and win.get("available") and not win.get("in_window"):
                hs = "、".join(f"{int(h):02d}:00" for h in (win.get("cheapest_hours") or []))
                return AdapterOutcome(
                    "blocked",
                    f"材料 {task.payload.get('name', '')} 不在低价买入时段（{hs or '未知'}，"
                    f"约 {win.get('next_window_in_hours')} 小时后），已延后")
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
            assist=self.assist and effective_dry,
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
            msg = f"{type(exc).__name__}: {exc}"
            # 抓屏失败属于环境问题（窗口被遮挡/最小化/切到后台），不是业务结论。
            # 记成 failed 会污染统计并触发连续失败计数；这里降级为 unknown_hold：
            # 不猜测、不重试，等下一轮窗口可见再判。
            low = msg.lower()
            if "screen grab" in low or "grab failed" in low:
                return AdapterOutcome(
                    "unknown_hold",
                    f"环境：抓屏失败（游戏窗口可能被遮挡/最小化），任务未完成也不重试；{msg}")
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
