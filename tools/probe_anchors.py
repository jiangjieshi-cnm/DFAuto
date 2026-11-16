# -*- coding: utf-8 -*-
"""验证：大厅「+」锚点 + TAB 进入第一人称特勤处（表情锚点）+ TAB 返回大厅."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "src"))

import cv2  # noqa: E402

from ui_survey import _OCR, blob, cap, key  # noqa: E402

CROP = (0.00, 0.90, 1.00, 1.00)


def crop_ocr(shot: str, tag: str) -> list[dict]:
    img = cv2.imread(shot)
    h, w = img.shape[:2]
    x0, y0, x1, y1 = CROP
    c = img[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]
    out = []
    for ln in _OCR.read(c, scale=3.0):
        bx0, by0, bx1, by1 = ln.box
        cw, ch = c.shape[1], c.shape[0]
        out.append({"text": ln.text, "score": round(float(ln.score), 2),
                    "x": round(x0 + (bx0 + bx1) / 2 / cw * (x1 - x0), 4),
                    "y": round(y0 + (by0 + by1) / 2 / ch * (y1 - y0), 4)})
    return out


def dump(tag: str) -> None:
    lines, shot = cap(tag)
    print(f"\n=== {tag} ===  shot={Path(shot).name}")
    print("  blob:", blob(lines)[:200])
    print("  底栏:", [(round(z['y'], 3), round(z['x'], 3), z['text']) for z in crop_ocr(shot, tag)])


def main() -> int:
    dump("anchor_lobby")
    key("tab", "anchor_tab1", 1.5)
    dump("anchor_specops3d")
    key("tab", "anchor_tab2", 1.5)
    dump("anchor_back_lobby")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
