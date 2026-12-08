# -*- coding: utf-8 -*-
"""材料栏「持有/需要」数字式解析的回归测试.

触发：2026-11-23 01:00 用户贴出实机截图——配方详情下方材料栏只有**图标 + 分数**
（``2/1 0/1 4/2 0/1``），没有材料名文字、也没有「持有」两个字。原来只按
"名字 + 持有 N 同一行"解析，在这种界面上必然读不到，等于实读功能形同虚设。

语义（截图核对）：``N/M`` 中 **N=持有、M=需要**（``0/1``=完全没有，``2/1``=多 1 个）。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.flows import parse_material_fractions as P  # noqa: E402

# 截图里的真实一行（4 个材料槽）
SHOT = [(340.0, 520.0, "2/1"), (390.0, 521.0, "0/1"),
        (440.0, 519.0, "4/2"), (490.0, 520.0, "0/1")]
NAMES = ["尼龙布", "弹簧", "铝合金", "螺丝"]


class MaterialFractionTest(unittest.TestCase):
    def test_maps_left_to_right(self):
        self.assertEqual(P(SHOT, NAMES), {"尼龙布": 2, "弹簧": 0, "铝合金": 4, "螺丝": 0})

    def test_first_number_is_held(self):
        """不能把 M（需要）当持有：那会少买材料、制造直接卡住."""
        got = P([(100.0, 10.0, "0/1")], ["某料"], [1])
        self.assertEqual(got["某料"], 0)

    def test_count_mismatch_gives_up(self):
        # 界面只有 3 个槽，配方有 4 种材料 → 布局不是我们以为的那个，放弃
        self.assertEqual(P(SHOT[:3], NAMES), {})

    def test_need_column_mismatch_gives_up(self):
        self.assertEqual(P(SHOT, NAMES, [1, 1, 3, 1]), {})

    def test_need_column_match_passes(self):
        self.assertEqual(P(SHOT, NAMES, [1, 1, 2, 1])["铝合金"], 4)

    def test_other_rows_ignored(self):
        """杂行（顶部余额、计时器）里的分数不能混进材料栏."""
        toks = [(900.0, 30.0, "198M"), (820.0, 540.0, "07:00:00")] + SHOT
        got = P(toks, NAMES, [1, 1, 2, 1])
        self.assertEqual(len(got), 4)

    def test_no_fraction_returns_empty(self):
        self.assertEqual(P([(1.0, 1.0, "持有 2")], ["某料"]), {})

    def test_empty_names(self):
        self.assertEqual(P(SHOT, []), {})


if __name__ == "__main__":
    unittest.main()
