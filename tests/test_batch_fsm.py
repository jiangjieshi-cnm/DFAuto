"""批次状态机（batch_fsm）离线测试：对账计数 / 差额判定 / 价格拦截.

关键口径（2026-11-28 用户确认）：
  * **每成功读到一次持有量就计一次对账**，跨轮累计（重启不丢）；
  * 第 max_audits 次对账之后**不再买**，转 onhold；
  * 读不到持有量**不计数**（坏 OCR 不能烧掉重试预算）；
  * 价格拦截的项进 parked、不计次数、不再重买。

用法: python tests/test_batch_fsm.py
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import batch_fsm as BF  # noqa: E402


class TestBatchFsm(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="dfs_fsm_")
        BF._DATA_DIR = self.tmp

    def tearDown(self) -> None:
        BF._DATA_DIR = None
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ------------------------------------------------------------ 计数
    def test_audit_count_persists_across_rounds(self) -> None:
        """跨轮累计：每次 begin_round 都从磁盘读，不是内存状态."""
        k = "craft|工作台|4.6x30mm AP SX|3|20261128"
        self.assertEqual(BF.audits_done(BF.begin_round(k, {"角磨机": 12})), 1)
        self.assertEqual(BF.audits_done(BF.begin_round(k, {"角磨机": 12})), 2)
        self.assertEqual(BF.audits_done(BF.begin_round(k, {"角磨机": 12})), 3)

    def test_read_failure_does_not_count(self) -> None:
        """读不到持有量 → 不计数，只累加 no_hold."""
        rec = BF.begin_round("k", {})
        self.assertEqual(BF.audits_done(rec), 0)
        self.assertEqual(int(rec["no_hold"]), 1)
        self.assertEqual(BF.audits_done(BF.begin_round("k", {})), 0)

    def test_third_audit_stops_buying(self) -> None:
        k = "k"
        BF.begin_round(k, {"a": 0})
        BF.begin_round(k, {"a": 0})
        rec = BF.begin_round(k, {"a": 0})          # 第 3 次对账
        dec = BF.decide([{"name": "a", "qty": 3}], rec, max_audits=3)
        self.assertEqual(dec["action"], "onhold")
        self.assertEqual(dec["buy"], [])

    def test_buy_allowed_before_limit(self) -> None:
        rec = BF.begin_round("k", {"a": 0})
        dec = BF.decide([{"name": "a", "qty": 3}], rec, max_audits=3)
        self.assertEqual(dec["action"], "buy")
        self.assertEqual([g["qty"] for g in dec["buy"]], [3])

    # ------------------------------------------------------------ 判定
    def test_done_when_no_gap(self) -> None:
        rec = BF.begin_round("k", {"a": 5})
        self.assertEqual(BF.decide([], rec)["action"], "done")

    def test_price_parked_excluded_and_not_counted(self) -> None:
        k = "k"
        BF.park(k, "海盗弯刀")
        rec = BF.begin_round(k, {"海盗弯刀": 0})
        dec = BF.decide([{"name": "海盗弯刀", "qty": 1}], rec, max_audits=3,
                        relax_pct=0)
        self.assertEqual(dec["action"], "parked")
        self.assertEqual(dec["buy"], [])
        self.assertIn("海盗弯刀", dec["parked"])
        self.assertEqual(BF.audits_done(BF.load()[k]), 1)   # 拦截不额外消耗次数

    def test_park_round_does_not_burn_budget(self) -> None:
        """整批价格拦截的轮次不花预算：回滚后次数不变，价格回落还能买."""
        k = "k"
        BF.park(k, "x")
        for _ in range(5):                     # 连续 5 轮都是"价格太高"
            rec = BF.begin_round(k, {"x": 0})
            dec = BF.decide([{"name": "x", "qty": 1}], rec, max_audits=3,
                            relax_pct=0)
            self.assertEqual(dec["action"], "parked")
            BF.undo_audit(k)
        self.assertEqual(BF.audits_done(BF.load()[k]), 0)
        # 价格回落（清掉 parked）→ 立刻又能买
        data = BF.load()
        data[k]["parked"] = {}
        BF.save(data)
        rec = BF.begin_round(k, {"x": 0})
        self.assertEqual(BF.decide([{"name": "x", "qty": 1}], rec)["action"], "buy")

    # ------------------------------------------- 全 park：放宽一次 → 不行转人工
    def test_all_parked_relaxes_once(self) -> None:
        """整批全被价格拦：第一次不是干等，而是放宽 5% 试买一次."""
        k = "k"
        BF.park(k, "x")
        rec = BF.begin_round(k, {"x": 0})
        dec = BF.decide([{"name": "x", "qty": 1}], rec)
        self.assertEqual(dec["action"], "buy")
        self.assertEqual(dec["relax_pct"], 5)
        self.assertEqual([g["name"] for g in dec["buy"]], ["x"])

    def test_relax_failed_goes_onhold(self) -> None:
        """放宽后还是超限 → 下一轮直接停运转人工，不再等回落."""
        k = "k"
        BF.park(k, "x")
        BF.mark_relax(k, 5)
        BF.mark_relax_failed(k, ["x"])
        rec = BF.begin_round(k, {"x": 0})
        dec = BF.decide([{"name": "x", "qty": 1}], rec)
        self.assertEqual(dec["action"], "onhold")
        self.assertIn("放宽 5%", dec["reason"])
        self.assertEqual(dec["buy"], [])

    def test_relax_wait_then_onhold(self) -> None:
        """放宽那次没买成、也没再被拦：等满 relax_onhold_minutes 后转人工."""
        import time as _t
        k = "k"
        BF.park(k, "x")
        BF.mark_relax(k, 5)
        rec = BF.load()[k]
        early = BF.decide([{"name": "x", "qty": 1}], rec, relax_onhold_minutes=60,
                          now=_t.time() + 60)
        self.assertEqual(early["action"], "parked")
        late = BF.decide([{"name": "x", "qty": 1}], rec, relax_onhold_minutes=60,
                         now=_t.time() + 61 * 60)
        self.assertEqual(late["action"], "onhold")
        self.assertIn("价格未回落", late["reason"])

    def test_audit_limit_beats_park(self) -> None:
        """P1 回归：次数用完时 onhold 优先于 parked（旧顺序让 parked 永远赢）."""
        k = "k"
        BF.park(k, "x")
        rec = None
        for _ in range(3):                     # 第 3 次对账
            rec = BF.begin_round(k, {"x": 0})
        dec = BF.decide([{"name": "x", "qty": 1}], rec, max_audits=3)
        self.assertEqual(dec["action"], "onhold")

    def test_relax_disabled_keeps_old_park_behaviour(self) -> None:
        """relax_pct=0 一键回到旧行为：全 park 就 parked，不放宽."""
        k = "k"
        BF.park(k, "x")
        rec = BF.begin_round(k, {"x": 0})
        dec = BF.decide([{"name": "x", "qty": 1}], rec, relax_pct=0)
        self.assertEqual(dec["action"], "parked")

    def test_park_expires_and_retries(self) -> None:
        """拦截记录过期后重新报价：价格真跌回上限内就能买（不再本批永久封死）."""
        import time as _t
        k = "k"
        BF.park(k, "x")
        rec = BF.load()[k]
        fresh = BF.decide([{"name": "x", "qty": 1}], rec, park_ttl_minutes=30)
        self.assertEqual(fresh["action"], "buy")          # 首次本来就是放宽
        self.assertEqual(fresh.get("relax_pct"), 5)
        BF.mark_relax(k, 5)                                # 已放宽过 → 等回落
        rec = BF.load()[k]
        still = BF.decide([{"name": "x", "qty": 1}], rec, park_ttl_minutes=30,
                          now=_t.time() + 5 * 60)
        self.assertEqual(still["action"], "parked")
        expired = BF.decide([{"name": "x", "qty": 1}], rec, park_ttl_minutes=30,
                            now=_t.time() + 31 * 60)
        self.assertEqual(expired["action"], "buy")        # 过期 → 回到可买
        self.assertEqual([g["name"] for g in expired["buy"]], ["x"])

    def test_park_ttl_zero_never_expires(self) -> None:
        import time as _t
        k = "k"
        BF.park(k, "x")
        rec = BF.load()[k]
        dec = BF.decide([{"name": "x", "qty": 1}], rec, relax_pct=0,
                        park_ttl_minutes=0, now=_t.time() + 9999)
        self.assertEqual(dec["action"], "parked")

    def test_partial_park_keeps_other_gaps(self) -> None:
        k = "k"
        BF.park(k, "x")
        rec = BF.begin_round(k, {"x": 0, "y": 0})
        dec = BF.decide([{"name": "x", "qty": 1}, {"name": "y", "qty": 2}], rec)
        self.assertEqual(dec["action"], "buy")
        self.assertEqual([g["name"] for g in dec["buy"]], ["y"])

    def test_park_disabled_keeps_item(self) -> None:
        k = "k"
        BF.park(k, "x")
        rec = BF.begin_round(k, {"x": 0})
        dec = BF.decide([{"name": "x", "qty": 1}], rec, price_cap_no_retry=False)
        self.assertEqual(dec["action"], "buy")
        self.assertEqual([g["name"] for g in dec["buy"]], ["x"])

    def test_mark_onhold_blocks_further_buy(self) -> None:
        k = "k"
        rec = BF.begin_round(k, {"a": 0})
        BF.mark_onhold(k, "转人工")
        rec = BF.load()[k]
        self.assertEqual(BF.decide([{"name": "a", "qty": 1}], rec)["action"], "onhold")

    def test_done_then_new_key_starts_fresh(self) -> None:
        BF.begin_round("old", {"m": 1})
        BF.mark_done("old")
        rec = BF.begin_round("new", {"m": 1})
        self.assertEqual(BF.audits_done(rec), 1)
        self.assertEqual(BF.decide([], rec)["action"], "done")

    def test_corrupt_file_degrades_to_empty(self) -> None:
        Path(self.tmp, "batches.json").write_text("{不是 json", encoding="utf-8")
        self.assertEqual(BF.load(), {})
        self.assertEqual(BF.audits_done(BF.begin_round("k", {"a": 1})), 1)

    # ------------------------------------------------------------ 配置
    def test_cfg_defaults_safe(self) -> None:
        c = BF.cfg_of({})
        self.assertFalse(c["enabled"])            # 缺配置 = 不开，保持旧行为
        self.assertFalse(c["verify_buy_records"])
        self.assertTrue(c["price_cap_no_retry"])
        self.assertEqual(c["max_audits"], 3)
        self.assertEqual(c["relax_pct"], 5)          # 默认放宽 5% 试一次
        self.assertEqual(c["relax_onhold_minutes"], 60)

    def test_cfg_reads_yaml_shape(self) -> None:
        c = BF.cfg_of({"loop": {"batch_fsm": {
            "enabled": True, "max_audits": 4, "verify_buy_records": True}}})
        self.assertTrue(c["enabled"])
        self.assertEqual(c["max_audits"], 4)
        self.assertTrue(c["verify_buy_records"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
