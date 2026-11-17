"""Unified market/economy boundary for DFAuto.

This is the single place new code should fetch quotes from. It does not import
planner; it wraps the existing market.sources adapters and keeps an injectable
fetcher for deterministic tests.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

from dfauto.models import ItemQuote


@dataclass(frozen=True)
class MarketSnapshot:
    quotes: dict[str, ItemQuote]
    source: str = "injected"
    fetched_at: float = field(default_factory=time.time)
    info: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_quotes(cls, quotes: Mapping[str, ItemQuote], *,
                    source: str = "injected", info: dict | None = None) -> "MarketSnapshot":
        return cls(dict(quotes), source=source, info=dict(info or {}))

    def to_meta(self) -> dict[str, Any]:
        return {"source": self.source, "fetched_at": self.fetched_at,
                "count": len(self.quotes), "info": self.info}


def load_fixture(path: str | Path) -> MarketSnapshot:
    """Load an offline quote fixture in the existing market snapshot format."""
    from dfauto.market.sources import load_quotes_json

    quotes = load_quotes_json(path)
    source = f"fixture:{Path(path).name}"
    return MarketSnapshot.from_quotes(quotes, source=source,
                                      info={"fixture": str(path), "source": source})


def fetch_market(cfg: dict | None = None, *, fast: bool = False,
                 force: bool = False, fetcher: Callable | None = None) -> MarketSnapshot:
    """Fetch quotes through existing market sources, or an injected fetcher.

    ``fetcher`` is called as ``fetcher(cfg, fast=fast, force=force)`` and may
    return a MarketSnapshot or a legacy ``(quotes, info)`` tuple.
    """
    if fetcher is not None:
        result = fetcher(cfg, fast=fast, force=force)
        if isinstance(result, MarketSnapshot):
            return result
        if isinstance(result, tuple) and len(result) == 2:
            return MarketSnapshot.from_quotes(result[0], source="injected",
                                              info=dict(result[1] or {}))
        raise TypeError("market fetcher 必须返回 MarketSnapshot 或 (quotes, info)")

    from dfauto.market.sources import fetch_all_detailed, fetch_core

    if fast:
        quotes = fetch_core(cfg)
        info = {"source": "moligod+kkrb(fast)", "filled": {}, "errors": {},
                "count": len(quotes), "sources": {}}
    else:
        quotes, info = fetch_all_detailed(cfg, force=force)
    source = str((info or {}).get("source") or "market")
    return MarketSnapshot.from_quotes(quotes, source=source, info=dict(info or {}))
