# -*- coding: utf-8 -*-
"""PriceStore 单元测试（SQLite 内存库，无网络）。

可直接 ``python tests/test_store.py`` 运行（自带 assert 与 main），也兼容 pytest。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from dfauto.market import PriceStore  # noqa: E402
from dfauto.market.sources import norm_name  # noqa: E402
from dfauto.models import ItemQuote  # noqa: E402


def _store() -> PriceStore:
    return PriceStore(":memory:")


def test_record_and_history():
    store = _store()
    now = time.time()
    n = store.record({
        norm_name(".300 BLK TTV"): ItemQuote(name=".300 BLK TTV", price=7000,
                                             source="test", ts=now - 3600),
        norm_name("航天冷却剂"): ItemQuote(name="航天冷却剂", price=343000,
                                            source="test", ts=now - 3600),
    })
    assert n == 2
    rows = store.history(".300 BLK TTV", days=7, now=now)
    assert len(rows) == 1
    assert rows[0].price == 7000 and rows[0].name == ".300 BLK TTV"
    # 别名查询也能命中
    assert store.history(".300BLK TTV", days=7, now=now)
    store.close()


def test_idempotent_same_minute():
    store = _store()
    # 固定到当前分钟的第 5 秒，避免恰好在 :59 时 +2 秒跨分钟导致测试抖动。
    now = time.time()
    now = now - (now % 60) + 5
    store.record_quote(".300 BLK TTV", 7000, ts=now)
    # 同一分钟再写 → 忽略
    assert store.record_quote(".300 BLK TTV", 7100, ts=now + 2) == 0
    rows = store.history(".300 BLK TTV", days=1, now=now + 10)
    assert len(rows) == 1 and rows[0].price == 7000
    # 下一分钟 → 新增
    assert store.record_quote(".300 BLK TTV", 7200, ts=now + 61) == 1
    assert len(store.history(".300 BLK TTV", days=1, now=now + 120)) == 2
    store.close()


def test_zero_price_not_recorded():
    store = _store()
    now = time.time()
    store.record({norm_name("高级燃料"): ItemQuote(name="高级燃料", price=0, ts=now)})
    assert store.history("高级燃料", days=1) == []
    store.close()


def test_trend_metrics():
    store = _store()
    now = time.time()
    # 30 天，每天一个点：价格从 10000 线性跌到 5000（现价处于低位）
    for i in range(30):
        price = 10000 - i * int(5000 / 29)
        store.record_quote("A产物", max(price, 4000), ts=now - (29 - i) * 86400)
    t = store.trend("A产物", now=now)
    assert t.samples == 30
    assert t.last is not None and t.last < 6000
    assert t.pct_rank_30d is not None and t.pct_rank_30d < 0.15, "现价接近历史低位"
    assert t.slope_7d < 0, "近 7 天应为下跌趋势"
    assert t.min_7d is not None and t.max_7d is not None and t.min_7d <= t.max_7d
    assert t.volatility >= 0
    store.close()


def test_trend_empty_and_single_sample():
    store = _store()
    t0 = store.trend("不存在")
    assert t0.samples == 0 and t0.last is None and t0.pct_rank_30d is None
    store.record_quote("单点", 1234, ts=time.time())
    t1 = store.trend("单点")
    assert t1.samples == 1 and t1.last == 1234
    assert t1.pct_rank_30d is not None
    assert t1.slope_7d == 0.0
    store.close()


def test_file_backed_store(tmpdir: str | None = None):
    """落盘库：写入后重开仍能读到（幂等/持久化）。"""
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / "prices.db"
        now = time.time()
        s1 = PriceStore(db)
        s1.record_quote("B产物", 9999, ts=now)
        s1.close()
        s2 = PriceStore(db)
        rows = s2.history("B产物", days=1, now=now + 5)
        assert len(rows) == 1 and rows[0].price == 9999
        s2.close()


def _run_all() -> int:
    tests = [(name, fn) for name, fn in sorted(globals().items())
             if name.startswith("test_") and callable(fn)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"FAIL {name}: {type(exc).__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(_run_all())
