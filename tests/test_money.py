# -*- coding: utf-8 -*-
"""金额识别纠错：千分位逗号 / OCR 误读成点或空格 / 万单位 / 同屏量级交叉校验.

背景（2026-11-18 实机事故）：交易行金额是 ``184,176``，OCR 读成 ``184.176``，
按小数解析得到 184（少 1000 倍），价格带全部失真，最终以 8,406 挂出、少收约 15.6 万。
"""
from __future__ import annotations

import unittest

from dfauto.money import parse_amount, reconcile, suspect


class ParseAmountTest(unittest.TestCase):
    def test_thousands_separators(self):
        cases = {
            "184,176": 184176,
            "184.176": 184176,
            "184 176": 184176,
            "184'176": 184176,
            "184·176": 184176,
            "184，176": 184176,
            "437,953": 437953,
            "437.953": 437953,
            "1,234,567": 1234567,
            "1.234.567": 1234567,
            "8,406": 8406,
            "8.406": 8406,
        }
        for text, want in cases.items():
            with self.subTest(text=text):
                self.assertEqual(parse_amount(text), want)

    def test_lines_with_prefix(self):
        self.assertEqual(parse_amount("参考价格 184,176"), 184176)
        self.assertEqual(parse_amount("在售最低价184.176"), 184176)
        self.assertEqual(parse_amount("平均单价：4,200"), 4200)
        self.assertEqual(parse_amount("总价：4.200"), 4200)

    def test_units(self):
        self.assertEqual(parse_amount("18.4万"), 184000)
        self.assertEqual(parse_amount("1.2万"), 12000)
        self.assertEqual(parse_amount("3w"), 30000)
        self.assertEqual(parse_amount("1.5亿"), 150000000)

    def test_real_decimals_take_int_part(self):
        self.assertEqual(parse_amount("0.6"), 0)
        self.assertEqual(parse_amount("12.75"), 12)

    def test_never_reads_184_dot_176_as_184(self):
        self.assertEqual(parse_amount("184.176"), 184176)
        self.assertNotEqual(parse_amount("184.176"), 184)

    def test_empty(self):
        self.assertIsNone(parse_amount(None))
        self.assertIsNone(parse_amount(""))
        self.assertIsNone(parse_amount("无"))
        self.assertEqual(parse_amount("无", default=0), 0)


class ReconcileTest(unittest.TestCase):
    def test_fix_magnitude_gap(self):
        a, b, note = reconcile(184, 184176)
        self.assertEqual((a, b), (184176, 184176))
        self.assertTrue(note)

        a, b, note = reconcile(184176, 8406)
        self.assertEqual((a, b), (184176, 184176))
        self.assertTrue(note)

    def test_normal_prices_untouched(self):
        a, b, note = reconcile(184176, 176000)
        self.assertEqual((a, b), (184176, 176000))
        self.assertEqual(note, "")

    def test_missing_side(self):
        self.assertEqual(reconcile(None, 184176), (None, 184176, ""))
        self.assertEqual(reconcile(184176, None), (184176, None, ""))
        self.assertEqual(reconcile(0, 184176), (0, 184176, ""))


class SuspectTest(unittest.TestCase):
    def test_ref_read_1000x_too_small(self):
        self.assertTrue(suspect(184, 173756))
        self.assertTrue(suspect(184176, 200))

    def test_same_magnitude_ok(self):
        self.assertFalse(suspect(184176, 190000))
        self.assertFalse(suspect(184176, 60000))

    def test_missing(self):
        self.assertFalse(suspect(None, 173756))
        self.assertFalse(suspect(184176, 0))


if __name__ == "__main__":
    unittest.main()
