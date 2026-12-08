# -*- coding: utf-8 -*-
"""货币余额 M0/M1 核验 + 挂单卡片识别 + 交易记录出售核验的纯函数测试.

背景（2026-11-19 用户口径）：
* 右上角游戏币缩略值 ``183M``，悬停/点击弹出精确到元的详细额度；数额 >1,000,000
  的是游戏币，另一个是三角券。买入前 M0、买后 M1，差值作为买入核验标准之一。
* 挂单成功卡片（图4）：倒计时 ``23:59:xx`` 与「查看」「下架」同时存在。
"""
from __future__ import annotations

import unittest

from dfauto.money import (buy_balance_ok, classify_currency, has_countdown,
                          parse_amount)


class CurrencyParseTest(unittest.TestCase):
    def test_m_and_k_units(self):
        cases = {
            "183M": 183_000_000,
            "183.5M": 183_500_000,
            "342K": 342_000,
            "2w": 20_000,
            "1.5亿": 150_000_000,
        }
        for text, want in cases.items():
            with self.subTest(text=text):
                self.assertEqual(parse_amount(text), want)

    def test_classify_game_coin_vs_coupon(self):
        self.assertEqual(
            classify_currency([183_000_000, 342]),
            {"game_coin": 183_000_000, "coupon": 342})
        self.assertEqual(
            classify_currency([342]),
            {"game_coin": None, "coupon": 342})
        self.assertEqual(
            classify_currency([53_000_000, 1_230_000]),
            {"game_coin": 53_000_000, "coupon": 1_230_000})

    def test_coupon_only_below_threshold_is_not_game_coin(self):
        # 两个都 < 100 万：没有游戏币（防御：别把 342 当游戏币）
        got = classify_currency([342, 200])
        self.assertIsNone(got["game_coin"])


class BalanceMatchTest(unittest.TestCase):
    def test_exact_and_with_fee(self):
        self.assertTrue(buy_balance_ok(183_000_000, 182_995_800, 4200, fee_rate=0.0))
        self.assertTrue(buy_balance_ok(183_000_000, 182_995_400, 4200, fee_rate=0.13))

    def test_no_spend_or_mismatch(self):
        self.assertFalse(buy_balance_ok(183_000_000, 182_990_000, 4200))
        self.assertFalse(buy_balance_ok(183_000_000, 183_000_000, 4200))
        self.assertFalse(buy_balance_ok(183_000_000, 183_001_000, 4200))

    def test_insufficient_info_returns_none(self):
        self.assertIsNone(buy_balance_ok(None, 182_995_800, 4200))
        self.assertIsNone(buy_balance_ok(183_000_000, None, 4200))
        self.assertIsNone(buy_balance_ok(183_000_000, 182_995_800, 0))


class ListingCardTest(unittest.TestCase):
    def test_countdown_detected(self):
        self.assertTrue(has_countdown("23:59:58 查看 下架"))
        self.assertTrue(has_countdown("00:00:09"))
        self.assertTrue(has_countdown("1:23:45"))

    def test_no_countdown(self):
        self.assertFalse(has_countdown("查看 下架"))
        self.assertFalse(has_countdown(""))
        self.assertFalse(has_countdown(None))
        # 价格里的点不是倒计时
        self.assertFalse(has_countdown("400,930"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
