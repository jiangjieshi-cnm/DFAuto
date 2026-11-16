# -*- coding: utf-8 -*-
"""双击仓库弹药箱，看是否打开内容列表（拓展箱列表）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from live_cli import send  # noqa: E402

# 第一格弹药箱
r1 = send("click", {"nx": 0.659, "ny": 0.194, "tag": "box_click1", "wait": 0.35}, timeout=240)
r2 = send("click", {"nx": 0.659, "ny": 0.194, "tag": "box_dblclick", "wait": 2.5}, timeout=240)
print("SHOT", r2.get("shot"))
for ln in (r2.get("ocr") or []):
    print(round(ln["center"][1], 3), round(ln["center"][0], 3), ln["text"])
