# -*- coding: utf-8 -*-
"""购买页：动态 OCR 侧栏找到 .300 BLK 并进入其网格（只截图，不购买）."""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from dfauto.fastio import FastAgentIO  # noqa: E402

SHOTS = ROOT / "_shots" / "tpl_build"
TAB_BUY = (0.102, 0.103)
CAT_AMMO = (0.066, 0.365)
SIDEBAR_POS = [0.085, 0.60]
SIDEBAR_ROI = (0.02, 0.12, 0.18, 0.97)


def blob(lines) -> str:
    return "".join(z["text"] for z in lines)


def save(img, tag) -> str:
    SHOTS.mkdir(parents=True, exist_ok=True)
    p = SHOTS / f"{tag}_{datetime.now().strftime('%H%M%S')}.png"
    cv2.imwrite(str(p), img)
    return str(p.relative_to(ROOT))


def ensure_buy(io) -> bool:
    io.ensure_foreground()
    for _ in range(8):
        img = io.shot()
        txt = blob(io.ocr(img, roi=(0.0, 0.0, 1.0, 0.14), scale=1.6))
        if "购买" in txt and "出售" in txt:
            return True
        if "交易行" in txt:
            io.click(0.371, 0.051, 2.2)
            continue
        io.key("esc", 1.2)
    return False


def sidebar_lines(io, img) -> list[dict]:
    return io.ocr(img, roi=SIDEBAR_ROI, scale=2.2)


def main() -> int:
    io = FastAgentIO()
    io.refresh_rect()
    if not ensure_buy(io):
        print("无法进入交易行")
        return 2
    io.click(*TAB_BUY, 1.8)
    io.click(*CAT_AMMO, 2.2)
    # 侧栏滚到顶：向上滚 6 档
    for _ in range(6):
        io.wheel(3, SIDEBAR_POS, 0.35)
    hit = None
    for step in range(7):
        img = io.shot()
        for z in sidebar_lines(io, img):
            t = z["text"].replace(" ", "").upper()
            if "300" in t or "BLK" in t:
                hit = {"text": z["text"], "x": z["x"], "y": z["y"], "step": step}
                break
        if hit:
            break
        io.wheel(-3, SIDEBAR_POS, 0.6)
    if not hit:
        print("侧栏未找到 .300 BLK")
        return 3
    print("侧栏命中:", hit, "→ 点击", hit["x"], hit["y"])
    io.click(hit["x"], hit["y"], 2.4)
    img = io.shot()
    p = save(img, "grid_300blk")
    lines = io.ocr(img, roi=(0.15, 0.10, 1.0, 0.65), scale=2.0)
    txt = " | ".join(z["text"] for z in lines)
    print("grid shot:", p)
    print("grid:", txt[:400])
    return 0 if "300" in txt.upper() or "TTV" in txt.upper() else 4


if __name__ == "__main__":
    raise SystemExit(main())
