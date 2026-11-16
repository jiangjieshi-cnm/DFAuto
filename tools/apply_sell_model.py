# -*- coding: utf-8 -*-
"""把 2026-11-15 05:00 实机探测结果写入 data/sell_page_model.json / ui_click_map.json / ui_network.json."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
now = datetime.now().isoformat(timespec="seconds")

sell_model = {
    "version": 1,
    "generated_at": now,
    "client_size": [960, 540],
    "source": "2026-11-15 04:30-05:00 实机探测；tools/sell_probe_live.py / sell_cat_shot2.py / sell_ttv_probe.py",
    "entry": "交易行(0.371,0.051) → 出售 tab(0.169,0.103)",
    "tabs": {"购买": [0.102, 0.103], "出售": [0.169, 0.103], "交易记录": [0.237, 0.103]},
    "left_panel": {
        "上架数量_label": [0.077, 0.141],
        "上架数量_plus": [0.12, 0.141],
        "可领取提示": [0.418, 0.143],
        "listing_card": {"name": [0.085, 0.178], "countdown": [0.399, 0.196],
                         "查看": [0.392, 0.226], "下架": [0.391, 0.262], "unit_price": [0.27, 0.287]},
        "empty_slots_y": [0.376, 0.505, 0.635, 0.766, 0.898],
    },
    "category_strip": {
        "x": 0.627,
        "icons_y": [0.211, 0.274, 0.348, 0.396, 0.459, 0.511, 0.585, 0.656],
        "note": "容器分类图标条，可滚动；图标带 I/II/IV 罗马数字 + ⚙ 徽标；点击后 tooltip 显示分类名",
        "tooltip_roi": [0.57, 0.20, 0.67, 0.36],
    },
    "grid": {"x0": 0.6428, "y0": 0.1671, "cw": 0.03386, "ch": 0.06019, "cols": 10, "rows": 8,
             "cell_px": 32.5, "scrollbar_x": 0.986,
             "filled_rule": "cell_bgr.std() > 14",
             "cell_parts": ["图标(约28px)", "左上名称小字(约5px,OCR不可读)", "右下数量徽标(白粗体2-3位)"]},
    "form": {
        "open_by": "单击非空且未上架 cell → 中央弹出上架物品表单，背景变暗",
        "anchors": {
            "上架物品": [0.203, 0.204],
            "在售最低价": [0.255, 0.218],
            "成交价图": [0.246, 0.235, 0.505, 0.395],
            "物品图标": [0.69, 0.29],
            "出售数量": [0.606, 0.286],
            "数量滑条": [0.60, 0.296, 0.76, 0.296],
            "使用售位": [0.786, 0.286],
            "参考价格": [0.604, 0.307],
            "价格输入框": [0.685, 0.316],
            "预期收入": [0.635, 0.335],
            "上架按钮_禁止盲点": [0.675, 0.371],
            "ESC提示": [0.49, 0.872],
        },
        "fields": {
            "在售最低价": "市场最低挂单价，决策核心",
            "参考价格": "系统建议价",
            "预期收入": "到手金额 = 上架价×数量 − 全部扣费",
            "出售数量": "当前/上限",
            "使用售位": "已用/可用售位",
        },
        "fee_examples": [
            {"item": "高级护具维修组合", "unit_price": 163386, "qty": 1,
             "expected_income": 140501, "deduct": 0.140},
            {"item": ".300 BLK TTV", "unit_price": 7027, "qty": 60,
             "expected_income": 360431, "deduct": 0.145},
        ],
        "fee_rule": "不要硬编码；fee_rate = 1 - 预期收入/(参考价格×数量)；判断用 预期收入/数量 与成本比较",
    },
    "safety": {
        "escape_rule": "只有 OCR 到「上架物品」才允许按 ESC；无表单时 ESC 会退出整个交易行",
        "forbidden": ["点击上架按钮(0.675,0.371) 视为提交，必须显式 confirm"],
        "unsellable_probe": "点击后 3s 内无「上架物品」→ 判为不可售/已上架，标记 skip，不重试、不 ESC",
    },
    "provenance": {
        "grid_geometry": "_shots/sell_research/grid_overlay2.png (10x8 叠加验证)",
        "cell_zoom": "_shots/sell_ttv/row0_cells_8x.png",
        "form_shot": "_shots/sell_cat/click_col3_044309.png",
        "category_strip": "_shots/sell_ttv/cat_strip_5x.png",
    },
}
(ROOT / "data" / "sell_page_model.json").write_text(
    json.dumps(sell_model, ensure_ascii=False, indent=1), encoding="utf-8")
print("wrote data/sell_page_model.json")

p = ROOT / "data" / "ui_click_map.json"
m = json.loads(p.read_text(encoding="utf-8"))
m["screens"]["sell_page"] = {
    "layer": 2,
    "entry": sell_model["entry"],
    "anchors": {
        "出售tab": [0.169, 0.103], "购买tab": [0.102, 0.103], "交易记录tab": [0.237, 0.103],
        "上架数量": [0.077, 0.141], "可领取": [0.418, 0.143],
        "上架按钮_禁止盲点": [0.675, 0.371],
        "上架物品标题": [0.203, 0.204],
        "在售最低价": [0.255, 0.218], "参考价格": [0.604, 0.307],
        "预期收入": [0.635, 0.335], "出售数量": [0.606, 0.286], "使用售位": [0.786, 0.286],
    },
    "category_icons_y": sell_model["category_strip"]["icons_y"],
    "grid": {"x0": 0.6428, "y0": 0.1671, "cw": 0.03386, "ch": 0.06019, "cols": 10, "rows": 8},
    "note": "详见 data/sell_page_model.json 与 docs/sell_ui_research.md；ESC 在无表单时会退出交易行",
}
p.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
print("updated ui_click_map.json screens.sell_page")

p2 = ROOT / "data" / "ui_network.json"
n = json.loads(p2.read_text(encoding="utf-8"))
n["nodes"]["tradehall_sell"].update({
    "signature": ["上架数量"],
    "min_hits": 1,
    "negative": ["在售最低价", "预期收入"],
    "anchors": {"出售tab": [0.169, 0.103], "购买tab": [0.102, 0.103],
                "上架数量": [0.077, 0.141]},
    "grid": {"x0": 0.6428, "y0": 0.1671, "cw": 0.03386, "ch": 0.06019, "cols": 10, "rows": 8},
    "note": "交易行-出售：左栏上架槽位 + 右栏容器分类条(10x8 网格)。无表单时 ESC 会退出交易行",
})
n["nodes"]["market_sell_dialog"].update({
    "signature": ["上架物品", "出售数量", "预期收入", "使用售位"],
    "min_hits": 2,
    "anchors": {"上架物品": [0.203, 0.204], "在售最低价": [0.255, 0.218],
                "参考价格": [0.604, 0.307], "预期收入": [0.635, 0.335],
                "出售数量": [0.606, 0.286], "使用售位": [0.786, 0.286],
                "上架按钮_禁止盲点": [0.675, 0.371]},
    "note": "上架物品表单（ESC 关闭；上架按钮=提交，未经确认禁止点击）",
})
p2.write_text(json.dumps(n, ensure_ascii=False, indent=1), encoding="utf-8")
print("updated ui_network.json sell nodes")
