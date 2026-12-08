# -*- coding: utf-8 -*-
"""出售价格闸口与输入清洗测试.

回归的是两起实机事故：
  * 2026-11-18 19:xx 挂单价被游戏重置成 8,406（参考价 184,176 的 4.6%）后仍被提交
  * 2026-11-18 23:30 输入框被敲成 ``.69xx``，游戏按小数解析跳到 227，
    20 发 .300 BLK TTV 以 227/发 成交（应约 6,947/发）
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from dfauto.flows import SELL_PRICE_COLLAPSE, check_sell_price, sell_price_band
from dfauto.money import (is_clean_price, parse_amount, price_text_is_dirty,
                          sanitize_price, suspect)


class SanitizePriceTest(unittest.TestCase):
    def test_strips_everything_but_digits(self):
        self.assertEqual(sanitize_price(".6947"), "6947")
        self.assertEqual(sanitize_price("6,947"), "6947")
        self.assertEqual(sanitize_price(" 6947 "), "6947")
        self.assertEqual(sanitize_price("6947.0"), "69470")   # 小数尾巴也被吃掉
        self.assertEqual(sanitize_price(".69xx"), "69")
        self.assertEqual(sanitize_price(None), "")

    def test_clean_price(self):
        self.assertTrue(is_clean_price("6947"))
        self.assertTrue(is_clean_price("187011"))
        self.assertFalse(is_clean_price(""))
        self.assertFalse(is_clean_price(".6947"))
        self.assertFalse(is_clean_price("06947"))    # 前导零：可能是被截断的金额
        self.assertFalse(is_clean_price("6947.0"))
        self.assertFalse(is_clean_price("0" * 13))


class DirtyPriceTextTest(unittest.TestCase):
    def test_leading_dot_is_dirty(self):
        # 227 事故的直接成因
        self.assertTrue(price_text_is_dirty(".6947"))
        self.assertTrue(price_text_is_dirty(".69"))
        self.assertTrue(price_text_is_dirty(",6947"))

    def test_letters_are_dirty(self):
        self.assertTrue(price_text_is_dirty(".69xx"))
        self.assertTrue(price_text_is_dirty("6O00"))
        self.assertTrue(price_text_is_dirty("6947元"))

    def test_real_decimal_is_dirty(self):
        self.assertTrue(price_text_is_dirty("6.9"))
        self.assertTrue(price_text_is_dirty("6947.5"))

    def test_thousands_grouping_is_fine(self):
        self.assertFalse(price_text_is_dirty("184,176"))
        self.assertFalse(price_text_is_dirty("184.176"))   # OCR 把逗号读成点
        self.assertFalse(price_text_is_dirty("6947"))
        self.assertFalse(price_text_is_dirty("6,947"))

    def test_parse_still_recovers_leading_dot(self):
        # 这就是为什么闸口不能只看解析值：".6947" 会被解析成 6947，"看起来没问题"
        self.assertEqual(parse_amount(".6947"), 6947)


class CheckSellPriceTest(unittest.TestCase):
    def test_default_price_ok(self):
        ok, why = check_sell_price(6947, base=6947, ref=4679, allow_above_ref=True)
        self.assertTrue(ok, why)

    def test_collapsed_to_227_rejected(self):
        ok, why = check_sell_price(227, base=6947, ref=4679, allow_above_ref=True)
        self.assertFalse(ok)
        self.assertEqual(why, "price_collapsed")

    def test_collapsed_8406_rejected(self):
        ok, why = check_sell_price(8406, base=184176, ref=165482, allow_above_ref=True)
        self.assertFalse(ok)
        self.assertEqual(why, "price_collapsed")

    def test_collapse_threshold_is_55_percent(self):
        base = 100000
        edge = int(base * SELL_PRICE_COLLAPSE)
        self.assertTrue(check_sell_price(edge, base=base)[0])
        self.assertFalse(check_sell_price(edge - 1, base=base)[0])

    def test_min_unit_price_rejected(self):
        ok, why = check_sell_price(187011, base=187011, min_unit_price=200000)
        self.assertFalse(ok)
        self.assertEqual(why, "price_below_min")

    def test_unreadable(self):
        for v in (None, 0, -1):
            ok, why = check_sell_price(v, base=6947)
            self.assertFalse(ok)
            self.assertEqual(why, "price_unreadable")

    def test_above_ref_only_for_manual_input(self):
        # 在售最低价 6,947 高于参考价 4,679：作为"游戏默认价"合法，
        # 但如果是程序自己填的价就会被重置，必须拒。
        ok, _ = check_sell_price(6947, base=6947, ref=4679, allow_above_ref=True)
        self.assertTrue(ok)
        ok, why = check_sell_price(6947, base=6947, ref=4679, allow_above_ref=False)
        self.assertFalse(ok)
        self.assertEqual(why, "price_above_ref")

    def test_suspect_magnitude(self):
        self.assertTrue(suspect(184, 173756))
        self.assertFalse(suspect(184176, 190000))


class PriceBandTest(unittest.TestCase):
    def test_base_is_lowest_and_floor_can_exceed(self):
        floor, cap, base, _ = sell_price_band(184176, 0)
        self.assertEqual((floor, cap, base), (184176, 184176, 184176))
        floor, cap, base, _ = sell_price_band(184176, 200000)
        self.assertEqual((floor, base), (200000, 184176))
        self.assertGreater(floor, cap)      # 行情不满足业务下限 → 调用方应放弃

    def test_no_base(self):
        self.assertEqual(sell_price_band(None)[:3], (0, 0, 0))


if __name__ == "__main__":
    unittest.main(verbosity=2)
