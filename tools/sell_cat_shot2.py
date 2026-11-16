# -*- coding: utf-8 -*-
"""出售页分类条逐一截图 v2：先恢复 交易行-出售 页，再逐个分类点击截图."""
from __future__ import annotations

import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from dfauto.fastio import FastAgentIO  # noqa: E402

SHOTS = ROOT / "_shots" / "sell_cat2"
CAT_YS = [0.185, 0.215, 0.245, 0.275, 0.300, 0.330, 0.360, 0.390, 0.420, 0.450,
          0.480, 0.510, 0.540, 0.570]


def blob(lines) -> str:
    return "".join(z["text"] for z in lines)


def save(img, tag) -> str:
    SHOTS.mkdir(parents=True, exist_ok=True)
    p = SHOTS / f"{tag}.png"
    cv2.imwrite(str(p), img)
    return str(p)


def ensure_sell(io) -> bool:
    io.ensure_foreground()
    for _ in range(10):
        img = io.shot()
        top = blob(io.ocr(img, roi=(0.0, 0.0, 1.0, 0.13), scale=2.0))
        left = blob(io.ocr(img, roi=(0.0, 0.10, 0.60, 0.95), scale=2.0))
        if "上架数量" in top or "上架数量" in left:
            return True
        if "购买" in top and "出售" in top:        # 交易行内：切到出售
            io.click(0.169, 0.103, 1.8)
            continue
        if "交易行" in top:                       # 顶栏在：特勤处/大厅
            io.click(0.371, 0.051, 2.0)
            continue
        return False
    return False


def main() -> int:
    io = FastAgentIO()
    io.refresh_rect()
    if not ensure_sell(io):
        print("FAIL ensure_sell")
        return 2
    base = io.shot()
    save(base, "base_sell")
    print("base ok")
    for y in CAT_YS:
        io.click(0.627, y, 1.1)
        img = io.shot()
        save(img, f"y{int(y * 1000):03d}")
    print("done; imgs:", SHOTS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
