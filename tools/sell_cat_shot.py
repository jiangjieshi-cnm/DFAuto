# -*- coding: utf-8 -*-
"""出售页分类条逐一截图（便于人工判读每个分类图标对应什么），并保存 tooltip 裁剪."""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from dfauto.fastio import FastAgentIO  # noqa: E402

SHOTS = ROOT / "_shots" / "sell_cat2"
CAT_XS = [0.625, 0.628, 0.631]
CAT_YS = [0.185, 0.215, 0.245, 0.275, 0.300, 0.330, 0.360, 0.390, 0.420, 0.450,
          0.480, 0.510, 0.540, 0.570]


def save(img, tag) -> str:
    SHOTS.mkdir(parents=True, exist_ok=True)
    p = SHOTS / f"{tag}.png"
    cv2.imwrite(str(p), img)
    return str(p)


def main() -> int:
    io = FastAgentIO()
    io.refresh_rect()
    io.ensure_foreground()
    thumbs = []
    for y in CAT_YS:
        io.click(0.627, y, 1.2)
        img = io.shot()
        save(img, f"y{int(y * 1000):03d}")
        # 网格缩略（内容）+ 左侧 tooltip 区域
        h, w = img.shape[:2]
        g = img[int(0.16 * h):int(0.66 * h), int(0.63 * w):int(0.98 * w)]
        g = cv2.resize(g, (200, 140))
        cv2.putText(g, f"y={y:.3f}", (4, 14), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 255, 0), 1)
        thumbs.append(g)
        tool = img[int(0.14 * h):int(0.34 * h), int(0.54 * w):int(0.68 * w)]
        if tool.size:
            save(cv2.resize(tool, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC), f"tooltip_y{int(y * 1000):03d}")
    rows = []
    for i in range(0, len(thumbs), 4):
        chunk = thumbs[i:i + 4]
        while len(chunk) < 4:
            chunk.append(np.zeros_like(thumbs[0]))
        rows.append(np.hstack(chunk))
    mont = np.vstack(rows)
    p = SHOTS / "categories_montage.png"
    cv2.imwrite(str(p), mont)
    print("montage:", p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
