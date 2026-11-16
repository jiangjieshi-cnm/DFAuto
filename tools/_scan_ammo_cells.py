# -*- coding: utf-8 -*-
"""逐格单击弹药列表，读取 tooltip 识别 .300 BLK TTV 堆。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from live_cli import send  # noqa: E402

COLS = [0.665, 0.710, 0.755, 0.800, 0.846, 0.891, 0.936, 0.981]
ROWS = [0.203, 0.270, 0.339, 0.406, 0.468]

for ri, y in enumerate(ROWS):
    for ci, x in enumerate(COLS):
        r = send("click", {"nx": x, "ny": y, "tag": f"cell_{ri}_{ci}", "wait": 0.9}, timeout=240)
        lines = [ln["text"] for ln in (r.get("ocr") or [])]
        hit = [t for t in lines if "TTV" in t.upper() or "300" in t or "BLK" in t.upper()]
        # tooltip 一般出现在格子附近，打印除顶部导航外的全部短文本
        others = [t for t in lines if len(t) <= 22 and t not in
                  ("开始游戏", "仓库", "特战干员", "部门", "交易行", "特勤处", "改枪台",
                   "购买", "出售", "交易记录", "请输入想要查找的商品")]
        print(f"r{ri}c{ci} ({x:.2f},{y:.2f}) hit={hit} all={others[:8]}")
        if hit:
            print("SHOT", r.get("shot"))
            raise SystemExit(0)
