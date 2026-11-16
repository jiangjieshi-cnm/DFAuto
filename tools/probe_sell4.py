# -*- coding: utf-8 -*-
"""出售-弹药：先点弹药分类，再在网格第一横排找 300 字符并点击."""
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
    io.click(0.627, 0.366, 2.2)   # 仓库分类：弹药
    lines, shot = io.cap("sell_ammo_again")
    items = grid_ocr(shot)
    print(f"网格 {len(items)} 条（前 24）:")
    for z in items[:24]:
        print(f"  y={z['y']:.3f} x={z['x']:.3f} {z['text']}")
    hit = None
    for z in items:
        if "300" in z["text"]:
            hit = z
            break
    if hit is None:
        print("未找到 300 格子（当前网格可能为空/需滚动）")
        return 1
    print(f"\n点击 {hit['text']} @({hit['x']},{hit['y']})")
    io.click(hit["x"], hit["y"], 2.4)
    lines2, shot2 = io.cap("sell_after_click2")
    print("blob:", "".join(z["text"] for z in lines2)[:400])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
