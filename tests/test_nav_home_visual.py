# -*- coding: utf-8 -*-
"""「真的在总览页」的硬判据回归（2026-11-25 22:49 nav_fail）.

现象：兑换结束后界面停在「部门 → 医疗部门」商品页，`ensure_specops_home()`
认为已在总览（不导航）。随后 `open_facility("workbench")` 找不到「工作台」，
退化成锚点坐标盲点 → 12 次等待全落空 → `nav_fail: 无法进入设施: workbench`。

修法：判据不看状态分类器，改看**能否认出 ≥2 个设施名**；
认不出就用 `force_specops_home`（点顶栏 / 回大厅再点 / ESC 重试）硬拉回去。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.flows import GameFlows  # noqa: E402

FACS = ("技术中心", "工作台", "制药台", "防具台")


class _OCR:
    """只实现 one()：文本包含就算命中."""

    def one(self, lines, text):  # noqa: ANN001, D401
        for ln in lines or []:
            if text in getattr(ln, "text", ""):
                return ln
        return None


def _lines(*texts: str):
    return [SimpleNamespace(text=t) for t in texts]


class HomeVisualTest(unittest.TestCase):
    def _check(self, texts) -> bool:
        fake = SimpleNamespace(ocr=_OCR())
        return GameFlows.at_specops_home_visual(fake, _lines(*texts))

    def test_real_home_recognised(self):
        """真总览页：四个设施卡片都认得 → True."""
        self.assertTrue(self._check(FACS))

    def test_two_facilities_enough(self):
        """只认出 2 个也认（OCR 偶尔漏一个，不该来回折腾）."""
        self.assertTrue(self._check(("工作台", "防具台")))

    def test_department_page_rejected(self):
        """部门商品页（22:49 那次的真实界面）必须判「不在总览」."""
        page = ("战斗部门", "后勤部门", "医疗部门", "药品", "收集品",
                "简易注射器", "车载急救包", "缓释止痛片", "瓶装抗生素")
        self.assertFalse(self._check(page))

    def test_top_nav_only_is_not_home(self):
        """只有顶栏（交易行/部门/特勤处）不算总览 —— 1 个设施名都没有."""
        self.assertFalse(self._check(("开始游戏", "仓库", "部门", "交易行",
                                      "特勤处", "改枪台")))

    def test_empty_screen_rejected(self):
        self.assertFalse(self._check(()))


if __name__ == "__main__":
    unittest.main()
