# -*- coding: utf-8 -*-
"""价格历史库（SQLite）与趋势指标.

表结构::

    quotes(name TEXT, price INTEGER, ts REAL, source TEXT, bucket INTEGER,
           PRIMARY KEY(name, bucket))

``bucket = int(ts // 60)``（分钟桶），因此同一物品同一分钟重复写入是幂等的
（``INSERT OR IGNORE``）。仓库只存“分钟级去重后的报价”，30 天数据量可控。

Trend 字段口径（均为哈夫币 / 百分比）：

    last            最近一次报价
    min_7d/max_7d   近 7 天最低/最高价
    pct_rank_30d    现价在 30 天报价中的分位 0~1（0=历史最低，1=历史最高）
    slope_7d        近 7 天线性回归斜率，单位 %/天（相对均价）
    volatility      相邻报价涨跌幅的标准差（%），衡量波动
    samples         参与计算的样本数

用法::

    from dfauto.market import PriceStore
    store = PriceStore()                 # 默认 data/prices.db
    store.record(quotes)                 # quotes: dict[str, ItemQuote]
    t = store.trend(".300 BLK TTV")
    rows = store.history(".300 BLK TTV", days=30)
"""

from __future__ import annotations

import math
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

from .. import config as dfconfig
from ..models import ItemQuote
from .sources import norm_name

