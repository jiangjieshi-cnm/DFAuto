"""交易行商品卡「同名判定」的离线测试（flows._market_card_ok）.

背景（2026-12-04）：买「海盗金币」时模糊匹配（阈值 0.55）命中了
「亮闪闪的海盗金币」，58,234 一枚照买——两者是不同物品。判据收紧为
`_name_exact`（相等，或一个只比另一个多 ≤6 字符的前缀）或相似度 ≥ 0.85。

用法: python tests/test_market_card_match.py
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.flows import _market_card_ok  # noqa: E402


class TestMarketCardMatch(unittest.TestCase):
    def test_exact_ok(self) -> None:
        for name in ("低级燃料", "钛合金", "高精数显卡尺", "无菌敷料包"):
            self.assertTrue(_market_card_ok(name, name), name)

    def test_longer_name_with_prefix_is_rejected(self) -> None:
        """核心回归：不同物品（目标名是它的后缀）不能因为相似度放行."""
        self.assertFalse(_market_card_ok("海盗金币", "亮闪闪的海盗金币"))
        self.assertFalse(_market_card_ok("处理器", "可编程处理器"))
        self.assertFalse(_market_card_ok("燃料", "高级燃料"))

    def test_decoration_suffix_ok(self) -> None:
        self.assertTrue(_market_card_ok("精英防弹背心", "精英防弹背心（全新）"))
        self.assertTrue(_market_card_ok("无菌敷料包", "无菌敷料包（绑定）"))
        self.assertTrue(_market_card_ok("钛合金", "钛合金 x4"))

    def test_ocr_truncation_ok(self) -> None:
        """UI 把长名字截断成干净前缀时要认出来（出售页靠它定位）. """
        self.assertTrue(_market_card_ok(".300 BLK TTV", ".300 BLK"))
        self.assertTrue(_market_card_ok("TAC-TX", "TAC-"))

    def test_close_ocr_typo_ok(self) -> None:
        """中间掉/错一个字仍然过（相似度 ≥ 0.85）."""
        self.assertTrue(_market_card_ok("高精数显卡尺", "高精数显尺"))

    def test_empty_rejected(self) -> None:
        self.assertFalse(_market_card_ok("", "钛合金"))
        self.assertFalse(_market_card_ok("钛合金", ""))


if __name__ == "__main__":
    unittest.main(verbosity=2)
