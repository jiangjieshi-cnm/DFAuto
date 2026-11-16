"""离线界面分类测试：用 OSS 收集到的真实游戏截图验证 ui_map 关键词是否有效.

用法: python tests/test_flows_static.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import cv2  # noqa: E402

from dfauto import ui_map  # noqa: E402
from dfauto.ocr import Ocr  # noqa: E402

CASES = [
    # 相对项目根的文件路径, 期望界面 key
    ("research/oss/screens/specops_overview_states.png", "specops_home"),
    ("research/oss/screens/specops_overview_upgrade.png", "specops_home"),
    ("research/oss/screens/department_quartermaster.png", "department"),
    ("research/oss/screens/market_purchase.png", "market"),
    ("research/oss/screens/replenish_popup.png", "replenish"),
    # 2026-11-14 实机 960x540 截图（用户提供）
    ("_shots/real/overview_960.png", "specops_home"),
    ("_shots/real/facility_detail_960.png", "facility_detail"),
]


def main() -> int:
    ocr = Ocr()
    passed = failed = 0
    for name, want in CASES:
        p = ROOT / name
        if not p.exists():
            print(f"SKIP {name} (不存在)")
            continue
        img = cv2.imread(str(p))
        h, w = img.shape[:2]
        scale = 1.0 if w >= 1200 else 1.6
        lines = ocr.read(img, scale=scale)
        texts = [ln.text for ln in lines]
        got, score = ui_map.classify(texts)
        ok = got == want
        passed += ok
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'} {name}: want={want} got={got} score={score:.1f} lines={len(lines)}")
        if not ok:
            print("   文本:", " | ".join(texts[:20]))
    print(f"\n{passed}/{passed + failed} passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
