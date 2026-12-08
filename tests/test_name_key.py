# -*- coding: utf-8 -*-
"""物品名归一化回归测试：修「纯中文名 key 为空串」导致主售卖链恒 False 的 bug.

2026-11-22：旧 _name_key 只留 [0-9a-z]，精英防弹背心/战地医疗箱等中文目标
归一化成空串 → _name_exact 恒 False → market_find_item_by_form 逐格核对永远
认不出中文物品；_market_sell_form_title 的 len(key)>=4 也把中文标题整行丢掉。
修复后 key 保留 CJK 汉字，本文件锁住行为，尤其守住「弹药型号不误命中」红线。
"""
from __future__ import annotations

import unittest

from dfauto.flows import _name_exact, _name_key


class NameKeyTest(unittest.TestCase):
    # ---- 归一化键本身 ----
    def test_ammo_ocr_variants_collapse(self):
        """OCR 吃掉点与空格后，弹药名仍归一到同一 key."""
        self.assertEqual(_name_key(".300 BLK TTV"), "300blkttv")
        self.assertEqual(_name_key("300BLKTTV"), "300blkttv")
        self.assertEqual(_name_key("4.6x30 mm"), "46x30mm")

    def test_chinese_name_keeps_han(self):
        """中文名不再被清空（bug 核心）."""
        self.assertEqual(_name_key("精英防弹背心"), "精英防弹背心")
        self.assertEqual(_name_key("战地医疗箱"), "战地医疗箱")

    def test_new_status_suffix_stripped(self):
        """（全新）状态后缀不影响 key，中文/英文包裹都剔掉."""
        self.assertEqual(_name_key("精英防弹背心（全新）"), "精英防弹背心")
        self.assertEqual(_name_key("精英防弹背心(全新)"), "精英防弹背心")

    def test_symbol_only_is_empty(self):
        """纯符号/空白归一后仍为空串，守门有效."""
        self.assertEqual(_name_key("...   ()"), "")
        self.assertEqual(_name_key(None), "")

    # ---- 精确比对 ----
    def test_chinese_exact_matches(self):
        """中文目标名精确/带后缀/带空格都能命中."""
        self.assertTrue(_name_exact("精英防弹背心", "精英防弹背心"))
        self.assertTrue(_name_exact("精英防弹背心（全新）", "精英防弹背心"))
        self.assertTrue(_name_exact("战地医疗箱", "战地医疗箱"))
        self.assertTrue(_name_exact("战 地 医疗箱", "战地医疗箱"))

    def test_ammo_exact_matches(self):
        """弹药 OCR 变体命中."""
        self.assertTrue(_name_exact("300BLKTTV", ".300 BLK TTV"))
        self.assertTrue(_name_exact(".300 BLK TTV（全新）", ".300 BLK TTV"))

    def test_empty_never_matches(self):
        """任一侧 key 为空 → 恒 False，杜绝空串互吞."""
        self.assertFalse(_name_exact("", "精英防弹背心"))
        self.assertFalse(_name_exact("...", "战地医疗箱"))
        self.assertFalse(_name_exact(None, None))

    def test_distinct_items_do_not_match(self):
        """不同物品互不命中."""
        self.assertFalse(_name_exact("精英防弹背心", "战地医疗箱"))
        self.assertFalse(_name_exact("300BLKTTV", "战地医疗箱"))

    # ---- 安全红线：卖错型号 = 直接亏钱 ----
    def test_ttv_tactx_tiv_never_cross_match(self):
        """.300 BLK 三型号 TTV / TAC-TX / TIV 两两绝不命中."""
        names = [".300 BLK TTV", ".300 BLK TAC-TX", ".300 BLK TIV"]
        for i, a in enumerate(names):
            for j, b in enumerate(names):
                if i != j:
                    self.assertFalse(
                        _name_exact(a, b),
                        f"危险：{a!r} 与 {b!r} 被判为同一型号",
                    )

    def test_slack_allows_ocr_extra_chars_only(self):
        """前缀 + <=slack 个多余字符才命中，超出 slack 不命中."""
        self.assertTrue(_name_exact("5.45x39mm BT", "5.45x39mm", slack=6))
        self.assertFalse(_name_exact("5.45x39mm BT ULTRA LONG", "5.45x39mm", slack=6))


if __name__ == "__main__":
    unittest.main()
