# -*- coding: utf-8 -*-
"""DFAuto 行情数据层.

对外只暴露少数稳定接口，GUI / planner 都从这里取行情：

    from dfauto.market import fetch_all, fetch_item, PriceStore, Trend
    quotes = fetch_all()                      # dict[str, ItemQuote]，按 source_order 依次尝试
    quotes = fetch_all(cfg, force=True)       # 强制刷新（忽略 600s 缓存）
    q = fetch_item(".300 BLK TTV")            # 单物品核价（游戏内用；找不到返回 None）

数据源适配器在 sources.py：zxfps（首选，全量+涨跌）/ moligod（加密快照，配方级全价）/
kkrb（备用，Top1 配方+少量价格）/ dfapi（kkrb 镜像）。
"""

from __future__ import annotations

from . import sources
from .sources import (
    MarketUnavailable,
    SourceError,
    ItemQuote,
    SOURCES,
    SOURCE_ORDER,
    SAMPLE_DIR,
    alias_map,
    fetch_all,
    fetch_all_detailed,
    fetch_core,
    fetch_item,
    lookup_item,
    lookup_item_ex,
    make_index,
    norm_name,
)
from .store import PriceStore, QuoteRow, Trend

__all__ = [
    "sources",
    "MarketUnavailable",
    "SourceError",
    "ItemQuote",
    "SOURCES",
    "SOURCE_ORDER",
    "SAMPLE_DIR",
    "alias_map",
    "fetch_all",
    "fetch_all_detailed",
    "fetch_core",
    "fetch_item",
    "lookup_item",
    "lookup_item_ex",
    "make_index",
    "norm_name",
    "PriceStore",
    "QuoteRow",
    "Trend",
]

__version__ = "0.1.0"
