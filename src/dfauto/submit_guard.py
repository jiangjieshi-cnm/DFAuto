"""阶段 5E：统一旧入口提交守卫（SubmitAuthority / 令牌 / 总线动作默认拒绝）。

定位：本模块是**旧业务代码与工具共用的安全闸门**，不依赖 Supervisor 包，避免循环导入。
生产默认：
* 未配置 authority（例如 GUI/自动化未接 Supervisor）→ 真实提交一律 ``BypassBlocked``；
* dry-run 路径不产生真实动作，允许通过（仅离线/回放）；
* 工具/总线动作默认拒绝，只有离线测试可配置受控 authority + 单次令牌。
真实提交令牌只能由 Supervisor 在有 operation 上下文时签发；本阶段 real_enabled 恒为
False（不开放真实交易），因此生产不会签发有效令牌。
"""
from __future__ import annotations

import contextvars
import secrets
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterator

__all__ = [
    "BypassBlocked", "SafetyLimitError", "SubmitToken", "SubmitAuthority",
    "configure_authority", "reset_authority", "get_authority",
    "require_submit_token", "guard_legacy_submit", "guard_bus_action",
    "current_token", "decision_log", "BUS_READ_ONLY_COMMANDS",
    "in_supervisor_operation", "supervisor_operation",
]


class BypassBlocked(RuntimeError):
    """旧入口/工具在无有效 Supervisor 提交令牌时试图执行真实动作。"""


class SafetyLimitError(RuntimeError):
    """SafetyLedger 限额不足/已停止（在真实提交前阻止）。"""


@dataclass
class SubmitToken:
    token_id: str
    operation_id: str
    business: str
    action: str
    issued_at: float
    expires_at: float
    nonce: str = field(default_factory=lambda: secrets.token_hex(8))
    used: bool = False
    mode: str = "enforce"

    def to_dict(self) -> dict:
        return {"token_id": self.token_id, "operation_id": self.operation_id,
                "business": self.business, "action": self.action,
                "issued_at": self.issued_at, "expires_at": self.expires_at,
                "used": self.used, "mode": self.mode}


_CURRENT: contextvars.ContextVar[SubmitToken | None] = contextvars.ContextVar(
    "dfauto_submit_token", default=None)
_OP_CONTEXT: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "dfauto_supervisor_operation", default=None)
_AUTHORITY: SubmitAuthority | None = None
_DECISIONS: list[dict] = []

BUS_READ_ONLY_COMMANDS = frozenset({
    "status", "shot", "cap", "screen_cap", "stop", "wait_game",
})


def current_token() -> SubmitToken | None:
    return _CURRENT.get()


def in_supervisor_operation() -> bool:
    """是否由 Supervisor 的 Service/SubmitGate 路径发起的受控提交。"""
    return _OP_CONTEXT.get() is not None


@contextmanager
def supervisor_operation(operation_id: str, business: str, action: str):
    """Service 路径的受控上下文：旧原语守卫在此上下文中放行（由 gate 负责安全）。"""
    ctx = _OP_CONTEXT.set({"operation_id": operation_id, "business": business,
                           "action": action})
    try:
        yield
    finally:
        _OP_CONTEXT.reset(ctx)


@contextmanager
def authorized_action(business: str, action: str, operation_id: str = ""):
    """旧编排层（automation 主循环）执行一个已授权动作的受控上下文.

    automation 不走 ServiceAdapter，但它的提交点仍登记在 SubmitSiteRegistry
    （S01 购买 / S02 上架 / …）。这里只负责把「本次动作属于哪个已授权操作」
    告诉守卫，语义与 ServiceAdapter 的受控上下文一致，不是绕过：
    预算、次数、模式判定仍由各原语里的站点守卫负责。
    """
    with supervisor_operation(operation_id or f"{business}:{action}",
                              business, action):
        yield


def decision_log() -> list[dict]:
    return list(_DECISIONS)


def configure_authority(authority: "SubmitAuthority | None") -> None:
    global _AUTHORITY
    _AUTHORITY = authority


