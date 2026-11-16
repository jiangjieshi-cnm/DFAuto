# -*- coding: utf-8 -*-
"""离线分析出售页截图：cell 组成、图标模板匹配、滚动位移.

输入（已有截图）：
  出售页含弹药网格：_shots/live_bus/shots/035413_933_sell_ammo_again.png
  滚动截图：_shots/sell_research/scroll_down*.png
  购买页 .300 BLK 网格（取 TTV 图标做模板）：235808_220_ammo_300blk.png
输出：data/sell_analyze.json + 证据图 _shots/sell_research/
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SHOTS = ROOT / "_shots"
OUT = ROOT / "data" / "sell_analyze.json"
RES = ROOT / "_shots" / "sell_research"
RES.mkdir(parents=True, exist_ok=True)

GRID = {"x0": 0.625, "y0": 0.157, "cw": 0.0456, "ch": 0.0824, "cols": 8, "rows": 6}


def find(names: list[str]) -> Path | None:
    for n in names:
        p = list(SHOTS.rglob(n))
        if p:
            return p[0]
    return None


def grid_crop(img: np.ndarray) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    h, w = img.shape[:2]
    x0 = int(GRID["x0"] * w)
    y0 = int(GRID["y0"] * h)
    x1 = int((GRID["x0"] + GRID["cols"] * GRID["cw"]) * w)
    y1 = int((GRID["y0"] + GRID["rows"] * GRID["ch"]) * h)
    return img[y0:y1, x0:x1], (x0, y0, x1, y1)


def make_montage(img: np.ndarray) -> dict:
    h, w = img.shape[:2]
    cells = []
    info = []
    for r in range(GRID["rows"]):
        for c in range(GRID["cols"]):
            cx = int((GRID["x0"] + (c + 0.5) * GRID["cw"]) * w)
            cy = int((GRID["y0"] + (r + 0.5) * GRID["ch"]) * h)
            hw = int(GRID["cw"] * w * 0.48)
            hh = int(GRID["ch"] * h * 0.46)
            cell = img[cy - hh:cy + hh, cx - hw:cx + hw]
            if cell.size == 0:
                continue
            hsv = cv2.cvtColor(cell, cv2.COLOR_BGR2HSV)
            filled = float(cell.std()) > 18
            info.append({"r": r, "c": c, "std": round(float(cell.std()), 1),
                         "bright": round(float(hsv[:, :, 2].mean()), 1),
                         "sat": round(float(hsv[:, :, 1].mean()), 1), "filled": filled})
            if filled:
                cells.append(cv2.resize(cell, (80, 80)))
    if cells:
        per_row = 6
        rows = []
        for i in range(0, len(cells), per_row):
            chunk = cells[i:i + per_row]
            while len(chunk) < per_row:
                chunk.append(np.zeros((80, 80, 3), np.uint8))
            rows.append(np.hstack(chunk))
        montage = np.vstack(rows)
        p = RES / "filled_cells_montage.png"
        cv2.imwrite(str(p), montage)
    else:
        p = None
    return {"cells": info, "montage": str(p.relative_to(ROOT)) if p else None}


def ttv_template() -> tuple[np.ndarray | None, str]:
    p = find(["235808_220_ammo_300blk.png"])
    if p is None:
        return None, ""
    img = cv2.imread(str(p))
    h, w = img.shape[:2]
    # 购买页网格：TTV 在 (0.26,0.19) 附近，图标在名字下方
    cx, cy = int(0.26 * w), int(0.205 * h)
    tpl = img[cy - 30:cy + 30, cx - 30:cx + 30]
    tp = RES / "ttv_icon_tpl.png"
    cv2.imwrite(str(tp), tpl)
    return tpl, str(tp.relative_to(ROOT))


def match_template(img: np.ndarray, tpl: np.ndarray) -> dict:
    grid, _ = grid_crop(img)
    best = []
    for scale in (0.5, 0.6, 0.7, 0.8, 0.9, 1.0):
        t = cv2.resize(tpl, None, fx=scale, fy=scale)
        if t.shape[0] > grid.shape[0] or t.shape[1] > grid.shape[1]:
            continue
        res = cv2.matchTemplate(grid, t, cv2.TM_CCOEFF_NORMED)
        # 找局部峰值
        th = 0.55
        ys, xs = np.where(res >= th)
        for y, x in zip(ys, xs):
            best.append({"score": round(float(res[y, x]), 3), "scale": scale,
                         "x": round((GRID["x0"] * img.shape[1] + x + t.shape[1] / 2) / img.shape[1], 4),
                         "y": round((GRID["y0"] * img.shape[0] + y + t.shape[0] / 2) / img.shape[0], 4)})
    best.sort(key=lambda d: -d["score"])
    # 非极大值抑制（按 cell 大小）
    kept = []
    for b in best:
        if all(abs(b["x"] - k["x"]) > GRID["cw"] * 0.6 or abs(b["y"] - k["y"]) > GRID["ch"] * 0.6
               for k in kept):
            kept.append(b)
    return {"matches": kept[:10], "count": len(kept)}


def scroll_metrics(top: Path, scrolled: list[Path]) -> dict:
    a = cv2.imread(str(top))
    if a is None:
        return {}
    ga, _ = grid_crop(a)
    strip = ga[0: int(ga.shape[0] * 0.35), :]  # 顶部 35% 作为模板
    out = []
    for p in scrolled:
        b = cv2.imread(str(p))
        if b is None or b.shape != a.shape:
            continue
        gb, _ = grid_crop(b)
        res = cv2.matchTemplate(gb, strip, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(res)
        dy = loc[1] - 0
        out.append({"shot": p.name, "score": round(float(mx), 3),
                    "dy_px": int(dy), "dy_rows": round(dy / (GRID["ch"] * a.shape[0]), 2)})
    return {"row_pitch_px": round(GRID["ch"] * a.shape[0], 1), "steps": out}


def main() -> int:
    sell = find(["035413_933_sell_ammo_again.png"])
    doc: dict = {"grid": GRID}
    if sell:
        img = cv2.imread(str(sell))
        doc["montage"] = make_montage(img)
        tpl, tp = ttv_template()
        doc["ttv_template"] = tp
        if tpl is not None:
            doc["ttv_match"] = match_template(img, tpl)
        print("filled cells:", sum(1 for c in doc["montage"]["cells"] if c["filled"]))
        if "ttv_match" in doc:
            print("TTV 模板命中:", doc["ttv_match"]["count"],
                  doc["ttv_match"]["matches"][:5])
    # 滚动
    tops = sorted(SHOTS.rglob("scroll_back_top*.png")) or sorted(SHOTS.rglob("sell_page*.png"))
    downs = sorted(SHOTS.rglob("scroll_down*.png"))
    if tops and downs:
        doc["scroll"] = scroll_metrics(tops[-1], downs)
        print("滚动指标:", doc["scroll"])
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    print("saved:", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
