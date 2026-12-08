"""阶段 5E：GUI ↔ Supervisor 纯逻辑桥（可离线单元测试，不导入 tkinter/旧链路）。

F9 启动必须经过 SupervisorRuntime；本模块只做“是否允许启动/切换模式/展示状态”的判定，
真实构建在 ``dfauto.gui_supervisor``（延迟导入旧链路），避免 supervisor 包依赖 L0。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .modes import ModeController, SupervisorMode

__all__ = [
    "GUI_MODES", "GuiStartDecision", "decide_gui_start", "switch_mode_allowed",
    "format_status_lines", "format_status_summary",
]

# GUI 只暴露 OFF / OBSERVE；ENFORCE 必须走独立人工升级流程（5E 不开放真实 ENFORCE）
GUI_MODES = (SupervisorMode.OFF, SupervisorMode.OBSERVE)


@dataclass
class GuiStartDecision:
    allowed: bool
    reason: str
    mode: str

    def to_dict(self) -> dict:
        return {"allowed": self.allowed, "reason": self.reason, "mode": self.mode}


def decide_gui_start(*, mode: SupervisorMode | str, dry_run: bool,
                     supervisor_available: bool = True,
                     already_running: bool = False,
                     safety_known: bool = True,
                     runtime_locked: bool = False,
                     live: bool = False) -> GuiStartDecision:
    """F9 启动判定。

    默认仍是“只允许 dry-run”。``live=True``（config 双开关同时打开）时反过来：
    必须 ENFORCE 且 dry_run=False，否则拒绝——避免配置半开半关导致“以为是实战、
    实际干跑”或“以为是干跑、实际下单”。
    """
    try:
        m = mode if isinstance(mode, SupervisorMode) else SupervisorMode(str(mode))
    except ValueError:
        return GuiStartDecision(False, "未知模式，拒绝启动", str(mode))
    if already_running:
        return GuiStartDecision(False, "Supervisor 已在运行（禁止双执行器）", m.value)
    if not supervisor_available:
        return GuiStartDecision(False, "Supervisor 不可用，拒绝旧链路接管", m.value)
    if not safety_known:
        return GuiStartDecision(False, "Supervisor 安全状态未知，拒绝启动", m.value)
    if runtime_locked:
        return GuiStartDecision(False, "安全锁未解除，拒绝启动", m.value)
    if live:
        if m is not SupervisorMode.ENFORCE:
            return GuiStartDecision(
                False, f"实战模式要求 ENFORCE，当前 {m.value.upper()}，拒绝启动", m.value)
        if dry_run:
            return GuiStartDecision(
                False, "实战总开关已开但 dry_run=True（配置矛盾），拒绝启动", m.value)
        return GuiStartDecision(True, "", m.value)
    if m is SupervisorMode.OFF:
        return GuiStartDecision(False, "模式 OFF：请先切换 OBSERVE", m.value)
    if not dry_run:
        return GuiStartDecision(False, "未开实战总开关时只允许 dry-run，拒绝真实执行", m.value)
    if m not in GUI_MODES:
        return GuiStartDecision(False, "GUI 不允许直接进入 ENFORCE", m.value)
    return GuiStartDecision(True, "", m.value)


def switch_mode_allowed(current: SupervisorMode | str,
                        target: SupervisorMode | str,
                        *, live: bool = False) -> tuple[bool, str]:
    """GUI 模式切换：默认只允许 OFF↔OBSERVE；实战总开关打开时允许 ENFORCE。"""
    try:
        c = (current if isinstance(current, SupervisorMode)
             else SupervisorMode(str(current)))
        t = (target if isinstance(target, SupervisorMode)
             else SupervisorMode(str(target)))
    except ValueError as exc:
        return False, f"非法模式: {exc}"
    if t is SupervisorMode.ENFORCE and not live:
        return False, "GUI 禁止直接进入 ENFORCE（未开启实战总开关）"
    if c is t:
        return False, "模式未变化"
    return True, ""


def set_mode(controller: ModeController, target: SupervisorMode | str,
             *, live: bool = False) -> SupervisorMode:
    """执行 GUI 模式切换（需要控制器；不做确认弹窗，由界面负责）。"""
    ok, reason = switch_mode_allowed(controller.state.mode, target, live=live)
    if not ok:
        raise ValueError(reason)
    t = (target if isinstance(target, SupervisorMode)
         else SupervisorMode(str(target)))
    controller.state.mode = t
    controller.state.operator = "gui"
    controller.state.reason = "gui_switch"
    controller._save()  # noqa: SLF001 - 同包受控持久化
    controller._emit("gui_switch", t.value)  # noqa: SLF001
    return t


def format_status_summary(status: Any) -> str:
    """一行摘要：模式 / 干跑 / 队列 / 安全锁。"""
    if status is None:
        return "Supervisor：未启动（OFF）"
    d = status.to_dict() if hasattr(status, "to_dict") else dict(status)
    q = d.get("queue", {}) or {}
    safety = d.get("safety", {}) or {}
    lock = "锁定" if safety.get("locked") else "正常"
    return (f"Supervisor {d.get('mode', '?').upper()} · dry-run={d.get('dry_run')} · "
            f"队列 {q.get('queued', 0)}/{q.get('total', 0)} · "
            f"未知 {d.get('unknown_hold', 0)} · 安全账本 {lock}")


def format_status_lines(status: Any) -> list[str]:
    """GUI 详细展示行：模式、锁定原因、看门狗停止原因、UNKNOWN_HOLD、证据摘要。"""
    if status is None:
        return ["Supervisor：未启动（默认 OFF）"]
    d = status.to_dict() if hasattr(status, "to_dict") else dict(status)
    safety = d.get("safety", {}) or {}
    q = d.get("queue", {}) or {}
    lines = [
        f"模式：{d.get('mode', 'off').upper()}（dry_run={d.get('dry_run')}）",
        f"运行：{d.get('state', '?')} · 停止原因：{d.get('stopped_reason') or '无'}",
        f"队列：total={q.get('total', 0)} queued={q.get('queued', 0)} "
        f"done={q.get('done', 0)} failed={q.get('failed', 0)} blocked={q.get('blocked', 0)}",
        f"UNKNOWN_HOLD：{d.get('unknown_hold', 0)} 个",
        f"SafetyLedger：spent={safety.get('spent_total', 0)} "
        f"reserved={safety.get('reserved_total', 0)} "
        f"locked={bool(safety.get('locked'))}",
    ]
    if safety.get("blocked_reason"):
        lines.append(f"安全锁原因：{safety['blocked_reason']}")
    return lines
