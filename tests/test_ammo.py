"""弹药严格匹配单测（防 TTV / TAC-TX 混淆）.

用法: python tests/test_ammo.py
"""
from __future__ import annotations

import sys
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
