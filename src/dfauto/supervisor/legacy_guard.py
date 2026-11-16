"""阶段 5E：旧入口提交注册表（SubmitSiteRegistry）。

令牌/守卫实现已迁移到中立模块 ``dfauto.submit_guard``（便于旧业务代码引用而不依赖
Supervisor 包）；本模块保留兼容导出与提交点登记表，供验收/静态审计使用。
"""
from __future__ import annotations

from dataclasses import dataclass

from ..submit_guard import (  # noqa: F401 - 兼容旧导入路径
    BypassBlocked,
    SubmitAuthority,
    SubmitToken,
    current_token,
    require_submit_token,
    supervisor_operation,
    in_supervisor_operation,
)

__all__ = [
    "SubmitSite", "SubmitSiteRegistry", "SUBMIT_SITES", "BypassBlocked",
    "SubmitAuthority", "SubmitToken", "current_token", "require_submit_token",
    "in_supervisor_operation", "supervisor_operation",
]


@dataclass
class SubmitSite:
    id: str
    file: str
    symbol: str
    kind: str
    risk: str = "high"
    wired: bool = True          # 5E：已接线（真实提交点必须有守卫）
    guarded: bool = True        # 是否调用 submit_guard
    note: str = ""

    def to_dict(self) -> dict:
        return dict(self.__dict__)


# 审计清单（阶段 5 规划/5E 接线清单）；wired=True 表示已接入 submit_guard
SUBMIT_SITES: list[SubmitSite] = [
    SubmitSite("S01", "src/dfauto/flows.py", "GameFlows.market_buy", "src_submit",
               note="确认弹窗提交（guard S01）"),
    SubmitSite("S02", "src/dfauto/flows.py", "GameFlows.market_sell", "src_submit",
               note="确认上架提交（guard S02）"),
    SubmitSite("S03", "src/dfauto/flows.py", "GameFlows.craft_one", "src_submit",
               note="制造主按钮（guard S03，两处 fallback 均守卫）"),
    SubmitSite("S04", "src/dfauto/flows.py", "GameFlows.handle_replenish", "src_submit",
               note="一键补齐购买（guard S04）"),
    SubmitSite("S05", "src/dfauto/flows.py", "GameFlows.claim_from_production",
               "src_submit", note="领取（guard S05）"),
    SubmitSite("S06", "src/dfauto/flows.py", "GameFlows.claim_all", "src_submit",
               note="批量领取（经 S05 守卫）"),
    SubmitSite("S07", "src/dfauto/flows.py", "GameFlows.buy_department_item",
               "src_submit", note="部门兑换/购买（guard S07）"),
    SubmitSite("S08", "src/dfauto/sellflow.py", "SellFlow.batch_sell", "src_submit",
               note="LIST_BTN（guard S08）"),
    SubmitSite("S09", "src/dfauto/sellflow.py", "SellFlow.submit_listing", "src_submit",
               note="LIST_BTN（guard S09）"),
    SubmitSite("T01", "tools/buy_coolant.py", "main", "tool_submit",
               note="真实买入（guard T01，默认拒绝）"),
    SubmitSite("T02", "tools/sell_ttv.py", "main", "tool_submit",
               note="真实上架（guard T02，默认拒绝）"),
    SubmitSite("T03", "tools/sell_verify_one.py", "main", "tool_submit",
               note="无条件上架（guard T03，默认拒绝）"),
    SubmitSite("B01", "tools/live_agent.py", "command_loop", "bus_action",
               note="总线动作（guard_bus_action，默认拒绝）"),
    SubmitSite("B02", "tools/live_drive.py", "main", "bus_action",
               note="实跑命令（guard_bus_action）"),
    SubmitSite("B03", "tools/live_cli.py", "main", "bus_action",
               note="总线 CLI（guard_bus_action）"),
    SubmitSite("B04", "tools/screen_click.py", "main", "bus_action",
               note="物理坐标直点（guard_bus_action）"),
]


class SubmitSiteRegistry:
    """提交点注册表：验收要求全部 wired/guarded，未登记真实提交点即失败。"""

    REQUIRED_FIELDS = ("id", "file", "symbol", "kind")
    KINDS = ("src_submit", "tool_submit", "bus_action")

    def __init__(self, sites: list[SubmitSite] | None = None) -> None:
        self.sites = list(sites if sites is not None else SUBMIT_SITES)

    def validate(self) -> None:
        ids: set[str] = set()
        keys: set[tuple[str, str]] = set()
        for s in self.sites:
            for f in self.REQUIRED_FIELDS:
                if not getattr(s, f):
                    raise ValueError(f"SubmitSite 缺字段 {f}: {s}")
            if s.id in ids:
                raise ValueError(f"重复 SubmitSite id: {s.id}")
            ids.add(s.id)
            key = (s.file, s.symbol)
            if key in keys:
                raise ValueError(f"重复提交点: {key}")
            keys.add(key)
            if s.kind not in self.KINDS:
                raise ValueError(f"非法 SubmitSite kind: {s.kind}")
            if not s.wired or not s.guarded:
                raise ValueError(f"提交点未接线/未守卫: {s.id}")

    def by_file(self, file: str) -> list[SubmitSite]:
        return [s for s in self.sites if s.file == file]

    def ensure_registered(self, file: str, symbol: str) -> SubmitSite:
        for s in self.sites:
            if s.file == file and s.symbol == symbol:
                return s
        raise ValueError(f"未注册的提交点: {file}:{symbol}")

    def unwired(self) -> list[SubmitSite]:
        return [s for s in self.sites if not (s.wired and s.guarded)]

    def to_dict(self) -> dict:
        return {"count": len(self.sites), "sites": [s.to_dict() for s in self.sites],
                "unwired": len(self.unwired())}
