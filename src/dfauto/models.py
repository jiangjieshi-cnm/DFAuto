"""共享数据模型 (被 planner / market / gui 复用, 保持纯数据 + 轻方法)."""
from __future__ import annotations

import time
from dataclasses import dataclass, field, asdict
from typing import Any


def now() -> float:
    return time.time()


@dataclass
class ItemQuote:
    """一件物品的行情快照."""
    name: str
    price: int                              # 当前最低挂单价(或最近成交价), 单位 哈夫币
    source: str = "unknown"
    ts: float = field(default_factory=now)
    change_1d: float | None = None          # 百分比, 如 +3.2
    change_7d: float | None = None
    change_30d: float | None = None
    volume: int | None = None               # 若有成交量数据

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Material:
    name: str
    qty: int
    unit_price: int = 0                     # 行情单价(哈夫币)
    obtain: str = "market"                  # market / exchange / craft

    @property
    def cost(self) -> int:
        return self.qty * self.unit_price


@dataclass
class CraftOption:
    """一条可制造配方的盈利测算结果."""
    facility: str
    output: str
    output_qty: int
    materials: list[Material]
    craft_seconds: int
    sell_price: int                          # 单价
    fee_rate: float
    profit: int
    profit_per_hour: float
    trend_score: float = 0.0                 # 0~1, 价格潮汐/保值分
    score: float = 0.0                       # 综合排序分
    confidence: float = 0.5
    notes: list[str] = field(default_factory=list)
    required_level: int = 0

    @property
    def gross(self) -> int:
        return self.sell_price * self.output_qty

    @property
    def material_cost(self) -> int:
        return sum(m.cost for m in self.materials)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["gross"] = self.gross
        d["material_cost"] = self.material_cost
        return d


@dataclass
class MaterialNeed:
    """计划中需要买入/兑换的材料."""
    name: str
    qty: int
    max_unit_price: int                      # 可接受的最高单价
    obtain: str = "market"                   # market / exchange
    via: list[str] = field(default_factory=list)   # 兑换所需材料（可读文本）
    # 兑换原料的结构化明细 [{"name":..., "qty":...}, ...]：
    # obtain=exchange 时用于把「换这个材料需要的原料」展开成交易行买入任务，
    # 否则开了兑换开关也会因仓库缺原料而换不出来。
    exchange_materials: list[dict[str, Any]] = field(default_factory=list)
    reason: str = ""


@dataclass
class Plan:
    generated_at: float
    quotes: dict[str, ItemQuote]
    options: list[CraftOption]
    slots: dict[str, list[CraftOption]]
    buy_list: list[MaterialNeed]
    report_md: str = ""
    warnings: list[str] = field(default_factory=list)
    windows: dict[str, Any] = field(default_factory=dict)   # 每日买卖窗口分析（目标物 -> {markdown,data}）
