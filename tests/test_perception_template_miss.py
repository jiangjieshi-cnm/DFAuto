"""Regression: TemplateMatcher must return [] when no template hits.

Real-game test 2026-11-16 found that ``TemplateMatcher.match`` extended a list
with ``Perception.match``'s ``None`` result, raising TypeError on any screen
without a matching semantic template (e.g. lobby with no "craft" button).
This offline test uses a blank frame, so it is deterministic and game-free.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.perception import Perception  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))


def main() -> int:
    p = Perception(cache=False)
    blank = np.zeros((540, 960, 3), dtype=np.uint8)
    matcher = p.templates_matcher()
    try:
        hits = matcher.match(blank, "craft", threshold=0.90)
        check("无命中返回空列表", hits == [], repr(hits))
    except Exception as exc:  # noqa: BLE001
        check("无命中返回空列表", False, f"{type(exc).__name__}: {exc}")
    check("find 无命中返回 None", matcher.find(blank, "craft", threshold=0.90) is None)
    try:
        actions = matcher.detect_actions(blank, threshold=0.90)
        check("detect_actions 无命中返回空列表", actions == [], repr(actions))
    except Exception as exc:  # noqa: BLE001
        check("detect_actions 无命中返回空列表", False, f"{type(exc).__name__}: {exc}")
    failed = [c for c in CHECKS if not c[1]]
    print(f"[test_perception_template_miss] {len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
