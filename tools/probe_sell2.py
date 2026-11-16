# -*- coding: utf-8 -*-
"""在 出售-弹药 仓库网格里翻页扫描，找到 .300 BLK TTV 弹药堆."""
from __future__ import annotations

import sys
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from dfauto.ocr import Ocr  # noqa: E402
from dfauto.uinav import AgentIO  # noqa: E402

OCR = Ocr()
GRID = (0.60, 0.10, 1.0, 0.95)


def grid_ocr(shot: str) -> list[dict]:
    img = cv2.imread(shot)
    if img is None:
        return []
    h, w = img.shape[:2]
    x0, y0, x1, y1 = GRID
    crop = img[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]
    out = []
    for ln in OCR.read(crop, scale=4.0):
        bx0, by0, bx1, by1 = ln.box
        cw, ch = crop.shape[1], crop.shape[0]
        out.append({"text": ln.text,
                    "x": round(x0 + (bx0 + bx1) / 2 / cw * (x1 - x0), 4),
                    "y": round(y0 + (by0 + by1) / 2 / ch * (y1 - y0), 4)})
    out.sort(key=lambda z: (z["y"], z["x"]))
    return out


def main() -> int:
    io = AgentIO()
    for i in range(22):
        lines, shot = io.cap(f"sell_scan_{i}")
        items = [z for z in grid_ocr(shot) if 0.10 < z["y"] < 0.96]
        names = [z["text"] for z in items]
        print(f"\n[page {i}] {len(names)} 条: {names[:20]}")
        for z in items:
            if "TTV" in z["text"].upper() or "300" in z["text"] or "BLK" in z["text"].upper():
                print(f"  ★ 命中 {z['text']} @({z['x']},{z['y']})")
                return 0
        io.wheel(-4, [0.80, 0.45], 1.1)
    print("未找到 TTV（可能在弹药箱内，需要先打开弹药箱）")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
