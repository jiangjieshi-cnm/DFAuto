# -*- coding: utf-8 -*-
"""把分类 tooltip 实测结果并入 data/sell_page_model.json."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
mp = ROOT / "data" / "sell_page_model.json"
cp = ROOT / "data" / "sell_categories.json"
m = json.loads(mp.read_text(encoding="utf-8"))
cats = json.loads(cp.read_text(encoding="utf-8"))
m["category_strip"]["observed"] = [
    {"y": c["y"], "tooltip": " ".join(c["tooltip"]), "filled": c["filled"]}
    for c in cats["categories"]
]
m["category_strip"]["note2"] = (
    "2026-11-15 05:14 实测：悬停/点击图标后 tooltip 显示「容器名 件数/容量」；"
    "已识别 中级材料箱(0.211) / 高级医药箱(0.274) / 初级医药箱(0.348) / 高级弹药箱IV(0.396) / 钓鱼扩容箱(末尾)；"
    "图标条本身可滚动，超出范围的 y 会重复命中最后一个图标"
)
mp.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
print("ok")