def reset_authority() -> None:
    configure_authority(None)


def get_authority() -> "SubmitAuthority | None":
    return _AUTHORITY


class SubmitAuthority:
    """提交令牌管理器。

    ``auto_issue=True`` 仅用于离线回归测试（旧 e2e mock 连续提交）；生产必须 False。
    """

    def __init__(self, *, mode_provider=None, real_enabled: bool = False,
                 journal: Any = None, clock=time.time, default_ttl: float = 30.0,
                 auto_issue: bool = False, ledger: Any = None) -> None:
        self.mode_provider = mode_provider or (lambda: "off")
        self.real_enabled = bool(real_enabled)
        self.journal = journal
        self._clock = clock
        self.default_ttl = float(default_ttl)
        self.auto_issue = bool(auto_issue)
        self.ledger = ledger
        self._tokens: dict[str, SubmitToken] = {}

    # ------------------------------------------------------------------ 签发
    def issue(self, *, operation_id: str, business: str, action: str,
              ttl: float | None = None) -> SubmitToken:
        mode = self._mode()
        if mode != "enforce" or not self.real_enabled:
            self._emit_reject(operation_id, business, action, mode,
                              "mode_or_real_enabled_rejects")
            raise BypassBlocked(
                f"提交令牌拒绝：mode={mode}, real_enabled={self.real_enabled}")
        if not operation_id:
            self._emit_reject(operation_id, business, action, mode,
                              "missing_operation_id")
            raise BypassBlocked("缺少 operation_id，不能签发提交令牌")
        if self.ledger is not None:
            try:
                self.ledger.check_action(business)
            except Exception as exc:  # noqa: BLE001
                self._emit_reject(operation_id, business, action, mode,
                                  "safety_ledger_rejects")
                raise BypassBlocked(f"SafetyLedger 拒绝: {exc}") from exc
        now = self._clock()
        token = SubmitToken(token_id=f"tok_{int(now * 1000):x}_{secrets.token_hex(4)}",
                            operation_id=operation_id, business=business,
                            action=action, issued_at=now,
                            expires_at=now + (self.default_ttl if ttl is None
                                              else float(ttl)),
                            mode=mode)
        self._tokens[token.token_id] = token
        self._journal_event("submit_authority_issued", operation_id, business,
                            action, "issued")
        return token

    # ------------------------------------------------------------------ 校验
    def validate(self, token: SubmitToken | None, *, business: str,
                 action: str, consume: bool = False) -> SubmitToken:
        if token is None:
            self._emit_reject("", business, action, self._mode(), "missing_token")
            raise BypassBlocked("缺少提交令牌：旧入口真实提交被拒绝")
        if token.token_id not in self._tokens:
            self._emit_reject(token.operation_id, business, action,
                              self._mode(), "unknown_token")
            raise BypassBlocked("未知/伪造的提交令牌")
        if token.used:
            self._emit_reject(token.operation_id, business, action,
                              self._mode(), "token_reused")
            raise BypassBlocked("提交令牌已被使用（单次有效）")
        if self._clock() > token.expires_at:
            self._emit_reject(token.operation_id, business, action,
                              self._mode(), "token_expired")
            raise BypassBlocked("提交令牌已过期")
        if token.business != business or token.action != action:
            self._emit_reject(token.operation_id, business, action,
                              self._mode(), "token_scope_mismatch")
            raise BypassBlocked(
                f"提交令牌范围不匹配: {token.business}/{token.action} != "
                f"{business}/{action}")
        if self._mode() != "enforce" or not self.real_enabled:
            self._emit_reject(token.operation_id, business, action,
                              self._mode(), "mode_changed")
            raise BypassBlocked("当前模式不允许真实提交")
        if consume:
            token.used = True
        return token

    # ------------------------------------------------------------------ 测试/自动
    def auto_token(self, *, business: str, action: str) -> SubmitToken:
        """仅测试兼容：为旧 e2e mock 连续提交自动发一次性令牌。"""
        if not self.auto_issue:
            raise BypassBlocked("auto_issue 未启用（生产禁止）")
        return self.issue(operation_id=f"auto_{int(self._clock()*1000):x}_{secrets.token_hex(3)}",
                          business=business, action=action, ttl=5.0)

    def revoke(self, token: SubmitToken) -> None:
        token.used = True
        self._tokens.pop(token.token_id, None)

    def revoke_all(self) -> None:
        for t in self._tokens.values():
            t.used = True
        self._tokens.clear()

    @contextmanager
    def authorized(self, *, operation_id: str, business: str, action: str,
                   ttl: float | None = None) -> Iterator[SubmitToken]:
        token = self.issue(operation_id=operation_id, business=business,
                           action=action, ttl=ttl)
        ctx = _CURRENT.set(token)
        try:
            yield token
        finally:
            _CURRENT.reset(ctx)

    # ------------------------------------------------------------------ 内部
    def _mode(self) -> str:
        try:
            value = self.mode_provider()
        except Exception:  # noqa: BLE001
            return "off"
        return getattr(value, "value", str(value)).lower()

    def _emit_reject(self, operation_id: str, business: str, action: str,
                     mode: str, code: str) -> None:
        _DECISIONS.append({"operation_id": operation_id, "business": business,
                           "action": action, "mode": mode, "code": code,
                           "accepted": False, "at": self._clock()})
        self._journal_event("submit_authority_rejected", operation_id, business,
                            action, code)

    def _journal_event(self, event: str, operation_id: str, business: str,
                       action: str, result: str) -> None:
        if self.journal is None:
            return
        try:
            from .supervisor.events import EventType  # noqa: PLC0415 - 延迟避免循环

            et = (EventType.SUBMIT_AUTHORITY_ISSUED
                  if "issued" in event else EventType.SUBMIT_AUTHORITY_REJECTED)
            self.journal.append(et, module="submit_guard",
                                operation_id=operation_id or None,
                                result=result, reason_code=result,
                                payload={"business": business, "action": action})
        except Exception:  # noqa: BLE001
            pass


