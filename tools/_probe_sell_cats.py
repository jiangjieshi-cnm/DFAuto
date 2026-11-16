# -*- coding: utf-8 -*-
"""探测出售面板左侧分类图标：逐 y 点击并 dump 全部 OCR。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from live_cli import send  # noqa: E402

for y in (0.205, 0.316, 0.366):
    r = send("click", {"nx": 0.627, "ny": y, "tag": f"catp3_{int(y*1000)}", "wait": 3.0},
             timeout=240)
    rows = [(round(ln["center"][1], 2), round(ln["center"][0], 2), ln["text"])
            for ln in (r.get("ocr") or [])]
    print(f"--- y={y:.3f} shot={r.get('shot')}")
    print("   " + " | ".join(f"{t}@({x},{yy})" for yy, x, t in rows))
