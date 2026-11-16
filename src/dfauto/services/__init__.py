"""L3 业务服务层入口（阶段 4）.

对外只暴露本包；业务代码通过 :func:`get_service` 取服务实例，
并用 :class:`ServiceContext` 注入配置、提交闸门、dry-run 开关与日志。
"""

from __future__ import annotations

import importlib
from typing import Any

from .base import (
    ServiceContext,
    ServiceResult,
    ServiceStatus,
    SubmitDecision,
    SubmitGate,
    SubmitOutcome,
    make_result,
)

__all__ = [
    "ServiceContext",
    "ServiceResult",
    "ServiceStatus",
    "SubmitDecision",
    "SubmitGate",
    "SubmitOutcome",
    "make_result",
    "get_service",
    "service_names",
    "SERVICE_NAMES",
]

_IMPL = {
    "buy": ("buy", "BuyService"),
    "sell": ("sell", "SellService"),
    "craft": ("craft", "CraftService"),
    "exchange": ("exchange", "ExchangeService"),
}
SERVICE_NAMES = tuple(_IMPL)


def service_names() -> tuple[str, ...]:
    return SERVICE_NAMES


def get_service(name: str, ctx: ServiceContext, backend: Any) -> Any:
    """按业务名构造服务实例（懒加载，避免 import 副作用）。"""
    key = str(name).strip().lower()
    if key not in _IMPL:
        raise KeyError(f"未知业务服务: {name}（可选 {SERVICE_NAMES}）")
    module_name, class_name = _IMPL[key]
    module = importlib.import_module(f".{module_name}", __package__)
    cls = getattr(module, class_name)
    return cls(ctx, backend)
