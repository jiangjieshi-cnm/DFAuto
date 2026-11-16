# -*- coding: utf-8 -*-
"""从购买页 .300 BLK 网格截图裁剪物品图标模板 → data/templates/

来源截图：`_shots/tpl_build/grid_300blk_050146.png`（2026-11-15 05:01，交易行-购买-.300 BLK）
图标 bbox 由 HSV 饱和度连通域自动定位后人工复核（见 `_shots/tpl_build/icons_auto.png`）。

跨页验证（已通过）：购买页 3D 图标 ×0.45 后，在**出售页**弹药网格里 5 个 TTV 格子全部命中，
score 0.862–0.864（见 docs/sell_ui_research.md §5）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "_shots" / "tpl_build" / "grid_300blk_050146.png"
OUT = ROOT / "data" / "templates"
SELL_SCALE = 0.45          # 购买页图标 → 出售页格子图标 的缩放比（实测）

BOXES = {
    "300BLKTTV": (303, 92, 37, 46),
    "300BLKTAC-TX": (533, 89, 66, 52),
    "300BLKFMJ": (767, 89, 66, 52),
    "300BLKTV": (303, 163, 48, 54),
    "300BLKV-MaX": (533, 169, 66, 52),
}

VERIFY_SELL = ROOT / "_shots" / "live_bus" / "shots" / "035413_933_sell_ammo_again.png"
GRID = {"x0": 0.6428, "y0": 0.1671, "cw": 0.03386, "ch": 0.06019}


def main() -> int:
    img = cv2.imread(str(SRC))
    if img is None:
        print("缺少来源截图:", SRC)
        return 2
    OUT.mkdir(parents=True, exist_ok=True)
    meta = {}
    for name, (x, y, w, h) in BOXES.items():
        icon = img[y:y + h, x:x + w]
        p = OUT / f"{name}.png"
        cv2.imwrite(str(p), icon)
        small = cv2.resize(icon, None, fx=SELL_SCALE, fy=SELL_SCALE, interpolation=cv2.INTER_AREA)
        p2 = OUT / f"{name}_sell.png"
        cv2.imwrite(str(p2), small)
        meta[name] = {"native": str(p.relative_to(ROOT)), "sell_scale": str(p2.relative_to(ROOT)),
                      "native_size": [w, h], "sell_size": [int(w * SELL_SCALE), int(h * SELL_SCALE)]}
        print(f"{name}: {w}x{h} -> {int(w * SELL_SCALE)}x{int(h * SELL_SCALE)}")
    (OUT / "index.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")

    # ---- 自检：用 TTV 模板回匹配旧出售页截图，应命中 5 个格子 ----
    sell = cv2.imread(str(VERIFY_SELL))
    if sell is not None and "300BLKTTV" in BOXES:
        h, w = sell.shape[:2]
        x0, y0 = int(GRID["x0"] * w), int(GRID["y0"] * h)
        x1, y1 = int(0.985 * w), int((GRID["y0"] + 6 * GRID["ch"]) * h)
        grid = sell[y0:y1, x0:x1]
        tpl = cv2.imread(str(OUT / "300BLKTTV.png"))
        hits = []
        for s in (0.40, 0.45, 0.5, 0.55):
            t = cv2.resize(tpl, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
            res = cv2.matchTemplate(grid, t, cv2.TM_CCOEFF_NORMED)
            ys, xs = np.where(res >= 0.75)
            for yy, xx in zip(ys, xs):
                hits.append((round(float(res[yy, xx]), 3),
                             round((x0 + xx + t.shape[1] / 2) / w, 4),
                             round((y0 + yy + t.shape[0] / 2) / h, 4)))
        hits.sort(reverse=True)
        kept = []
        for sc, cx, cy in hits:
            if all(abs(cx - k[1]) > 0.02 or abs(cy - k[2]) > 0.03 for k in kept):
                kept.append((sc, cx, cy))
        print(f"自检：出售页命中 {len(kept)} 个 TTV 格子（期望 5）")
        for k in kept[:6]:
            print(f"   score={k[0]} @({k[1]},{k[2]})")
        meta["_selfcheck_ttv"] = [{"score": k[0], "x": k[1], "y": k[2]} for k in kept]
        (OUT / "index.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
