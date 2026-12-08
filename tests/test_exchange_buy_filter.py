"""兑换料进买入清单的过滤测试（loop_plan._exchange_material_gap）.

口径（2026-12-02 / 2026-12-04 用户）：机械工蜂模型及其料「海盗金币 / 高级咖啡豆」
**不可加入买入清单**，只负责兑换。2026-12-04 01:16 实跑发现 loop_plan 这条路径
漏了 buyable 过滤，每轮都生成买入单，还模糊匹配买到了「亮闪闪的海盗金币」。

用法: python tests/test_exchange_buy_filter.py
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import loop_plan as LP  # noqa: E402


class _Ledger:
    def __init__(self, have: dict[str, int] | None = None) -> None:
        self._have = dict(have or {})

    def material(self, name: str) -> int:
        return int(self._have.get(name, 0))


class TestExchangeBuyFilter(unittest.TestCase):
    def test_untradeable_materials_excluded(self) -> None:
        """机械工蜂（海盗金币 + 高级咖啡豆）一个买入单都不该生成."""
        gap = LP._exchange_material_gap([{"item": "机械工蜂模型", "groups": 2}],
                                        _Ledger())
        self.assertEqual(gap, [])

    def test_untradeable_excluded_even_if_missing(self) -> None:
        """仓库里 0 个也不能进清单（买不到，只会白跑交易行）."""
        gap = LP._exchange_material_gap([{"item": "机械工蜂模型", "groups": 1}],
                                        _Ledger({"海盗金币": 0, "高级咖啡豆": 0}))
        self.assertEqual(gap, [])

    def test_tradeable_materials_still_ordered(self) -> None:
        """可买料（挂耳咖啡 / 海盗弯刀）照旧按缺口下单."""
        gap = LP._exchange_material_gap([{"item": "高级燃料", "groups": 1}],
                                        _Ledger({"盒装挂耳咖啡": 1, "海盗弯刀": 0}))
        names = {g["name"]: g["qty"] for g in gap}
        self.assertEqual(names, {"海盗弯刀": 1})

    def test_mixed_batch_only_tradeable(self) -> None:
        gap = LP._exchange_material_gap(
            [{"item": "机械工蜂模型", "groups": 1}, {"item": "高级燃料", "groups": 1}],
            _Ledger())
        names = sorted(g["name"] for g in gap)
        self.assertEqual(names, sorted(["盒装挂耳咖啡", "海盗弯刀"]))


class TestNeverBuyGuard(unittest.TestCase):
    """最后一道闸：即使上游把黑名单物品塞进 params.buy，也必须被剔除."""

    def test_strip_removes_banned(self) -> None:
        entries = [{"action": "craft",
                    "params": {"buy": [{"name": "海盗金币", "qty": 1},
                                       {"name": "可编程处理器", "qty": 2}]},
                    "note": "后勤 开工 钛合金"}]
        dropped = LP.strip_never_buy(entries, {})
        self.assertEqual(dropped, ["海盗金币"])
        self.assertEqual([g["name"] for g in entries[0]["params"]["buy"]],
                         ["可编程处理器"])

    def test_strip_all_leaves_empty_and_marks_note(self) -> None:
        entries = [{"action": "exchange",
                    "params": {"buy": [{"name": "高级咖啡豆", "qty": 2}]},
                    "note": "兑换 机械工蜂模型×1组"}]
        LP.strip_never_buy(entries, {})
        self.assertEqual(entries[0]["params"]["buy"], [])
        self.assertIn("不可买", entries[0]["note"])

    def test_config_extends_blacklist(self) -> None:
        cfg = {"buy": {"never_buy": ["某新料"]}}
        self.assertIn("某新料", LP._never_buy(cfg))
        self.assertIn("海盗金币", LP._never_buy(cfg))
        entries = [{"action": "craft",
                    "params": {"buy": [{"name": "某新料", "qty": 1}]}, "note": ""}]
        self.assertEqual(LP.strip_never_buy(entries, cfg), ["某新料"])

    def test_executor_refuses_banned_buy(self) -> None:
        """custom_exec 生成 buy_list 时再拦一遍（旧计划落盘也挡得住）."""
        from dfauto import custom_exec as CE

        logs: list[str] = []
        plan = {"buy": [{"name": "海盗金币", "qty": 1}], "exchange": [], "craft": []}
        out = CE.build_supervisor_plan(plan, {}, candidates={}, log=logs.append)
        self.assertEqual(out["buy_list"], [])
        self.assertTrue(any("拒绝下买单" in s for s in logs), logs)


if __name__ == "__main__":
    unittest.main(verbosity=2)
