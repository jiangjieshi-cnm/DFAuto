# -*- coding: utf-8 -*-
"""dfauto.controller —— L0 执行层抽象（阶段 1 完成版）。

导出：
  Controller              协议（base.py；坐标归一化、capture 返回 BGR ndarray）
  ControllerError         执行层错误
  BusClient / BusPaths    文件总线客户端与路径（bus.py）
  send / next_id / agent_alive  默认总线实例的模块级函数（兼容旧 live_cli 公共接口）
  FastAgentController     提权 Agent 后端实现（fast.py：screen_cap / screen_click / key / wheel）
  LegacySessionController 旧 GameSession 适配器（legacy.py：winio 直连栈）
  FakeBus / FakeController 离线测试替身（fake.py）

三层实现共用同一 Controller 协议；FastAgentIO / uinav.AgentIO 为兼容 facade
（见 ADR-0002），其公共签名与旧版保持一致。
"""
from __future__ import annotations

from .base import Controller, ControllerError
from .bus import (
    BUS,
    CMDS,
    RESULTS,
    STATE,
    BusClient,
    BusPaths,
    agent_alive,
    next_id,
    send,
)
from .fake import FakeBus, FakeController
from .fast import FastAgentController
from .legacy import LegacySessionController

__all__ = [
    # 协议
    "Controller",
    "ControllerError",
    # 文件总线
    "BusClient",
    "BusPaths",
    "BUS",
    "CMDS",
    "RESULTS",
    "STATE",
    "send",
    "next_id",
    "agent_alive",
    # 真实后端
    "FastAgentController",
    "LegacySessionController",
    # 离线替身
    "FakeBus",
    "FakeController",
]
