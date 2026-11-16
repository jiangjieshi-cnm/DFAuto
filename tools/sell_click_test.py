# -*- coding: utf-8 -*-
"""测试：出售页点击 cell 一次 vs 双击，观察是否出现 tooltip / 上架表单."""
from __future__ import annotations

import sys
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from dfauto.fastio import FastAgentIO  # noqa: E402

SHOTS = ROOT / "_shots" / "sell_click_test"


def save(img, tag):
    SHOTS.mkdir(parents=True, exist_ok=True)
    p = SHOTS / f"{tag}_{datetime.now().strftime('%H%M%S')}.png"
    cv2.imwrite(str(p), img)
    return str(p)


def blob(lines):
    return "".join(z["text"] for z in lines)


def ensure_sell(io):
    io.ensure_foreground()
    for _ in range(8):
        img = io.shot()
        top = blob(io.ocr(img, roi=(0.0, 0.0, 1.0, 0.13), scale=2.0))
        left = blob(io.ocr(img, roi=(0.0, 0.10, 0.60, 0.95), scale=2.0))
        if "上架数量" in top or "上架数量" in left:
            return img
        if "购买" in top and "出售" in top:
            io.click(0.169, 0.103, 1.5)
            continue
        io.key("esc", 1.0)
    return None


def main():
    io = FastAgentIO()
    io.refresh_rect()
    img = ensure_sell(io)
    if img is None:
        print("not on sell page")
        return 2
    print("base shot")
    save(img, "base")
    h, w = img.shape[:2]
    GRID = {"x0": 0.6428, "y0": 0.1671, "cw": 0.03386, "ch": 0.06019}
    # 找第一行第一个非空 cell
    target = None
    for c in range(10):
        cx = int((GRID["x0"] + (c + 0.5) * GRID["cw"]) * w)
        cy = int((GRID["y0"] + 0.5 * GRID["ch"]) * h)
        hw, hh = int(GRID["cw"] * w * 0.42), int(GRID["ch"] * h * 0.42)
        cell = img[cy - hh:cy + hh, cx - hw:cx + hw]
        if cell.size and cell.std() > 14:
            target = (cx / w, cy / h)
            print(f"target cell col{c} std={cell.std():.1f} at {target}")
            break
    if target is None:
        print("no filled cell row0")
        return 3

    io.click(target[0], target[1], 1.6)
    a = io.shot()
    save(a, "click1")
    print("click1 OCR lines:")
    for z in io.ocr(a, scale=2.0)[:25]:
        print("   ", z["text"], round(z["x"], 3), round(z["y"], 3))

    # 第二次点击（同点单击第二次 = 双击效果）
    io.click(target[0], target[1], 1.6)
    b = io.shot()
    save(b, "click2")
    print("click2 OCR lines:")
    for z in io.ocr(b, scale=2.0)[:30]:
        print("   ", z["text"], round(z["x"], 3), round(z["y"], 3))

    # 第三次点击（若仍未开表单，试三次连点）
    if "上架物品" not in blob(io.ocr(b, scale=2.0)):
        io.click(target[0], target[1], 0.25)
        io.click(target[0], target[1], 1.8)
        c = io.shot()
        save(c, "click3")
        print("click3 OCR lines:")
        for z in io.ocr(c, scale=2.0)[:30]:
            print("   ", z["text"], round(z["x"], 3), round(z["y"], 3))
    io.key("esc", 1.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
