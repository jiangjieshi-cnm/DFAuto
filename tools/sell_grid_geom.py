# -*- coding: utf-8 -*-
"""从出售页截图里用 CV 求仓库网格的容器框与 8 列 × N 行 cell 几何."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SHOT = ROOT / "_shots" / "live_bus" / "shots" / "035413_933_sell_ammo_again.png"
OUT = ROOT / "data" / "sell_grid_geometry.json"


def main() -> int:
    img = cv2.imread(str(SHOT))
    h, w = img.shape[:2]
    print("image", w, h)
    # 右半区
    x0, y0 = int(0.60 * w), int(0.08 * h)
    roi = img[y0:h, x0:w]
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    # 网格容器一般是较亮的细边框：先阈值化找高亮线
    bright = (gray > 70).astype(np.uint8) * 255
    # 找最大轮廓
    contours, _ = cv2.findContours(bright, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cands = []
    for c in contours:
        x, y, cw, ch = cv2.boundingRect(c)
        area = cw * ch
        if cw > 200 and ch > 200 and cw < roi.shape[1] and ch < roi.shape[0]:
            cands.append((area, x, y, cw, ch))
    cands.sort(reverse=True)
    print("候选容器框:", cands[:5])
    geo: dict = {"source": str(SHOT.relative_to(ROOT)), "image": [w, h], "containers": []}
    if cands:
        _, bx, by, bw, bh = cands[0]
        gx0 = (x0 + bx) / w
        gy0 = (y0 + by) / h
        gx1 = (x0 + bx + bw) / w
        gy1 = (y0 + by + bh) / h
        geo["grid_bbox"] = [round(gx0, 4), round(gy0, 4), round(gx1, 4), round(gy1, 4)]
        # 网格内容区：去掉顶部标题行（约 0.04 高）
        top_pad = 0.035
        geo["content_bbox"] = [round(gx0, 4), round(gy0 + (gy1 - gy0) * top_pad, 4),
                               round(gx1, 4), round(gy1, 4)]
        # 8 列；行数由高度/宽度比推断（cell 近似正方形）
        cols = 8
        cell_w = (gx1 - gx0) / cols
        cell_h = cell_w * (w / h)  # 归一化下等高需换算
        rows = max(1, round(((gy1 - gy0) * h) / ((cell_w * w))))
        geo["cols"] = cols
        geo["rows_est"] = rows
        geo["cell_size_norm"] = [round(cell_w, 4), round(((gy1 - gy0)) / rows, 4)]
        print("grid_bbox:", geo["grid_bbox"], "cols=8 rows≈", rows,
              "cell_norm=", geo["cell_size_norm"])
        # 保存每颗 cell 的裁剪图制成 montage，便于人工核对
        cb = geo["content_bbox"]
        cell_wp = bw / cols
        cell_hp = bh * (1 - top_pad) / rows
        montage = []
        for r in range(rows):
            row = []
            for c in range(cols):
                cx0 = int(bx + c * cell_wp)
                cy0 = int(by + bh * top_pad + r * cell_hp)
                cell = roi[cy0:cy0 + int(cell_hp), cx0:cx0 + int(cell_wp)]
                if cell.size == 0:
                    continue
                cell = cv2.resize(cell, (80, 80))
                row.append(cell)
            if row:
                montage.append(np.hstack(row))
        if montage:
            m = np.vstack(montage)
            p = ROOT / "_shots" / "sell_research" / "grid_montage.png"
            p.parent.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(p), m)
            geo["montage"] = str(p.relative_to(ROOT))
            print("montage:", p)
    OUT.write_text(json.dumps(geo, ensure_ascii=False, indent=1), encoding="utf-8")
    print("saved", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
