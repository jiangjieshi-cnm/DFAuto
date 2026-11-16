# -*- coding: utf-8 -*-
"""交易行「出售」页实机探测 v3（只探测，绝不上架）.

修正后的网格几何（960x540，2026-11-15 04:5x 校准）：
  10 列 × 8 行可见，cell 32.5px，x0=0.6428 y0=0.1671 cw=0.03386 ch=0.06019
分类图标条 x≈0.627, y ≈ [0.185,0.243,0.298,0.352,0.407,0.463,0.515,0.565]

流程：确认出售页 → 逐分类点击+读表头 → 弹药分类逐 cell 点击（读对话框标题/锚点，ESC 关闭）
→ 网格滚动测试 → 存 data/sell_live.json + 截图。
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.fastio import FastAgentIO  # noqa: E402

OUT = ROOT / "data" / "sell_live.json"
SHOTS = ROOT / "_shots" / "sell_live"
SHOTS.mkdir(parents=True, exist_ok=True)
LOG: list[str] = []

GRID = {"x0": 0.6428, "y0": 0.1671, "cw": 0.03386, "ch": 0.06019, "cols": 10, "rows": 8}
CAT_X = 0.627
CAT_YS = [0.185, 0.243, 0.298, 0.352, 0.407, 0.463, 0.515, 0.565]
HEADER_ROI = (0.63, 0.165, 0.95, 0.215)


def log(m: str) -> None:
    line = f"[{datetime.now().strftime('%H:%M:%S')}] {m}"
    print(line, flush=True)
    LOG.append(line)


def save(img: np.ndarray, tag: str) -> str:
    p = SHOTS / f"{tag}_{datetime.now().strftime('%H%M%S_%f')[:-3]}.png"
    cv2.imwrite(str(p), img)
    return str(p.relative_to(ROOT))


def blob(lines: list[dict]) -> str:
    return "".join(z["text"] for z in lines)


def grid_filled(img: np.ndarray) -> tuple[int, list[list[bool]]]:
    h, w = img.shape[:2]
    out = []
    n = 0
    for r in range(GRID["rows"]):
        row = []
        for c in range(GRID["cols"]):
            cx = int((GRID["x0"] + (c + 0.5) * GRID["cw"]) * w)
            cy = int((GRID["y0"] + (r + 0.5) * GRID["ch"]) * h)
            hw = int(GRID["cw"] * w * 0.42)
            hh = int(GRID["ch"] * h * 0.42)
            cell = img[cy - hh:cy + hh, cx - hw:cx + hw]
            f = bool(cell.size and float(cell.std()) > 14)
            row.append(f)
            n += int(f)
        out.append(row)
    return n, out


def ensure_sell(io: FastAgentIO) -> bool:
    io.ensure_foreground()
    for _ in range(8):
        img = io.shot()
        top = blob(io.ocr(img, roi=(0.0, 0.0, 1.0, 0.13), scale=2.0))
        left = blob(io.ocr(img, roi=(0.0, 0.10, 0.60, 0.95), scale=2.0))
        if "上架数量" in top or "上架数量" in left:
            return True
        if "购买" in top and "出售" in top:
            io.click(0.169, 0.103, 1.5)
            continue
        if "行前备战" in top:
            io.click(0.371, 0.051, 1.5)
            continue
        io.key("esc", 1.0)
    return False


def detect_dialog(img: np.ndarray, io: FastAgentIO) -> tuple[bool, list[dict]]:
    """对话框出现在左侧「上架列表」区域；全屏 OCR 判定并收集锚点。"""
    lines = io.ocr(img, scale=2.0)
    b = blob(lines)
    keys = ("上架物品", "在售最低价", "出售数量", "使用售位", "参考价格", "预期收入")
    if not any(k in b for k in keys):
        return False, []
    return True, [{"t": z["text"], "x": round(z["x"], 4), "y": round(z["y"], 4)} for z in lines]


def main() -> int:
    io = FastAgentIO()
    io.refresh_rect()
    log(f"rect={io.rect}")
    if not ensure_sell(io):
        log("未能到达出售页")
        return 2
    doc: dict = {"generated_at": datetime.now().isoformat(timespec="seconds"),
                 "grid": GRID, "log": LOG, "categories": [], "cells": [], "scroll": []}

    base = io.shot()
    n, m = grid_filled(base)
    doc["base"] = {"shot": save(base, "base"), "filled": n, "rows": m,
                   "left_ocr": [z["text"] for z in io.ocr(base, roi=(0.0, 0.10, 0.60, 0.95), scale=2.0)]}
    log(f"基线：非空 cell {n}；左栏文字={doc['base']['left_ocr'][:8]}")

    # ---------- 1. 分类条 ----------
    for i, cy in enumerate(CAT_YS):
        io.click(CAT_X, cy, 1.6)
        img = io.shot()
        hdr = [z["text"] for z in io.ocr(img, roi=HEADER_ROI, scale=3.0)]
        n2, _ = grid_filled(img)
        doc["categories"].append({"idx": i, "y": cy, "header": hdr, "filled": n2,
                                  "shot": save(img, f"cat{i}")})
        log(f"分类{i} y={cy}: 表头={hdr} 非空={n2}")
        if "弹药" in "".join(hdr):
            break

    # 回到弹药分类（若上一步没停在这，逐一点击表头含弹药的）
    ammo_y = None
    for cat in doc["categories"]:
        if "弹药" in "".join(cat["header"]):
            ammo_y = cat["y"]
            break
    if ammo_y is None:
        log("未找到弹药分类，按默认第一分类继续")
        ammo_y = CAT_YS[0]
    io.click(CAT_X, ammo_y, 1.5)

    # ---------- 2. 弹药分类逐 cell 点击（仅开对话框） ----------
    for c in range(GRID["cols"]):
        cx = GRID["x0"] + (c + 0.5) * GRID["cw"]
        cy = GRID["y0"] + 0.5 * GRID["ch"]
        io.click(cx, cy, 1.7)
        img = io.shot()
        ok, anchors = detect_dialog(img, io)
        titles = [a for a in anchors if "挂单" in a["t"] or "的挂单" in a["t"]]
        doc["cells"].append({"col": c, "click": [round(cx, 4), round(cy, 4)],
                             "dialog": ok, "anchors": anchors[:14],
                             "shot": save(img, f"cell{c}")})
        log(f"cell{c}: dialog={ok} title={[t['t'] for t in titles][:1]} keys={[a['t'] for a in anchors if any(k in a['t'] for k in ('最低价','数量','售位','参考','收入'))][:5]}")
        if ok:
            io.key("esc", 1.0)
            chk = io.shot()
            if "上架物品" in blob(io.ocr(chk, roi=(0.0, 0.10, 0.60, 0.95), scale=2.0)):
                io.key("esc", 1.0)
                log("警告：ESC 后对话框仍在，补按一次 ESC")

    # ---------- 3. 滚动测试 ----------
    top = io.shot()
    for i in range(3):
        io.wheel(-3, [0.80, 0.45], 0.9)
        cur = io.shot()
        d = io.diff_region(top, cur, roi=(GRID["x0"], GRID["y0"], 0.98, 0.70))
        doc["scroll"].append({"step": i + 1, "diff": round(d, 2), "shot": save(cur, f"scroll{i}")})
        log(f"滚轮-3 第{i + 1}次：与顶部差异={d:.1f}")
    for i in range(4):
        io.wheel(3, [0.80, 0.45], 0.9)
    doc["scroll_back"] = save(io.shot(), "scroll_back")

    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    print("saved:", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
