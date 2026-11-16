# -*- coding: utf-8 -*-
"""按用户 2026-11-15 12:51 讲解 + 截图实测，修正仓库网格(9列)与批量出售表单锚点.

数据来源：
  * 用户两张截图（_shots/user_batch_sell/img1_warehouse_9cols.png / img2_dialog_marks.png，原生 960x540）
  * 红框标注像素定位 + OCR 文字框（96% 置信）
  * 用户口述流程：点格子→数量滑条右端连点2次→核对左上「出售数量 n/n」→价格「−」点1次→上架
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
now = datetime.now().isoformat(timespec="seconds")

GRID9 = {"x0": 0.6433, "y0": 0.1671, "cw": 0.03386, "ch": 0.06019,
         "cols": 9, "rows": 0, "rows_dynamic": True, "rows_typical": [8, 9, 10],
         "slot_px": 32.5, "right_edge_x": 0.9480,
         "note": "仓库=9竖排格子；横排数随拓展箱变化；物品可占多格（护甲2x2、步枪约4x2），"
                 "1x1 物品（弹药/材料）与格子对齐。空槽 std<10，非空 std>14。"}

FORM = {
    "open_by": "单击仓库中物品格（多格物品点其图标中心）→ 中央弹出「上架物品」表单，背景变暗",
    "anchors": {
        "上架物品": [0.2354, 0.2339],
        "在售最低价": [0.2898, 0.3143],
        "我的挂单_挂单数": [0.5219, 0.3138],
        "物品名称": [0.6247, 0.3040],
        "出售数量": [0.6061, 0.4830],          # 左上核对点：应显示 n/n
        "使用售位": [0.7555, 0.4826],
        "数量减": [0.5875, 0.5204],
        "数量滑条轨道": [0.607, 0.517, 0.757, 0.517],
        "数量滑块右端": [0.7547, 0.5194],       # 用户红框②：连点 2 次到全选
        "数量加": [0.7760, 0.5204],
        "参考价格": [0.6568, 0.5603],
        "价格输入框": [0.6830, 0.5960],
        "价格减": [0.5880, 0.5972],             # 用户红框③：点 1 次（压价一档）
        "价格加": [0.7760, 0.5963],
        "预期收入": [0.6996, 0.6469],
        "上架按钮_禁止盲点": [0.6820, 0.6930],   # 修正：之前误存 0.371
        "ESC提示": [0.49, 0.872],
    },
    "fields": {
        "在售最低价": "市场最低挂单价（决策核心）",
        "参考价格": "系统建议价",
        "预期收入": "到手金额 = 上架价×数量 − 全部扣费",
        "出售数量": "当前/上限；=上限 即已全选（批量出售前必须核对）",
        "使用售位": "已用/可用售位",
    },
    "fee_examples": [
        {"item": "高级护具维修组合", "unit_price": 163386, "qty": 1, "expected_income": 140501, "deduct": 0.140},
        {"item": ".300 BLK TTV", "unit_price": 7027, "qty": 60, "expected_income": 360431, "deduct": 0.145},
        {"item": "FS复合防弹衣(全新)", "unit_price": 437953, "qty": 1, "expected_income": 380580, "deduct": 0.131},
        {"item": ".300 BLK TTV(制造页)", "unit_price": 2831, "qty": 1, "expected_income": 2460, "deduct": 0.131},
    ],
    "fee_rule": "扣费 13.1%~14.5% 浮动；不要硬编码，用 1-预期收入/(参考价格×数量) 现算，决策用 预期收入/数量",
}

BATCH = {
    "name": "批量出售（整堆一次上架）",
    "source": "用户 2026-11-15 12:51 口述 + 截图红框标注",
    "precondition": "仓库已自整理，同种物品堆叠在同一格（如 3 批次精英防弹背心叠在同一格）",
    "steps": [
        {"n": 1, "action": "点击仓库目标物品格", "target": "cell", "note": "多格物品点图标中心"},
        {"n": 2, "action": "等待表单出现（~1.8s），OCR 核对「上架物品」", "target": "form"},
        {"n": 3, "action": "点数量滑条右端（滑块）连点 2 次", "target": "数量滑块右端"},
        {"n": 4, "action": "核对左上「出售数量 n/n」，n==上限 表示全选成功", "target": "出售数量",
         "note": "用户原话：右边连点2次后识别左上『出售商品n/n』则成功全选"},
        {"n": 5, "action": "点价格「−」1 次（比在售最低价低一档）", "target": "价格减"},
        {"n": 6, "action": "核对 预期收入（到手价）达到闸门", "target": "预期收入"},
        {"n": 7, "action": "点「上架」（提交；需显式授权）", "target": "上架按钮_禁止盲点"},
    ],
    "safety": [
        "第 4 步核对失败（数量未到上限）就不许进入第 7 步",
        "点「−」只改价不提交；ESC 可安全关闭表单",
        "无表单时 ESC 会退出整个交易行（不要盲按）",
    ],
}

# ---- sell_page_model.json ----
mp = ROOT / "data" / "sell_page_model.json"
m = json.loads(mp.read_text(encoding="utf-8"))
m["generated_at"] = now
m["revision"] = m.get("revision", 1) + 1
m["grid"] = GRID9
m["warehouse"] = {
    "structure": "右侧『请选择要上架的道具』面板 = 仓库本体；9 竖排格子，横向排数随拓展箱变化",
    "multi_slot": "物品可占多格：护甲约 2x2、步枪约 4x2、1x1 弹药/材料与格子对齐",
    "auto_sorted": "仓库自整理后，同种物品堆叠在同一格（用户用两个常驻格放三批次精英防弹背心）",
    "click": "点击物品格打开「上架物品」表单；整堆数量在表单里用数量滑条/± 调整",
    "batch_sell": BATCH,
}
m["form"] = FORM
mp.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
print("updated data/sell_page_model.json")

# ---- ui_click_map.json ----
cp = ROOT / "data" / "ui_click_map.json"
cm = json.loads(cp.read_text(encoding="utf-8"))
sp = cm["screens"]["sell_page"]
sp["grid"] = {k: GRID9[k] for k in ("x0", "y0", "cw", "ch", "cols")}
sp["grid_note"] = "9 竖排；横排数随拓展箱变化；rows_dynamic=True"
sp["anchors"].update({
    "上架物品标题": FORM["anchors"]["上架物品"],
    "在售最低价": FORM["anchors"]["在售最低价"],
    "出售数量": FORM["anchors"]["出售数量"],
    "使用售位": FORM["anchors"]["使用售位"],
    "参考价格": FORM["anchors"]["参考价格"],
    "价格输入框": FORM["anchors"]["价格输入框"],
    "预期收入": FORM["anchors"]["预期收入"],
    "数量滑块右端": FORM["anchors"]["数量滑块右端"],
    "数量减": FORM["anchors"]["数量减"],
    "数量加": FORM["anchors"]["数量加"],
    "价格减": FORM["anchors"]["价格减"],
    "价格加": FORM["anchors"]["价格加"],
    "上架按钮_禁止盲点": FORM["anchors"]["上架按钮_禁止盲点"],
})
sp["batch_sell"] = BATCH["steps"]
cp.write_text(json.dumps(cm, ensure_ascii=False, indent=1), encoding="utf-8")
print("updated ui_click_map.json sell_page")

# ---- ui_network.json ----
np_ = ROOT / "data" / "ui_network.json"
nm = json.loads(np_.read_text(encoding="utf-8"))
nm["nodes"]["tradehall_sell"]["grid"] = {k: GRID9[k] for k in ("x0", "y0", "cw", "ch", "cols")}
nm["nodes"]["tradehall_sell"]["note"] = (
    "交易行-出售：左栏上架槽位 + 右栏仓库（9 竖排格子，排数随拓展箱变化，物品可占多格）。"
    "无表单时 ESC 会退出交易行")
nm["nodes"]["market_sell_dialog"]["anchors"] = {
    "上架物品": FORM["anchors"]["上架物品"],
    "在售最低价": FORM["anchors"]["在售最低价"],
    "出售数量": FORM["anchors"]["出售数量"],
    "使用售位": FORM["anchors"]["使用售位"],
    "参考价格": FORM["anchors"]["参考价格"],
    "预期收入": FORM["anchors"]["预期收入"],
    "数量滑块右端": FORM["anchors"]["数量滑块右端"],
    "价格减": FORM["anchors"]["价格减"],
    "上架按钮_禁止盲点": FORM["anchors"]["上架按钮_禁止盲点"],
}
nm["nodes"]["market_sell_dialog"]["batch_sell"] = BATCH["steps"]
np_.write_text(json.dumps(nm, ensure_ascii=False, indent=1), encoding="utf-8")
print("updated ui_network.json")
