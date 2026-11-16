# -*- coding: utf-8 -*-
"""对任意 PNG 做高清 OCR（放大 2 倍），按 y/x 排序打印归一化坐标.

用法： python tools/ocr_png.py _shots/live_bus/shots/xxx.png [scale]
"""
from __future__ import annotations

import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.ocr import Ocr  # noqa: E402


def main(argv: list[str]) -> int:
    p = Path(argv[0])
    if not p.is_absolute():
        p = ROOT / p
    scale = float(argv[1]) if len(argv) > 1 else 2.0
    img = cv2.imread(str(p))
    if img is None:
        print("无法读取", p)
        return 1
    h, w = img.shape[:2]
    ocr = Ocr()
    lines = ocr.read(img, scale=scale)
    rows = []
    for ln in lines:
        x0, y0, x1, y1 = ln.box
        rows.append((round(y0 / h, 3), round(x0 / w, 3), round(x1 / w, 3),
                     round((x0 + x1) / 2 / w, 3), round((y0 + y1) / 2 / h, 3),
                     ln.text, round(float(ln.score), 2)))
    rows.sort()
    print(f"{p.name}  {w}x{h}")
    for y0, x0, x1, xc, yc, t, s in rows:
        print(f"y={yc:.3f} x={xc:.3f} [{x0:.3f}-{x1:.3f}] s={s:.2f}  {t}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
