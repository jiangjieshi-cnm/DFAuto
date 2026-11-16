# -*- coding: utf-8 -*-
"""按用户提示：在出售-弹药仓库网格「第一横排」找含 300 的格子 → 点击."""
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
    for ln in OCR.read(crop, scale=4.5):
        bx0, by0, bx1, by1 = ln.box
        cw, ch = crop.shape[1], crop.shape[0]
        out.append({"text": ln.text,
                    "x": round(x0 + (bx0 + bx1) / 2 / cw * (x1 - x0), 4),
                    "y": round(y0 + (by0 + by1) / 2 / ch * (y1 - y0), 4)})
    out.sort(key=lambda z: (z["y"], z["x"]))
    return out


def main() -> int:
    io = AgentIO()
    lines, shot = io.cap("sell_first_row")
    items = grid_ocr(shot)
    print("网格识别（按 y 排序）:")
    for z in items:
        print(f"  y={z['y']:.3f} x={z['x']:.3f} {z['text']}")
    first_row = [z for z in items if z["y"] < 0.24]
    print("\n第一横排:", [(z['text'], z['x'], round(z['y'], 3)) for z in first_row])
    hit = None
    for z in first_row:
        if "300" in z["text"]:
            hit = z
            break
    if hit is None:
        for z in items:
            if "300" in z["text"]:
                hit = z
                break
    if hit is None:
        print("没找到含 300 的格子")
        return 1
    print(f"\n点击 {hit['text']} @({hit['x']},{hit['y']})")
    io.click(hit["x"], hit["y"], 2.4)
    lines2, shot2 = io.cap("sell_after_click")
    print("blob:", "".join(z["text"] for z in lines2)[:300])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
