# -*- coding: utf-8 -*-
"""交易行「出售」界面研究 v2（只研究，绝不出售）.

校正后的仓库网格几何（960x540）：
  x0=0.625, y0=0.157, cell_w=0.0456, cell_h=0.0824, 8 列 × 6 行（可见），超出可滚动。
输出：data/sell_ui_map.json + 证据截图 _shots/sell_research/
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
sys.path.insert(0, str(ROOT / "tools"))

from dfauto.fastio import FastAgentIO  # noqa: E402

OUT = ROOT / "data" / "sell_ui_map.json"
SHOTS = ROOT / "_shots" / "sell_research"
SHOTS.mkdir(parents=True, exist_ok=True)
LOG: list[str] = []

GRID = {"x0": 0.625, "y0": 0.157, "cw": 0.0456, "ch": 0.0824, "cols": 8, "rows": 6}


def log(msg: str) -> None:
    line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    LOG.append(line)


def save(img: np.ndarray, tag: str) -> str:
    p = SHOTS / f"{tag}_{datetime.now().strftime('%H%M%S_%f')[:-3]}.png"
    cv2.imwrite(str(p), img)
    return str(p.relative_to(ROOT))


def blob(lines: list[dict]) -> str:
    return "".join(z["text"] for z in lines)


def cell_center(r: int, c: int) -> tuple[float, float]:
    return (GRID["x0"] + (c + 0.5) * GRID["cw"], GRID["y0"] + (r + 0.5) * GRID["ch"])


def grid_ocr(io: FastAgentIO, img: np.ndarray) -> list[dict]:
    x0, y0 = GRID["x0"], GRID["y0"]
    x1 = x0 + GRID["cols"] * GRID["cw"]
    y1 = y0 + GRID["rows"] * GRID["ch"]
    return io.ocr(img, roi=(x0, y0, x1, y1), scale=4.5)


def ensure_sell_page(io: FastAgentIO) -> bool:
    if not io.ensure_foreground():
        log("警告：游戏未在前台，点击可能打偏")
    for _ in range(8):
        img = io.shot()
        top = blob(io.ocr(img, roi=(0.0, 0.0, 1.0, 0.12), scale=2.0))
        if "购买" in top and "出售" in top:
            mid = blob(io.ocr(img, roi=(0.0, 0.12, 1.0, 0.2), scale=2.0))
            if "上架数量" not in mid:
                io.click(0.169, 0.103, 2.0)
                continue
            return True
        if "上架数量" in top:
            return True
        if "行前备战" in top:
            io.click(0.371, 0.051, 2.0)
            continue
        io.key("esc", 1.0)
    return False


def classify_dialog(lines: list[dict]) -> tuple[bool, dict]:
    b = blob(lines)
    if not ("上架物品" in b or "出售数量" in b or "使用售位" in b):
        return False, {}
    anchors = {}
    for z in lines:
        for k in ("上架物品", "在售最低价", "出售数量", "使用售位", "参考价格",
                  "预期收入", "上架"):
            if k in z["text"] and k not in anchors:
                anchors[k] = [round(z["x"], 4), round(z["y"], 4)]
    return True, anchors


def main() -> int:
    io = FastAgentIO()
    io.refresh_rect()
    log(f"client_rect={io.rect}")
    if not ensure_sell_page(io):
        log("无法到达出售页")
        return 2
    doc: dict = {"generated_at": datetime.now().isoformat(timespec="seconds"),
                 "grid": GRID, "log": LOG, "categories": [], "scroll": []}

    # ---------- 页面总览 + 网格对比度（判断空/非空 cell） ----------
    img = io.shot()
    doc["page"] = {"shot": save(img, "sell_page"), "ocr": io.ocr(img, scale=2.0)}
    stats = []
    h, w = img.shape[:2]
    for r in range(GRID["rows"]):
        row = []
        for c in range(GRID["cols"]):
            cx, cy = cell_center(r, c)
            px, py = int(cx * w), int(cy * h)
            cell = img[py - int(GRID["ch"] * h * 0.35): py + int(GRID["ch"] * h * 0.35),
                       px - int(GRID["cw"] * w * 0.35): px + int(GRID["cw"] * w * 0.35)]
            if cell.size == 0:
                row.append(None)
                continue
            hsv = cv2.cvtColor(cell, cv2.COLOR_BGR2HSV)
            row.append({"bright": round(float(hsv[:, :, 2].mean()), 1),
                        "sat": round(float(hsv[:, :, 1].mean()), 1),
                        "std": round(float(cell.std()), 1)})
        stats.append(row)
    doc["cell_stats"] = stats
    filled = sum(1 for row in stats for s in row if s and s["std"] > 18)
    log(f"网格 cell 统计完成：非空≈{filled}/48（std>18 判为非空）")

    # ---------- 逐分类 ----------
    cat_ys = [0.205, 0.256, 0.316, 0.366, 0.415, 0.466]
    for ci, cy in enumerate(cat_ys):
        io.click(0.627, cy, 1.2)
        cimg = io.shot()
        names = [z["text"] for z in grid_ocr(io, cimg) if z["y"] > GRID["y0"] - 0.01]
        # 点击前 3 个非空 cell，记录是否可售/对话框锚点（点开即 ESC，绝不提交）
        probes = []
        for cc in range(3):
            cxy = cell_center(0, cc)
            io.click(cxy[0], cxy[1], 1.5)
            pimg = io.shot()
            plines = io.ocr(pimg, roi=(0.0, 0.15, 1.0, 0.92), scale=2.2)
            sellable, anchors = classify_dialog(plines)
            probes.append({"cell": [cc, 0], "click_norm": [round(cxy[0], 4), round(cxy[1], 4)],
                           "sellable": sellable, "anchors": anchors,
                           "ocr": blob(plines)[:200], "shot": save(pimg, f"cat{ci}_cell{cc}")})
            if sellable:
                io.key("esc", 0.9)
        cat = {"idx": ci, "icon_y": cy, "shot": save(cimg, f"cat{ci}"),
               "grid_names": names[:30], "probes": probes}
        doc["categories"].append(cat)
        log(f"分类#{ci} y={cy}: names={names[:4]} sellable={[p['sellable'] for p in probes]}")

    # ---------- 滚动测试（用主仓库分类：item 多） ----------
    io.click(0.627, 0.205, 1.2)
    top = io.shot()
    for i in range(3):
        io.wheel(-3, [0.80, 0.45], 0.8)
        cur = io.shot()
        d = io.diff_region(top, cur, roi=(0.625, 0.10, 0.995, 0.70))
        doc["scroll"].append({"dir": "down", "step": i + 1, "diff_vs_top": round(d, 2),
                              "shot": save(cur, f"scroll_down{i}")})
        log(f"下滑{i + 1}: 与顶部差异={d:.1f}")
    for i in range(4):
        io.wheel(3, [0.80, 0.45], 0.8)
    back = io.shot()
    doc["scroll_back"] = save(back, "scroll_back_top")
    log("已滚回顶部")

    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    print("saved:", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
