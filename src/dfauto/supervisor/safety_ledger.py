"""阶段 5E：统一 SafetyLedger（预算/次数/预留/结算/未知保留/审计）。

单一事实源：
* Supervisor（5B CheckpointStore）与 SubmitGate hooks 使用同一个 ledger；
* 旧入口 SubmitAuthority 在签发令牌前也查询同一 ledger（``check_action``）；
* 账本事件通过 CheckpointStore 的 BUDGET_* 事件持久化，重启由 store 恢复。

安全规则：reserve 必须先于真实提交；UNKNOWN_HOLD 保留占用不释放；重复结算幂等；
真实提交权限在本阶段保持关闭（real_enabled=False）。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

__all__ = ["SafetyLedgerError", "SafetyLimits", "SafetyLedger"]


class SafetyLedgerError(RuntimeError):
    """预算/次数/权限不足或账本状态不允许提交。"""


@dataclass
class SafetyLimits:
    max_actions: int = 0                 # 0=不限制
    max_spend_total: int = 0
    max_spend_per_hour: int = 0
    allow_market_buy: bool = False
    allow_market_sell: bool = False
    allow_department_exchange: bool = False
    allow_craft: bool = False

    @classmethod
    def from_config(cls, cfg: dict | None) -> "SafetyLimits":
        cfg = cfg or {}
        safety = cfg.get("safety", {}) or {}
        return cls(
            max_actions=int(cfg.get("automation", {}).get("max_actions_per_minute", 0) or 0) * 60,
            max_spend_total=int(safety.get("max_spend_per_session", 0) or 0),
            max_spend_per_hour=int(safety.get("max_spend_per_hour", 0) or 0),
            allow_market_buy=bool(safety.get("allow_market_buy", False)),
            allow_market_sell=bool(safety.get("allow_market_sell", False)),
            allow_department_exchange=bool(safety.get("allow_department_exchange", False)),
            allow_craft=bool(safety.get("allow_craft", False)),
        )


class SafetyLedger:
    """持久化账本（基于 CheckpointStore 的预算事件）。"""

    def __init__(self, store: Any, limits: SafetyLimits | None = None,
                 *, clock=time.time) -> None:
        self.store = store
        self.limits = limits or SafetyLimits()
        self._clock = clock
        self._settled: dict[str, str] = {}       # operation_id -> committed/released
        self._blocked_reason: str = ""
        self.sync_from_store()

    # ------------------------------------------------------------------ 同步
    def sync_from_store(self) -> None:
        """从 store 的预算/预留/事件恢复；不重置历史消耗。"""
        self.store.budgets.setdefault("reserved", 0)
        self.store.budgets.setdefault("spent", 0)
        # 先按 WAL 恢复历史结算，再标记当前仍预留的 operation（UNKNOWN_HOLD 保留）
        try:
            from .events import EventType  # noqa: PLC0415
            events, _ = self.store.wal.replay(repair=False)
            for ev in events:
                if not ev.operation_id:
                    continue
                if ev.event_type == EventType.BUDGET_COMMITTED:
                    self._settled[ev.operation_id] = "committed"
                elif ev.event_type == EventType.BUDGET_RELEASED:
                    self._settled.setdefault(ev.operation_id, "released")
        except Exception:  # noqa: BLE001 - 恢复失败不应掩盖 store 预算
            pass
        for op_id, cost in list(getattr(self.store, "reservations", {}).items()):
            self._settled[op_id] = "reserved"

    @property
    def spent_total(self) -> int:
        return int(self.store.budgets.get("spent", 0))

    @property
    def reserved_total(self) -> int:
        return int(self.store.budgets.get("reserved", 0))

    def _hour_spent(self) -> int:
        """最近 60 分钟已提交花费（从 WAL 事件恢复；无事件时 0）。"""
        now = self._clock()
        total = 0
        try:
            events, _ = self.store.wal.replay(repair=False)
        except Exception:  # noqa: BLE001
            return 0
        from .events import EventType  # noqa: PLC0415

        for ev in events:
            if ev.event_type != EventType.BUDGET_COMMITTED:
                continue
            if now - float(ev.timestamp_epoch) <= 3600:
                total += int((ev.payload or {}).get("cost", 0))
        return total

    # ------------------------------------------------------------------ 权限/限额
    def check_action(self, business: str, *, enforce_permissions: bool = False) -> None:
        if self._blocked_reason:
            raise SafetyLedgerError(f"账本已锁定: {self._blocked_reason}")
        allow = {"buy": self.limits.allow_market_buy,
                 "sell": self.limits.allow_market_sell,
                 "exchange": self.limits.allow_department_exchange,
                 "craft": self.limits.allow_craft}
        if enforce_permissions and business in allow and not allow[business]:
            raise SafetyLedgerError(f"{business} 未授权（safety.allow_* = false）")
        if self.limits.max_actions:
            count = sum(1 for v in self._settled.values() if v == "committed")
            if count >= self.limits.max_actions:
                raise SafetyLedgerError("动作次数达到上限")

    def can_spend(self, cost: int) -> None:
        cost = max(0, int(cost))
        if self.limits.max_spend_total and self.spent_total + self.reserved_total + cost > \
                self.limits.max_spend_total:
            raise SafetyLedgerError("超过总预算（含已预留）")
        if self.limits.max_spend_per_hour and self._hour_spent() + self.reserved_total + cost > \
                self.limits.max_spend_per_hour:
            raise SafetyLedgerError("超过每小时预算（含已预留）")

    # ------------------------------------------------------------------ 预留/结算
    def reserve(self, operation: Any, cost: int) -> None:
        op_id = operation.operation_id
        if op_id in self._settled:
            raise SafetyLedgerError(f"operation 已预留/结算: {op_id}")
        self.check_action(operation.business)
        self.can_spend(cost)
        self.store.reserve_budget(operation, int(cost))
        self._settled[op_id] = "reserved"
        from .events import EventType  # noqa: PLC0415
        self.store.append(EventType.BUDGET_RESERVED_LEDGER, module="safety_ledger",
                          task_id=operation.task_id, operation_id=op_id,
                          payload={"cost": int(cost), "business": operation.business,
                                   "at": self._clock()})

    def commit(self, operation: Any) -> None:
        op_id = operation.operation_id
        state = self._settled.get(op_id)
        if state == "committed":
            return
        if state != "reserved":
            raise SafetyLedgerError(f"operation 未预留，不能 commit: {op_id}")
        self.store.commit_budget(operation)
        self._settled[op_id] = "committed"

    def release(self, operation: Any) -> None:
        op_id = operation.operation_id
        state = self._settled.get(op_id)
        if state == "released":
            return
        if state != "reserved":
            raise SafetyLedgerError(f"operation 未预留，不能 release: {op_id}")
        self.store.release_budget(operation)
        self._settled[op_id] = "released"

    def hold_unknown(self, operation: Any, reason: str = "unknown") -> None:
        """UNKNOWN_HOLD：保留预留，不释放；记录原因等待人工。"""
        op_id = operation.operation_id
        if self._settled.get(op_id) == "reserved":
            from .events import EventType  # noqa: PLC0415
            self.store.append(EventType.BUDGET_HOLD_UNKNOWN, module="safety_ledger",
                              task_id=operation.task_id, operation_id=op_id,
                              result="unknown", reason_code=reason,
                              payload={"reason": reason, "at": self._clock()})

    def lock(self, reason: str) -> None:
        self._blocked_reason = reason
        try:
            from .events import EventType  # noqa: PLC0415
            self.store.append(EventType.SAFETY_LOCKED, module="safety_ledger",
                              result="locked", reason_code="safety_locked",
                              reason_text=reason)
        except Exception:  # noqa: BLE001
            pass

    def unlock(self, *, operator: str, reason: str) -> None:
        if not operator or not reason:
            raise SafetyLedgerError("unlock 需要 operator/reason")
        self._blocked_reason = ""
        try:
            from .events import EventType  # noqa: PLC0415
            self.store.append(EventType.SAFETY_UNLOCKED, module="safety_ledger",
                              result="unlocked", reason_code="manual_unlock",
                              reason_text=f"{operator}: {reason}")
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ 观测
    def status(self) -> dict:
        return {
            "spent_total": self.spent_total,
            "reserved_total": self.reserved_total,
            "hour_spent": self._hour_spent(),
            "settled": dict(self._settled),
            "locked": bool(self._blocked_reason),
            "blocked_reason": self._blocked_reason,
            "limits": {"max_actions": self.limits.max_actions,
                       "max_spend_total": self.limits.max_spend_total,
                       "max_spend_per_hour": self.limits.max_spend_per_hour,
                       "allow_market_buy": self.limits.allow_market_buy,
                       "allow_market_sell": self.limits.allow_market_sell,
                       "allow_department_exchange": self.limits.allow_department_exchange},
        }
