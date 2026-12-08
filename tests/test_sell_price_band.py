# -*- coding: utf-8 -*-
"""挂单定价：唯一基准 = 首次点进表单读到的「在售最低价」.

实机事实（2026-11-18 上架表单截图）：
    在售最低价 184,176   ← 游戏真正接受的可售价（预期收入 159,882 随它刷新）
    参考价格   165,482   ← 行情参考，大涨潮时反而下降，不能用来定价
旧实现按参考价×1.05 = 173,756 封顶，把合法价 184,176 压到游戏不认的档位，
点「上架」被打回 8,406。现在只认最低价快照。
"""
from __future__ import annotations

import unittest

from dfauto.flows import sell_price_band
from dfauto.money import suspect


class SellPriceBandTest(unittest.TestCase):
    def test_base_is_lowest_price(self):
        """挂单价 = 在售最低价，且区间收敛到这一个点."""
        floor, cap, base, note = sell_price_band(184176)
        self.assertEqual((floor, cap, base), (184176, 184176, 184176))
        self.assertEqual(note, "")

    def test_reference_price_does_not_lower_it(self):
        """参考价 165,482 不该把 184,176 压成 173,756（旧 bug）."""
        floor, cap, base, _ = sell_price_band(184176)
        self.assertEqual(base, 184176)
        self.assertNotEqual(cap, int(165482 * 1.05))

    def test_business_floor_above_base_means_skip(self):
        """医疗箱要 20 万，而在售最低价只有 184,176 → 不该挂."""
        floor, cap, base, _ = sell_price_band(184176, min_unit_price=200000)
        self.assertEqual(base, 184176)
        self.assertEqual(floor, 200000)
        self.assertGreater(floor, cap)

    def test_business_floor_below_base_is_ignored(self):
        floor, cap, base, _ = sell_price_band(300000, min_unit_price=200000)
        self.assertEqual((floor, cap, base), (300000, 300000, 300000))

    def test_missing_base(self):
        self.assertEqual(sell_price_band(None), (0, 0, 0, ""))
        self.assertEqual(sell_price_band(0), (0, 0, 0, ""))


class MisreadGuardTest(unittest.TestCase):
    """最低价被读成 184 时，与参考价 165,482 的量级差会拦住挂单."""

    def test_lowest_misread_is_caught(self):
        self.assertTrue(suspect(184, 165482))

    def test_real_gap_is_not_caught(self):
        self.assertFalse(suspect(184176, 165482))     # 差 11%，正常
        self.assertFalse(suspect(184176, 187011))     # 差 1.5%，正常


if __name__ == "__main__":
    unittest.main()
