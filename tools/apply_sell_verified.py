# -*- coding: utf-8 -*-
"""记录 2026-11-15 13:08 实机批量上架验证结果（广角镜头 x2 @60,377）。"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
p = ROOT / "data" / "sell_page_model.json"
d = json.loads(p.read_text(encoding="utf-8"))

d["form"]["controls"] = {
    "qty_select_all": "点数量滑条右端(0.7547,0.5194)，每点一次数量+1；循环点击直到 出售数量 n/n 相等"
                      "（2 件堆叠 1 次即满，3 件才 2 次；不要固定点 2 次）",
    "price_step": "价格「−」一次约 -1.0%（实测 60,987→60,377，-610），用于比在售最低价低一档抢前排",
    "submit": "上架按钮 (0.6820,0.6930)",
}

verified = {
    "at": "2026-11-15 13:08",
    "item": "广角镜头",
    "stack": 2,
    "lowest_price": 60987,
    "listed_price": 60377,
    "expected_income": 104925,
    "fee_rate": 0.1311,
    "result": "成功：上架后左栏出现新卡片 广角镜头 x2 / 23:58:55 / 60,377",
    "note": "上架数量数字仍显示 4/15（未随卡片新增变化）→ 提交成功判据应改为：左栏出现含目标名称+数量+单价的新卡片，不要用上架数量+1",
}
d["batch_sell_verified"] = verified
d.setdefault("safety_notes", []).append(
    "2026-11-15 13:08 实机验证：全选→压价→上架 全流程可用；上架数量读数不能作为提交成功判据"
)
p.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
(ROOT / "data" / "batch_sell_verified.json").write_text(
    json.dumps(verified, ensure_ascii=False, indent=1), encoding="utf-8")
print("updated sell_page_model.json + wrote batch_sell_verified.json")
