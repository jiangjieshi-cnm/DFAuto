"""阶段 5E：GUI F9 的 Supervisor 构建器（唯一一处 GUI 延迟导入旧链路）。

旧 ``AutomationRunner`` 不再由 F9 使用；F9 → SupervisorRuntime → TaskQueue →
TaskExecutor → ServiceAdapter → Services（always dry-run）。旧业务 driver 仅作为
Services 的底层原语，由 ``services.compat`` 适配，不独立真实执行。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from . import config as config_mod
from .supervisor.adapter import ServiceAdapter
from .supervisor.modes import ModeController, SupervisorMode
from .supervisor.runtime import SupervisorRuntime
from .supervisor.safety_ledger import SafetyLedger, SafetyLimits

__all__ = ["build_gui_supervisor", "default_mode_path"]


def default_mode_path(root: Path | None = None) -> Path:
    return (root or config_mod.ROOT) / "data" / "supervisor" / "gui_mode.json"


def build_gui_supervisor(cfg: dict, plan: Any, log_cb: Callable | None = None,
                         *, root: Path | None = None,
                         operator: str = "gui") -> tuple[SupervisorRuntime, dict]:
    """构建 GUI 专用 SupervisorRuntime（强制 dry-run、真实权限关闭）。

    返回 ``(runtime, meta)``；meta 供 GUI 展示与后续控制。
    注意：这是唯一允许 GUI 侧导入 flows/sellflow 的模块，且只用于构造 Services 的 backend。
    """
    root = Path(root or config_mod.ROOT)
    # 延迟导入旧业务原语（Windows GUI/游戏依赖，仅构造，不提交）
    from .flows import GameFlows  # noqa: PLC0415
    from .session import GameSession  # noqa: PLC0415
    from .sellflow import SellFlow  # noqa: PLC0415
    from .services.compat import (  # noqa: PLC0415
        GameFlowsBuyBackend, GameFlowsCraftBackend, GameFlowsExchangeBackend,
        SellFlowBackend,
    )

    mode_controller = ModeController(default_mode_path(root))
    # 启动默认 OFF：配置模式固定 "off"，只降不升；上次非正常停止会变 OBSERVE+锁定
    # 5E：GUI 启动后默认 OFF；用户显式切 OBSERVE 后才能 F9（不自动升级）
    mode_controller.startup_effective_mode("off")

    session = GameSession(cfg, dry_run=True)
    flows = GameFlows(session)
    sell = SellFlow()
    backends = {
        "buy": GameFlowsBuyBackend(flows),
        "sell": SellFlowBackend(sell),
        "craft": GameFlowsCraftBackend(flows),
        "exchange": GameFlowsExchangeBackend(flows),
    }
    adapter = ServiceAdapter(backends, cfg=cfg, dry_run=True,
                             business_allow={k: True for k in backends})
    store_dir = root / "data" / "supervisor" / "gui_runs"
    store_dir.mkdir(parents=True, exist_ok=True)
    run_id = None
    # 先建 runtime 需要 ledger 依赖 store；用 create 后注入统一 ledger
    runtime = SupervisorRuntime.create(adapter=adapter, plan_or_tasks=plan, cfg=cfg,
                                       store_dir=store_dir, mode_controller=mode_controller,
                                       operator=operator, run_id=run_id,
                                       logger=lambda msg, level="info": (
                                           log_cb(msg, level) if log_cb else None))
    ledger = SafetyLedger(runtime.store, SafetyLimits.from_config(cfg))
    # hooks 已经绑定 store；为让 hooks 使用统一 ledger，重建 executor 的 hooks_factory
    from .supervisor.hooks import CheckpointSubmitHooks  # noqa: PLC0415

    runtime.executor.hooks_factory = lambda op: CheckpointSubmitHooks(
        runtime.store, op, ledger=ledger)
    runtime.ledger = ledger
    # 旧入口统一 authority：真实提交关闭；ENFORCE 且 real_enabled=False 仍拒绝
    from .submit_guard import SubmitAuthority, configure_authority  # noqa: PLC0415

    authority = SubmitAuthority(mode_provider=lambda: mode_controller.state.mode.value,
                                real_enabled=False, journal=runtime.journal, ledger=ledger)
    configure_authority(authority)
    meta = {"mode_controller": mode_controller, "authority": authority,
            "store_dir": store_dir, "run_id": runtime.run.run_id}
    return runtime, meta
