"""弹药严格匹配单测（防 TTV / TAC-TX 混淆）.

用法: python tests/test_ammo.py
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import ammo  # noqa: E402

CASES_MATCH = [
    # target, candidate, ok, reason
    (".300 BLK TTV", ".300 BLK TTV", True, "matched"),
    (".300 BLK TTV", ".300BLK TTV", True, "matched"),
    (".300 BLK TTV", "300 BLK TTV*", True, "matched"),
    (".300 BLK TAC-TX", ".300 BLK TAC-TX", True, "matched"),
    (".300 BLK TTV", ".300 BLK TAC-TX", False, "variant_mismatch"),
    (".300 BLK TAC-TX", ".300 BLK TTV", False, "variant_mismatch"),
    (".300 BLK TTV", ".300BLK", False, "ambiguous"),
    (".300 BLK TTV", "金.300BLK", False, "variant_mismatch"),
    (".300 BLK TAC-TX", "金.300BLK", True, "matched"),
    (".300 BLK TTV", ".300 BLK TIV", False, "variant_mismatch"),
    (".300 BLK TTV", ".300 BLK FMJ", False, "variant_mismatch"),
    (".300 BLK TTV", ".300 BLK V-Max", False, "variant_mismatch"),
    (".300 BLK TTV", "5.56x45mm M995", False, "caliber_mismatch"),
    (".300 BLK TTV", "燃油", False, "not_ammo"),
]

CANON = [
    ("金.300BLK", ".300 BLK TAC-TX"),
    ("紫.300BLK", ".300 BLK FMJ"),
    ("蓝.300BLK", ".300 BLK V-Max"),
    (".300BLK TTV", ".300 BLK TTV"),
    (".300 BLK TAC-TX", ".300 BLK TAC-TX"),
]

PARSE = [
    (".300 BLK TTV", ("300BLK", "TTV")),
    (".300BLK TAC-TX", ("300BLK", "TAC-TX")),
    ("5.56x45mm M995", ("5.56X45", "M995")),
    ("7.62x51mm LS", ("7.62X51", "LS")),
    (".300BLK", ("300BLK", "")),
]


class AmmoOcrVariantsTest(unittest.TestCase):
    """实机 2026-11-27 00:30~00:50 选不中 4.6x30mm AP SX 的回归用例。"""

    def test_list_row_with_count_badge_matches(self):
        # 配方列表行 OCR：图标上的 150 被粘进品名
        for cand in ("4.6x30mmAPSX", "4.6x30mmAPSX*150", "4.6x30mm APSX 150"):
            with self.subTest(cand=cand):
                ok, reason = ammo.strict_match("4.6x30mm AP SX", cand)
                self.assertTrue(ok, (cand, reason))

    def test_detail_title_with_ocr_noise_matches(self):
        # 详情标题 OCR 把 "AP SX" 读成 "AP 9 SX"，并带上参考价格
        title = "4.6x30mm AP 9 SX * 150 参考价格 4,062"
        ok, reason = ammo.strict_match("4.6x30mm AP SX", title)
        self.assertTrue(ok, reason)

    def test_same_caliber_other_variant_still_rejected(self):
        ok, reason = ammo.strict_match("4.6x30mm AP SX", "4.6x30mm AP ST * 150")
        self.assertFalse(ok)
        self.assertEqual(reason, "variant_mismatch")

    def test_ttv_tac_tx_guard_not_weakened(self):
        for target, cand in ((".300 BLK TTV", ".300 BLK TAC-TX"),
                             (".300 BLK TAC-TX", ".300 BLK TTV")):
            with self.subTest(target=target, cand=cand):
                ok, _ = ammo.strict_match(target, cand)
                self.assertFalse(ok)

    def test_target_outside_variant_table_can_be_parsed(self):
        # AMMO_VARIANTS 只登记 .300 BLK；其它口径不能再返回 unknown_target
        ok, reason = ammo.strict_match("5.56x45mm M995", "5.56x45mmM995*120")
        self.assertTrue(ok, reason)


def main() -> int:
    passed = failed = 0
    for target, cand, want_ok, want_reason in CASES_MATCH:
        ok, reason = ammo.strict_match(target, cand)
        good = ok == want_ok and reason == want_reason
        print(f"{'PASS' if good else 'FAIL'} strict_match({target!r},{cand!r}) -> {ok},{reason}"
              + (f" (want {want_ok},{want_reason})" if not good else ""))
        passed += good
        failed += not good

    for raw, want in CANON:
        got = ammo.canonical_name(raw)
        good = got == want
        print(f"{'PASS' if good else 'FAIL'} canonical({raw!r}) -> {got!r}")
        passed += good
        failed += not good

    for raw, want in PARSE:
        got = ammo.parse_ammo_name(raw)
        good = got == want
        print(f"{'PASS' if good else 'FAIL'} parse({raw!r}) -> {got}")
        passed += good
        failed += not good

    # 关键防混淆断言：TTV 绝不能被判成 TAC-TX，反之亦然
    for a, b in [(".300 BLK TTV", ".300 BLK TAC-TX"), (".300 BLK TAC-TX", ".300 BLK TTV")]:
        ok, _ = ammo.strict_match(a, b)
        if ok or ammo.canonical_name(a) == ammo.canonical_name(b):
            print(f"FAIL 关键防混淆失败: {a} vs {b}")
            failed += 1
        else:
            print(f"PASS 关键防混淆: {a} ≠ {b}")
            passed += 1

    print(f"\n{passed}/{passed + failed} passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
