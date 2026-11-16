# -*- coding: utf-8 -*-
"""出售页分类图标 → 名称标定：逐个点击图标，OCR tooltip 读出分类名（不涉及任何上架）."""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from dfauto.fastio import FastAgentIO  # noqa: E402

OUT = ROOT / "data" / "sell_categories.json"
SHOTS = ROOT / "_shots" / "sell_cats"
CAT_X = 0.627
CAT_YS = [0.211, 0.274, 0.348, 0.396, 0.459, 0.511, 0.585, 0.656]
TOOLTIP_ROI = (0.54, 0.17, 0.69, 0.42)
HEADER_ROI = (0.62, 0.14, 0.95, 0.185)
GRID = {"x0": 0.6428, "y0": 0.1671, "cw": 0.03386, "ch": 0.06019, "cols": 10, "rows": 8}


def blob(lines) -> str:
    return "".join(z["text"] for z in lines)


def filled(img) -> int:
    h, w = img.shape[:2]
    n = 0
    for r in range(GRID["rows"]):
        for c in range(GRID["cols"]):
            cx = int((GRID["x0"] + (c + 0.5) * GRID["cw"]) * w)
            cy = int((GRID["y0"] + (r + 0.5) * GRID["ch"]) * h)
            hw = int(GRID["cw"] * w * 0.42)
            hh = int(GRID["ch"] * h * 0.42)
            cell = img[cy - hh:cy + hh, cx - hw:cx + hw]
            if cell.size and float(cell.std()) > 14:
                n += 1
    return n


def ensure_sell(io) -> bool:
    io.ensure_foreground()
    for _ in range(10):
        img = io.shot()
        top = blob(io.ocr(img, roi=(0.0, 0.0, 1.0, 0.13), scale=1.6))
        left = blob(io.ocr(img, roi=(0.0, 0.10, 0.60, 0.95), scale=1.6))
        if "上架数量" in top or "上架数量" in left:
            return True
        if "购买" in top and "出售" in top:
            io.click(0.169, 0.103, 1.8)
            continue
        if "交易行" in top:
            io.click(0.371, 0.051, 2.2)
            continue
        io.key("esc", 1.2)
    return False


def main() -> int:
    io = FastAgentIO()
    io.refresh_rect()
    if not ensure_sell(io):
        print("无法到达出售页")
        return 2
    SHOTS.mkdir(parents=True, exist_ok=True)
    cats = []
    for y in CAT_YS:
        io.click(CAT_X, y, 1.0)
        img = io.shot()
        tip = [z["text"] for z in io.ocr(img, roi=TOOLTIP_ROI, scale=2.6)]
        hdr = [z["text"] for z in io.ocr(img, roi=HEADER_ROI, scale=2.6)]
        cnt = filled(img)
        p = SHOTS / f"cat_{int(y * 1000):03d}_{datetime.now().strftime('%H%M%S')}.png"
        cv2.imwrite(str(p), img)
        rec = {"y": y, "tooltip": tip, "header": hdr, "filled": cnt,
               "shot": str(p.relative_to(ROOT))}
        cats.append(rec)
        print(f"y={y}: tooltip={tip} header={hdr} filled={cnt}")
    OUT.write_text(json.dumps({"generated_at": datetime.now().isoformat(timespec="seconds"),
                               "icons_y": CAT_YS, "categories": cats},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print("saved", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
