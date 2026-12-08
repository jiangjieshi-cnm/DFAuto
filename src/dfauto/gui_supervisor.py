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
                         operator: str = "gui",
                         assist: bool = False,
                         startup_mode: str | None = None) -> tuple[SupervisorRuntime, dict]:
    """构建 GUI 专用 SupervisorRuntime。

    三种运行态（互斥，由 config 决定）：

    * **LIVE 实战**（``safety.live_trading=true`` 且 ``automation.dry_run=false``）：
      会话、adapter、executor、SubmitAuthority 全部放开真实提交；提交仍逐项受
      ``safety.allow_*`` 授权键与 Safety 预算上限约束。
    * **ASSIST 半自动**：业务服务走 dry-run，但流程执行到提交点并保留现场，
      由人工点最后一下；``real_enabled`` 仍为 False。
    * **纯干跑**：完整编排到提交点后自动取消/关闭，不留现场。

    返回 ``(runtime, meta)``；meta 供 GUI 展示与后续控制。
    注意：这是唯一允许 GUI 侧导入 flows/sellflow 的模块，且只用于构造 Services 的 backend。
    """
    root = Path(root or config_mod.ROOT)
    live = config_mod.live_enabled(cfg)
    assist = bool(assist) and not live
    # 延迟导入旧业务原语（Windows GUI/游戏依赖，仅构造，不提交）
    from .flows import GameFlows  # noqa: PLC0415
    from .session import GameSession  # noqa: PLC0415
    from .sellflow import SellFlow  # noqa: PLC0415
    from .services.compat import (  # noqa: PLC0415
        GameFlowsBuyBackend, GameFlowsCraftBackend, GameFlowsExchangeBackend,
        SellFlowBackend,
    )

    mode_controller = ModeController(default_mode_path(root))
    if live:
        # 实战：显式进入 ENFORCE。上一次运行留下的安全锁（needs_unlock）在用户
        # 再次按 F9 时视为人工确认解除，并写回模式文件留痕。
        if mode_controller.state.needs_unlock:
            try:
                mode_controller.unlock(operator=operator or "gui",
                                       reason="live_start_confirmed")
            except Exception:  # noqa: BLE001 - 解锁失败则保持锁定，启动会被拒绝
                pass
        mode_controller.startup_effective_mode("enforce")
        if mode_controller.state.mode is not SupervisorMode.ENFORCE:
            mode_controller.require_enforce(
                operator=operator or "gui", confirm=True,
                preconditions={"live_trading": True, "dry_run_off": True})
    else:
        # 启动默认 OFF：配置模式固定 "off"，只降不升；上次非正常停止会变 OBSERVE+锁定
        if startup_mode:
            # 演练专用：显式指定启动模式（OFF 会被 runtime.start 拒绝）。
            # 这是显式覆盖"只降不升"的唯一入口；real_enabled 仍为 False，
            # 所以 OBSERVE 下绝不会真实提交，只是走完编排/验证流程。
            # SupervisorMode 已在模块顶部导入，不能在分支内重复 import
            # （会让整个函数把它当局部变量，live 分支第67行 UnboundLocalError）。
            mode_controller.state.mode = SupervisorMode(startup_mode)
            mode_controller.state.needs_unlock = False
            mode_controller.state.dirty_shutdown = False
            mode_controller._save()
        else:
            mode_controller.startup_effective_mode("off")

    # 真实模式下 session 必须真的点；ASSIST 也要真的点（否则走不到提交点）。
    # log_cb 一并交给 session：否则 supervisor 内部这套 flows 的「首次快照 / 价格
    # 闸口 / 数量核对」全都不进主日志，审计只剩一条 adapter_result（2026-11-22
    # 14:41 那轮买入就是这样，只能靠 dump 文件反推）。
    session = GameSession(cfg, dry_run=not (live or assist), log_cb=log_cb)
    flows = GameFlows(session)
    sell = SellFlow()
    backends = {
        "buy": GameFlowsBuyBackend(flows),
        "sell": SellFlowBackend(sell),
        "craft": GameFlowsCraftBackend(flows),
        "exchange": GameFlowsExchangeBackend(flows),
    }
    adapter = ServiceAdapter(backends, cfg=cfg, dry_run=not live,
                             business_allow={k: True for k in backends},
                             assist=assist,
                             enable_exchange=bool((cfg.get("automation") or {})
                                                  .get("enable_exchange", False)))
    store_dir = root / "data" / "supervisor" / "gui_runs"
    store_dir.mkdir(parents=True, exist_ok=True)
    run_id = None
    # 先建 runtime 需要 ledger 依赖 store；用 create 后注入统一 ledger
    runtime = SupervisorRuntime.create(adapter=adapter, plan_or_tasks=plan, cfg=cfg,
                                       store_dir=store_dir, mode_controller=mode_controller,
                                       operator=operator, run_id=run_id,
                                       dry_run=not live,
                                       logger=lambda msg, level="info": (
                                           log_cb(msg, level) if log_cb else None))
    ledger = SafetyLedger(runtime.store, SafetyLimits.from_config(cfg))
    # hooks 已经绑定 store；为让 hooks 使用统一 ledger，重建 executor 的 hooks_factory
    from .supervisor.hooks import CheckpointSubmitHooks  # noqa: PLC0415

    runtime.executor.hooks_factory = lambda op: CheckpointSubmitHooks(
        runtime.store, op, ledger=ledger)
    runtime.ledger = ledger
    # 统一 authority：实战模式下 real_enabled=True，其余情况保持关闭。
    from .submit_guard import SubmitAuthority, configure_authority  # noqa: PLC0415

    authority = SubmitAuthority(mode_provider=lambda: mode_controller.state.mode.value,
                                real_enabled=live, journal=runtime.journal, ledger=ledger)
    configure_authority(authority)
    meta = {"mode_controller": mode_controller, "authority": authority,
            "store_dir": store_dir, "run_id": runtime.run.run_id,
            "assist": assist, "live": live}
    return runtime, meta
