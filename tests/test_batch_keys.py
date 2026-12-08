"""开工/上架的幂等键必须带「第几批」，否则第二批永远被判 duplicate.

2026-11-23 13:48 实跑：制药台「战地医疗箱」第二次开工被拦，理由是
``提交被拦（duplicate）``——``CommitLog`` 对 ``done`` 是永久拦截，而键只有
``设施+产物+日期``，凌晨那批成功过就把当天的名额用光了。
"""
from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from dfauto import resident as CL                      # noqa: E402
from dfauto import duty                      # noqa: E402
from dfauto.loop_lock import CommitLog        # noqa: E402


class _Store:
    def __init__(self, crafts: list[dict]) -> None:
        self.ledger = duty.Ledger(crafts=list(crafts))

    def load_ledger(self) -> duty.Ledger:
        return self.ledger


class _Ctx:
    def __init__(self, crafts: list[dict]) -> None:
        self.store = _Store(crafts)


def _rec(facility: str, output: str, state: str = "done") -> dict:
    now = time.time()
    return {"id": f"c{now}", "facility": facility, "output": output,
            "state": state, "started_at": now - 3600, "finish_at": now}


class CraftKeyTest(unittest.TestCase):
    def test_first_batch_key_is_new(self):
        ctx = _Ctx([])
        key = CL._craft_key(ctx, "pharmacy", "战地医疗箱", 1, "20261123")
        self.assertTrue(key.startswith("craft:"))

    def test_second_batch_gets_new_key(self):
        first = CL._craft_key(_Ctx([]), "pharmacy", "战地医疗箱", 1, "20261123")
        ctx = _Ctx([_rec("pharmacy", "战地医疗箱")])
        second = CL._craft_key(ctx, "pharmacy", "战地医疗箱", 1, "20261123")
        self.assertNotEqual(first, second,
                            "同一天第二批必须换键，否则被 CommitLog 的 done 拦死")

    def test_other_facility_does_not_shift_key(self):
        base = CL._craft_key(_Ctx([]), "pharmacy", "战地医疗箱", 1, "20261123")
        ctx = _Ctx([_rec("workbench", ".300 BLK TTV")])
        self.assertEqual(base, CL._craft_key(ctx, "pharmacy", "战地医疗箱", 1, "20261123"))

    def test_key_stable_without_new_batch(self):
        """崩溃重试必须仍是同一批（幂等不能被这层破坏）."""
        ctx = _Ctx([_rec("pharmacy", "战地医疗箱", state="working")])
        a = CL._craft_key(ctx, "pharmacy", "战地医疗箱", 1, "20261123")
        b = CL._craft_key(ctx, "pharmacy", "战地医疗箱", 1, "20261123")
        self.assertEqual(a, b)

    def test_duplicate_guard_still_works_for_same_key(self):
        logs = CommitLog(ROOT / "data" / "loop")
        key = "craft:pytest-same-key"
        op, why = logs.begin("craft", key, {"facility": "pharmacy"})
        self.assertIsNotNone(op, f"首次登记应成功，实际 {why}")
        try:
            logs.finish(op.op_id, "done", "done=1")
            op2, why2 = logs.begin("craft", key, {"facility": "pharmacy"})
            self.assertIsNone(op2)
            self.assertEqual(why2, "duplicate")
        finally:
            ops = [c for c in logs.load() if c.key != key]
            logs.save(ops)


class SellKeyTest(unittest.TestCase):
    def test_new_batch_output_changes_sell_key(self):
        day = "20261123"
        before = CL._sell_key(_Ctx([_rec("pharmacy", "战地医疗箱")]),
                              "战地医疗箱", 0, day)
        after = CL._sell_key(_Ctx([_rec("pharmacy", "战地医疗箱"),
                                   _rec("pharmacy", "战地医疗箱", "working")]),
                             "战地医疗箱", 0, day)
        self.assertNotEqual(before, after,
                            "第三批产物入库后应该能重新上架，不该继承旧 done")

    def test_other_item_output_does_not_shift_key(self):
        ctx = _Ctx([_rec("workbench", ".300 BLK TTV")])
        self.assertEqual(CL._sell_key(_Ctx([]), "战地医疗箱", 0, "20261123"),
                         CL._sell_key(ctx, "战地医疗箱", 0, "20261123"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
