# -*- coding: utf-8 -*-
"""离线诊断：对一张截图跑 OCR + 统一界面识别，打印判定结果与证据.

用法： python tools/diag_screen_recognize.py _shots/xxx.png
"""
from __future__ import annotations

import sys
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.navigation import recognize  # noqa: E402
from dfauto.ocr import Ocr  # noqa: E402
from dfauto import ui_map  # noqa: E402


def main(argv: list[str]) -> int:
    p = Path(argv[0]) if argv else Path("_shots/client.png")
    if not p.is_absolute():
        p = ROOT / p
    img = cv2.imread(str(p))
    if img is None:
        print(f"无法读取图片: {p}")
        return 1
    h, w = img.shape[:2]
    lines = Ocr().read(img)
    texts = [ln.text for ln in lines]
    base_key, base_score = ui_map.classify(texts)
    rec = recognize(lines, width=w, height=h)
    print(f"file={p}")
    print(f"ocr_lines={len(lines)}")
    print(f"ui_map(旧分类)={base_key} score={base_score:.2f}")
    print(f"recognize(新统一识别)={rec.state} legacy={rec.legacy} conf={rec.confidence:.2f}")
    print(f"evidence={rec.evidence}")
    print(f"layer0_hits={rec.layer0_hits} hub_hits={rec.hub_hits}")
    print("--- 前 25 行 OCR ---")
    for ln in lines[:25]:
        print(f"  {ln.center}: {ln.text}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
