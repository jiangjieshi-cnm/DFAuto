# -*- coding: utf-8 -*-
"""Controller 协议（L0 执行层的最小抽象）。

阶段 1 / M1：只定义协议与错误类型，不提供真实实现。
- 真实实现（FastAgentController / LegacySessionController）留到后续任务；
- 本包内 FakeController（fake.py）用于离线测试；
- 协议只描述"动作原语"，不包含任何游戏业务语义（导航/业务/经济判断不在这里）。

设计约束（见 docs/audit/DFAuto_阶段0_阶段1准入建议.md §5）：
  * 坐标一律归一化 0~1（相对游戏客户区）；
  * capture() 返回一帧 BGR ndarray（已裁剪到客户区）；
  * 动作方法默认不猜测、不重试；是否重试由上层策略决定；
  * health()/metrics() 供监督层与排障使用，不参与业务判定。
"""
from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

import numpy as np

__all__ = ["Controller", "ControllerError"]


class ControllerError(RuntimeError):
    """执行层错误（截图失败、Agent 不可用、未实现的动作等）."""


@runtime_checkable
class Controller(Protocol):
    """L0 执行层协议：截图 + 键鼠原语 + 健康/度量。

    实现方：
      * FakeController（阶段 1，离线测试）
      * FastAgentController（后续：文件总线 → 提权 agent）
      * LegacySessionController（后续：winio 直连，兼容旧 GUI/旧 flows）
    """

    def capture(self) -> np.ndarray:
        """抓取一帧游戏客户区图像（BGR）。"""
        ...

    def click(self, nx: float, ny: float, *, wait: float = 0.0) -> None:
        """在归一化坐标 (nx, ny) 处点击一次（左键）。"""
        ...

    def key(self, name: str, *, wait: float = 0.0) -> None:
        """按一次键（如 "esc" / "tab"）。"""
        ...

    def wheel(self, notches: int, at: tuple[float, float] | None = None) -> None:
        """滚轮：notches>0 上滚、<0 下滚；at 为归一化鼠标位置（None=当前位置）。"""
        ...

    def foreground(self) -> bool:
        """把目标窗口置前并校验；成功返回 True。"""
        ...

    def health(self) -> dict[str, Any]:
        """返回执行层健康状态（agent 存活、窗口、最近错误等）。"""
        ...

    def metrics(self) -> dict[str, Any]:
        """返回最近调用计数/耗时等度量（可为空 dict）。"""
        ...