DEFAULT_DB = dfconfig.DATA / "prices.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS quotes (
    name   TEXT    NOT NULL,
    price  INTEGER NOT NULL,
    ts     REAL    NOT NULL,
    source TEXT,
    bucket INTEGER NOT NULL,
    PRIMARY KEY (name, bucket)
);
CREATE INDEX IF NOT EXISTS idx_quotes_name_ts ON quotes(name, ts);
"""


@dataclass
class QuoteRow:
    """一条价格历史记录。"""

    name: str
    price: int
    ts: float
    source: str = "unknown"

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "price": self.price, "ts": self.ts, "source": self.source}


@dataclass
class Trend:
    """趋势指标；无历史时各数值为 None / 0。"""

    last: Optional[int] = None
    min_7d: Optional[int] = None
    max_7d: Optional[int] = None
    pct_rank_30d: Optional[float] = None
    slope_7d: float = 0.0                 # %/天
    volatility: float = 0.0               # %
    samples: int = 0
    avg_7d: Optional[float] = None
    median_30d: Optional[float] = None
    first_ts: Optional[float] = None
    last_ts: Optional[float] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "last": self.last,
            "min_7d": self.min_7d,
            "max_7d": self.max_7d,
            "pct_rank_30d": self.pct_rank_30d,
            "slope_7d": self.slope_7d,
            "volatility": self.volatility,
            "samples": self.samples,
            "avg_7d": self.avg_7d,
            "median_30d": self.median_30d,
            "first_ts": self.first_ts,
            "last_ts": self.last_ts,
        }


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    vals = sorted(values)
    n = len(vals)
    mid = n // 2
    return float(vals[mid]) if n % 2 else (vals[mid - 1] + vals[mid]) / 2.0


class PriceStore:
    """SQLite 价格库。可传 ``db_path``；``db_path=":memory:"`` 用于测试。"""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = str(db_path) if db_path else str(DEFAULT_DB)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.executescript(_SCHEMA)
        self.conn.commit()

    # -- 生命周期 ----------------------------------------------------------
    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:  # noqa: BLE001
            pass

    def __enter__(self) -> "PriceStore":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # -- 写入 --------------------------------------------------------------
    def record(self, quotes: dict[str, ItemQuote] | Iterable[ItemQuote] | ItemQuote,
               source: str | None = None) -> int:
        """写入报价（同一 (物品, 分钟) 幂等去重），返回实际新增行数。"""
        if isinstance(quotes, ItemQuote):
            rows = [quotes]
        elif isinstance(quotes, dict):
            rows = [q for q in quotes.values() if isinstance(q, ItemQuote)]
        else:
            rows = [q for q in quotes if isinstance(q, ItemQuote)]
        payload = []
        for q in rows:
            price = int(q.price or 0)
            if price <= 0:
                continue  # 0 价=禁止交易/无行情，不入库
            name = norm_name(q.name)
            ts = float(q.ts or time.time())
            payload.append((name, price, ts, source or q.source or "unknown", int(ts // 60)))
        if not payload:
            return 0
        before = self.conn.total_changes
        self.conn.executemany(
            "INSERT OR IGNORE INTO quotes(name, price, ts, source, bucket) VALUES (?,?,?,?,?)",
            payload,
        )
        self.conn.commit()
        return self.conn.total_changes - before

    def record_quote(self, name: str, price: int, ts: float | None = None,
                     source: str = "manual") -> int:
        """写单条（测试/手工补录用）。"""
        q = ItemQuote(name=name, price=int(price), source=source, ts=float(ts or time.time()))
        return self.record(q)

    # -- 查询 --------------------------------------------------------------
    def _resolve(self, name: str) -> str:
        """历史里存的是规范名；直接命中不了就尝试规范化后的名字。"""
        if self._exists(name):
            return name
        n = norm_name(name)
        if self._exists(n):
            return n
        return name

    def _exists(self, name: str) -> bool:
        cur = self.conn.execute("SELECT 1 FROM quotes WHERE name=? LIMIT 1", (name,))
        return cur.fetchone() is not None

    def names(self) -> list[str]:
        cur = self.conn.execute("SELECT DISTINCT name FROM quotes ORDER BY name")
        return [r[0] for r in cur.fetchall()]

    def history(self, name: str, days: float = 30, now: float | None = None) -> list[QuoteRow]:
        """返回近 ``days`` 天的历史报价（按时间升序）。"""
        now = float(now if now is not None else time.time())
        resolved = self._resolve(name)
        cur = self.conn.execute(
            "SELECT name, price, ts, source FROM quotes WHERE name=? AND ts>=? ORDER BY ts ASC",
            (resolved, now - days * 86400),
        )
        return [QuoteRow(name=r[0], price=int(r[1]), ts=float(r[2]), source=r[3] or "unknown")
                for r in cur.fetchall()]

    def latest(self, name: str) -> QuoteRow | None:
        rows = self.history(name, days=3650)
        return rows[-1] if rows else None

    # -- 趋势 --------------------------------------------------------------
    def trend(self, name: str, now: float | None = None) -> Trend:
        """计算趋势指标；无历史时返回 ``Trend(samples=0)``。"""
        now = float(now if now is not None else time.time())
        rows = self.history(name, days=30, now=now)
        if not rows:
            return Trend()
        prices = [float(r.price) for r in rows]
        last = int(round(prices[-1]))
        rows_7d = [r for r in rows if r.ts >= now - 7 * 86400]
        p7 = [float(r.price) for r in rows_7d] or prices
        trend = Trend(
            last=last,
            min_7d=int(round(min(p7))),
            max_7d=int(round(max(p7))),
            samples=len(rows),
            first_ts=rows[0].ts,
            last_ts=rows[-1].ts,
        )
        # 30 日分位：现价在历史报价中的位置（0=最低，1=最高）
        below = sum(1 for p in prices if p < last)
        equal = sum(1 for p in prices if p == last)
        trend.pct_rank_30d = round((below + 0.5 * equal) / len(prices), 4)

        # 7 日斜率（%/天）：线性回归 price ~ days
        trend.slope_7d = self._slope_7d(rows_7d, now)
        # 波动率：相邻报价涨跌幅标准差（%）
        changes: list[float] = []
        for prev, cur in zip(prices, prices[1:]):
            if prev > 0:
                changes.append((cur / prev - 1.0) * 100.0)
        if len(changes) >= 2:
            mean = sum(changes) / len(changes)
            var = sum((c - mean) ** 2 for c in changes) / (len(changes) - 1)
            trend.volatility = round(math.sqrt(var), 3)
        trend.avg_7d = round(sum(p7) / len(p7), 1)
        trend.median_30d = round(_median(prices), 1)
        return trend

    @staticmethod
    def _slope_7d(rows: list[QuoteRow], now: float) -> float:
        if len(rows) < 2:
            return 0.0
        xs = [(r.ts - now) / 86400.0 for r in rows]
        ys = [float(r.price) for r in rows]
        n = len(xs)
        mx = sum(xs) / n
        my = sum(ys) / n
        denom = sum((x - mx) ** 2 for x in xs)
        if denom <= 1e-12:
            return 0.0
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / denom
        if my <= 0:
            return 0.0
        return round(slope / my * 100.0, 3)