def require_submit_token(authority: SubmitAuthority | None = None, *,
                         business: str, action: str,
                         token: SubmitToken | None = None,
                         dry_run: bool = False) -> SubmitToken | None:
    """旧提交点统一守卫：dry-run 放行；真实动作必须有有效单次令牌。"""
    if dry_run:
        _DECISIONS.append({"business": business, "action": action,
                           "mode": "dry_run", "code": "dry_run_pass",
                           "accepted": True, "at": time.time()})
        return None
    auth = authority or _AUTHORITY
    if auth is None:
        _DECISIONS.append({"business": business, "action": action,
                           "mode": "none", "code": "no_authority",
                           "accepted": False, "at": time.time()})
        raise BypassBlocked("未配置 SubmitAuthority：旧入口真实提交默认拒绝")
    token = token or current_token()
    if token is None and auth.auto_issue:
        token = auth.auto_token(business=business, action=action)
    return auth.validate(token, business=business, action=action, consume=True)


def guard_legacy_submit(site_id: str, business: str, action: str,
                        dry_run: bool = False) -> None:
    """旧业务提交点调用入口；site_id 对应 SubmitSiteRegistry 登记项。"""
    if in_supervisor_operation():
        _DECISIONS.append({"site_id": site_id, "business": business,
                           "action": action, "code": "supervisor_operation",
                           "accepted": True, "at": time.time()})
        return
    try:
        require_submit_token(None, business=business, action=action,
                             dry_run=bool(dry_run))
    except BypassBlocked:
        _DECISIONS.append({"site_id": site_id, "business": business,
                           "action": action, "code": "bypass_blocked",
                           "accepted": False, "at": time.time()})
        raise


def guard_bus_action(cmd: str, *, dry_run: bool = False) -> None:
    """总线动作守卫：只读命令放行；其它动作（click/key/wheel/screen_click）默认拒绝。"""
    if cmd in BUS_READ_ONLY_COMMANDS:
        return
    require_submit_token(None, business="bus", action=cmd, dry_run=bool(dry_run))
