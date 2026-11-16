# -*- coding: utf-8 -*-
"""在出售-弹药列表里滚动查找 .300 BLK TTV，并双击打开上架对话框。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from live_cli import send  # noqa: E402

# 关掉当前上架对话框
send("key", {"key": "esc", "tag": "close_list_dlg", "wait": 1.2}, timeout=180)

found = None
for i in range(10):
    r = send("wheel", {"n": -3, "at": [0.78, 0.40], "tag": f"grid_scroll_{i}", "wait": 1.4},
             timeout=240)
    rows = [(ln["center"][0], ln["center"][1], ln["text"]) for ln in (r.get("ocr") or [])]
    hits = [t for x, y, t in rows if "300" in t.upper() or "TTV" in t.upper() or "BLK" in t.upper()]
    print(f"--- scroll {i}: hits={hits}")
    if hits:
        found = (r.get("shot"), rows)
        break

if found:
    print("FOUND SHOT", found[0])
