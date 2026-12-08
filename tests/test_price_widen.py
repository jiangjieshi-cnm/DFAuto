"""价格上限「自动放宽」的离线测试（custom_exec.widen_cap / resolve_price_caps）.

口径（2026-12-03 用户）：低价格材料都做更高上限，别被几百块的差价卡死。
规则：目标 = max(上限 + min_margin, min(P90, 天花板))，天花板 = 上限 ×(1+max_pct%)，
向上取整到整百/整五百/整千。人工钉死的 price_cap_overrides 不参与放宽。

用法: python tests/test_price_widen.py
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import custom_exec as CE  # noqa: E402

CFG = {"custom_craft": {"price_cap_widen": {
    "enabled": True, "min_margin": 1000, "min_pct": 6, "max_pct": 15}}}


class TestWidenCap(unittest.TestCase):
    def test_small_item_gets_absolute_floor(self) -> None:
        """角磨机：3,912，波动几乎为 0 → 至少 +1,000，取整到 5,000."""
        self.assertEqual(CE.widen_cap(3912, {"p90": 4071}, CFG)[0], 5000)

    def test_p90_governs_when_inside_ceiling(self) -> None:
        """低级燃料：14,099，P90 15,412（+9.3%）→ 15,500."""
        self.assertEqual(CE.widen_cap(14099, {"p90": 15412}, CFG)[0], 15500)

    def test_ceiling_blocks_spike(self) -> None:
        """高出力粉碎钳：P90 42,685 是尖峰 → 只放到 +15% 的 36,500."""
        self.assertEqual(CE.widen_cap(31523, {"p90": 42685}, CFG)[0], 36500)

    def test_min_pct_floor_for_mid_priced(self) -> None:
        """无菌敷料包：48,885，P90 51,460 → 至少 +6% = 51,818 → 52,000."""
        self.assertEqual(CE.widen_cap(48885, {"p90": 51460}, CFG)[0], 52000)

    def test_no_p90_falls_back_to_floor(self) -> None:
        """取不到行情（静态回退）时只按 +6% / +1,000 兜底，不猜 P90."""
        self.assertEqual(CE.widen_cap(20000, {}, CFG)[0], 21500)

    def test_disabled_keeps_cap(self) -> None:
        off = {"custom_craft": {"price_cap_widen": {"enabled": False}}}
        self.assertEqual(CE.widen_cap(14099, {"p90": 15412}, off), (14099, ""))

    def test_empty_cfg_keeps_old_behaviour(self) -> None:
        """没配 price_cap_widen 的调用方（含单测）保持旧行为."""
        self.assertEqual(CE.widen_cap(14099, {"p90": 15412}, {})[0], 14099)

    def test_rounding_steps(self) -> None:
        self.assertEqual(CE._round_up(4_912), 5_000)      # <1 万 → 整百
        self.assertEqual(CE._round_up(15_149), 15_500)    # ≥1 万 → 整五百
        self.assertEqual(CE._round_up(377_100), 378_000)  # ≥10 万 → 整千


class TestResolveWithWiden(unittest.TestCase):
    def setUp(self) -> None:
        self._orig = CE.windows.dynamic_price_cap_for

    def tearDown(self) -> None:
        CE.windows.dynamic_price_cap_for = self._orig

    def test_dynamic_cap_is_widened(self) -> None:
        CE.windows.dynamic_price_cap_for = lambda name: (12823, {"p90": 13025})
        self.assertEqual(CE.resolve_price_caps(["电子干扰器"], CFG)["电子干扰器"], 14000)

    def test_override_wins_and_is_not_widened(self) -> None:
        """人工钉死的值原样生效（用户口径优先于自动放宽）."""
        CE.windows.dynamic_price_cap_for = lambda name: (12823, {"p90": 13025})
        cfg = {"custom_craft": dict(CFG["custom_craft"],
                                   price_cap_overrides={"电子干扰器": 13500})}
        self.assertEqual(CE.resolve_price_caps(["电子干扰器"], cfg)["电子干扰器"], 13500)

    def test_relax_applies_on_top_of_widened(self) -> None:
        CE.windows.dynamic_price_cap_for = lambda name: (10000, {"p90": 11000})
        got = CE.resolve_price_caps(["x"], CFG, relax_pct=5)["x"]
        self.assertEqual(got, 11550)  # 11,000 × 1.05

    def test_uncapped_still_zero(self) -> None:
        CE.windows.dynamic_price_cap_for = lambda name: (None, {"note": "no data"})
        self.assertEqual(CE.resolve_price_caps(["y"], CFG)["y"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
