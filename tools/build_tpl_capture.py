# -*- coding: utf-8 -*-
"""购买页：进入 .300 BLK 弹药网格并截图（用于裁剪物品图标模板；不购买任何东西）."""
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
CAT_AMMO = (0.066, 0.454)
SIDEBAR_HOVER = (0.085, 0.60)
CAL_300BLK = (0.087, 0.7802)


def blob(lines) -> str:
    return "".join(z["text"] for z in lines)


def save(img, tag) -> str:
    SHOTS.mkdir(parents=True, exist_ok=True)
    p = SHOTS / f"{tag}_{datetime.now().strftime('%H%M%S')}.png"
    cv2.imwrite(str(p), img)
    return str(p.relative_to(ROOT))


def ensure_tradehall(io) -> bool:
    io.ensure_foreground()
    for _ in range(8):
        img = io.shot()
        txt = blob(io.ocr(img, roi=(0.0, 0.0, 1.0, 0.14), scale=1.6))
        if "购买" in txt and "出售" in txt:
            io.click(*TAB_BUY, 1.8)
            return True
        if "交易行" in txt:
            io.click(0.371, 0.051, 2.2)
            continue
        io.key("esc", 1.2)
    return False


def main() -> int:
    io = FastAgentIO()
    io.refresh_rect()
    if not ensure_tradehall(io):
        print("无法进入交易行")
        return 2
    img = io.shot()
    print("buy page:", save(img, "buy_page"))
    io.click(*CAT_AMMO, 2.2)
    img = io.shot()
    print("ammo page:", save(img, "ammo_page"))
    print("ocr:", [z["text"] for z in io.ocr(img, roi=(0.0, 0.12, 0.20, 0.98), scale=2.0)][:20])
    # 侧栏滚 1 档到 .300 BLK
    io.wheel(-3, list(SIDEBAR_HOVER), 0.8)
    img = io.shot()
    print("side after scroll:", save(img, "ammo_side_scroll1"))
    io.click(*CAL_300BLK, 2.4)
    img = io.shot()
    print("300blk grid:", save(img, "grid_300blk"))
    print("grid ocr:", [z["text"] for z in io.ocr(img, roi=(0.15, 0.10, 1.0, 0.60), scale=2.0)][:24])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
