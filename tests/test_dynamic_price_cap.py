# -*- coding: utf-8 -*-
"""动态买入价格上限（自定义决策层，2026-11-22 用户定义）.

算法：每天取最低价时刻 T，令 a=价(T-1)、b=价(T+1)，c_i=(a+b)/2；
上限 = 3 天 c_i 的平均。低价格窗口判定不变。
"""
from __future__ import annotations

import unittest

from dfauto.windows import dynamic_price_cap


def _series(day_prices: dict[str, dict[int, float]]):
    labels, values = [], []
    for day, hp in day_prices.items():
        for h in range(24):
            labels.append(f"{day} {h:02d}时")
            values.append(hp.get(h, 300))
    return labels, values


class DynamicPriceCapTest(unittest.TestCase):
    def test_known_example(self):
        """每天 2 点最低=50，1点=100/3点=200 → c=150，3天上限=150."""
        hp = {0: 300, 1: 100, 2: 50, 3: 200, 4: 400}
        labels, values = _series({f"2026-01-0{i}": hp for i in (1, 2, 3)})
        cap, detail = dynamic_price_cap(labels, values)
        self.assertEqual(cap, 150)
        for d in detail["days"].values():
            self.assertEqual(d["lowest_hour"], 2)
            self.assertEqual(d["a"], 100)
            self.assertEqual(d["b"], 200)
            self.assertEqual(d["c"], 150)

    def test_three_days_averaged(self):
        """3 天 c 不同 → 取平均."""
        hp1 = {0: 300, 1: 100, 2: 50, 3: 200}     # c=150
        hp2 = {0: 300, 1: 200, 2: 50, 3: 400}     # c=300
        hp3 = {0: 300, 1: 100, 2: 50, 3: 300}     # c=200
        labels, values = _series({"2026-01-01": hp1, "2026-01-02": hp2,
                                  "2026-01-03": hp3})
        cap, _ = dynamic_price_cap(labels, values)
        self.assertEqual(cap, round((150 + 300 + 200) / 3))

    def test_boundary_hour_uses_available_side(self):
        """最低价在 0 点（无 T-1）→ a 退化为 T 自身价格."""
        hp = {0: 10, 1: 100, 2: 200}
        labels, values = _series({f"2026-01-0{i}": hp for i in (1, 2)})
        cap, detail = dynamic_price_cap(labels, values)
        d = list(detail["days"].values())[0]
        self.assertEqual(d["lowest_hour"], 0)
        self.assertEqual(d["a"], 10)   # T-1 不存在 → 用 T
        self.assertEqual(d["b"], 100)
        self.assertEqual(cap, 55)      # (10+100)/2

    def test_insufficient_days_returns_none(self):
        """不足 2 天返回 None，让调用方兜底而不猜测."""
        hp = {0: 300, 1: 100, 2: 50, 3: 200}
        labels, values = _series({"2026-01-01": hp})
        cap, detail = dynamic_price_cap(labels, values)
        self.assertIsNone(cap)
        self.assertIn("不足", detail["note"])

    def test_invalid_values_skipped(self):
        """非数字/负数/空日期被跳过."""
        labels = ["2026-01-01 01时", "2026-01-01 02时", "bad 03时", "2026-01-01 04时"]
        values = [100, 50, 200, -5]
        # 只有 1 天有效 → None
        cap, detail = dynamic_price_cap(labels, values)
        self.assertIsNone(cap)
        self.assertEqual(len(detail["days"]), 1)


if __name__ == "__main__":
    unittest.main()
