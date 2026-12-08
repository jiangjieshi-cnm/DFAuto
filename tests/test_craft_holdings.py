"""开工前"实读持有量→重算缺口"的纯逻辑测试.

用户 2026-11-23 的原话："你如何知道我的道具持有量？有做过界面识别吗"。
这里锁住的是：只买真正缺的；界面读不到时不冒充知道（返回空，由调用方退回推演）。
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from dfauto import resident as CL  # noqa: E402


class GapWithHoldings(unittest.TestCase):
    def test_nothing_held_buys_three_times_need(self):
        """3 倍备料：需要 1 → 买 3；兑换品不进买入清单（只能换、买不到）."""
        gaps = CL._gap_with_holdings(".300 BLK TTV", 1, {})
        self.assertEqual({g["name"]: g["qty"] for g in gaps}, {"航天冷却剂": 3})

    def test_enough_held_buys_nothing(self):
        gaps = CL._gap_with_holdings(
            ".300 BLK TTV", 1, {"高级燃料": 9, "航天冷却剂": 9})
        self.assertEqual(gaps, [])

    def test_hold_partially_covers_three_times_need(self):
        """持有 1、3n=3 → 只补 2."""
        gaps = CL._gap_with_holdings(".300 BLK TTV", 1, {"航天冷却剂": 1})
        self.assertEqual({g["name"]: g["qty"] for g in gaps}, {"航天冷却剂": 2})

    def test_exchange_items_never_bought(self):
        """钛合金是兑换品：持有 0 也不买，交给 exchange 步骤."""
        gaps = CL._gap_with_holdings(
            "精英防弹背心（全新）", 1,
            {"钛合金": 0, "原木木板": 9, "高出力粉碎钳": 3})
        self.assertNotIn("钛合金", {g["name"] for g in gaps})

    def test_qty_multiplies_need(self):
        gaps = CL._gap_with_holdings(
            "战地医疗箱", 2, {"无菌敷料包": 1, "听诊器": 5, "纯净水": 5})
        # 无菌敷料包 2/批 × 2 批 = 4，3n = 12，已有 1 → 买 11；
        # 听诊器/纯净水各 1/批 → 3n = 6，已有 5 → 各买 1
        self.assertEqual({g["name"]: g["qty"] for g in gaps},
                         {"无菌敷料包": 11, "听诊器": 1, "纯净水": 1})

    def test_reserve_mult_one_is_legacy(self):
        """reserve_mult=1 → 旧口径（只备这一批）."""
        gaps = CL._gap_with_holdings(".300 BLK TTV", 1, {}, reserve_mult=1)
        self.assertEqual({g["name"]: g["qty"] for g in gaps}, {"航天冷却剂": 1})

    def test_unknown_item_returns_empty(self):
        self.assertEqual(CL._gap_with_holdings("不存在的物品", 1, {}), [])

    def test_recipe_lookup(self):
        cand = CL._recipe_of("工作台", ".300 BLK TTV")
        self.assertIsNotNone(cand)
        self.assertGreater(cand.craft_seconds, 0)
        self.assertIsNone(CL._recipe_of("制药台", ".300 BLK TTV"))

    def test_read_holdings_accepts_english_facility(self):
        """_craft_batch 传的是 workbench，配方表用中文键——必须自己转。"""
        seen = []

        class FakeFlows:
            def read_recipe_materials(self, output, facility=None, names=None,
                                      expect_counts=None, **kw):
                seen.append((output, facility, list(names or []),
                             list(expect_counts or [])))
                self.kw = kw
                return {"高级燃料": 2}

        class FakeCtx:
            def ensure_flows(self):
                return FakeFlows()

        got = CL._read_holdings(FakeCtx(), "workbench", ".300 BLK TTV")
        self.assertEqual(got, {"高级燃料": 2})
        self.assertEqual(len(seen), 1)
        out, fac, names, counts = seen[0]
        self.assertEqual(out, ".300 BLK TTV")
        self.assertEqual(fac, "workbench")
        self.assertEqual(sorted(names), ["航天冷却剂", "高级燃料"])
        # 数字式解析要核对"需要量"列，所以单次需求量必须一起传下去
        self.assertEqual(len(counts), len(names))
        self.assertTrue(all(c >= 1 for c in counts))

    def test_read_holdings_unknown_recipe_returns_empty(self):
        class Boom:
            def ensure_flows(self):
                raise AssertionError("不该走到读界面")

        self.assertEqual(CL._read_holdings(Boom(), "workbench", "不存在的东西"), {})


if __name__ == "__main__":
    unittest.main()
