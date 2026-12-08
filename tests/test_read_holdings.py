# -*- coding: utf-8 -*-
"""持有量解析的离线测试：只验"什么该认、什么必须不认".

这条链最容易出错的地方不是 OCR，而是**把"需要量"当成"持有量"**——一旦认错，
计划就会少买材料，开工时被 blocked。所以只认两种可验证写法：
行内有关键词「持有」，或分数形式 ``需要/持有``。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.flows import GameFlows  # noqa: E402


class TestHoldFromRow(unittest.TestCase):
    def test_keyword_hold(self) -> None:
        self.assertEqual(GameFlows._hold_from_row("原木木板 持有 12"), 12)

    def test_keyword_hold_with_comma(self) -> None:
        self.assertEqual(GameFlows._hold_from_row("高级燃料 持有 1,024"), 1024)

    def test_keyword_hold_zero(self) -> None:
        self.assertEqual(GameFlows._hold_from_row("原木木板 持有 0"), 0)

    def test_fraction_takes_second(self) -> None:
        """``2/12`` = 需要 2、持有 12，取后面那个."""
        self.assertEqual(GameFlows._hold_from_row("原木木板 2/12"), 12)

    def test_single_number_is_requirement_not_hold(self) -> None:
        """只有一个数字时不知道是需求还是持有 → 必须返回 None（不填）."""
        self.assertIsNone(GameFlows._hold_from_row("原木木板 2"))
        self.assertIsNone(GameFlows._hold_from_row("钛合金 11"))

    def test_empty_and_noise(self) -> None:
        self.assertIsNone(GameFlows._hold_from_row(""))
        self.assertIsNone(GameFlows._hold_from_row("材料"))
        self.assertIsNone(GameFlows._hold_from_row("制造"))

    def test_hold_keyword_wins_over_requirement(self) -> None:
        """同时出现需求与「持有」时，以关键词后面的数字为准."""
        self.assertEqual(GameFlows._hold_from_row("需要 3 持有 7"), 7)


if __name__ == "__main__":
    unittest.main(verbosity=2)
