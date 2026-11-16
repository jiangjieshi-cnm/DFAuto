# -*- coding: utf-8 -*-
"""按用户指定物品（用户截图红框）做一次真实上架验证（用户已授权：尝试卖这个做验证）。

流程：模板匹配在实时仓库里定位该物品 → 点开「上架物品」表单 → 读字段
     → 数量滑条右端点到全选（若堆叠>1）→ 价格「−」点 1 次 → 复核预期收入
     → 点「上架」（唯一提交点）→ 复核「上架数量」+1 与左栏新卡片。

输出：data/sell_verify_one.json + _shots/sell_verify/
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from dfauto.fastio import FastAgentIO  # noqa: E402
from dfauto.sellflow import FORM_ANCHORS, LIST_BTN, SellFlow, _amount  # noqa: E402
from dfauto.submit_guard import BypassBlocked, guard_legacy_submit  # noqa: E402

OUT = ROOT / "data" / "sell_verify_one.json"
SHOTS = ROOT / "_shots" / "sell_verify"
USER_SHOT = ROOT / "_shots" / "user_batch_sell" / "img3_target_red_box.png"
RED_BOX = (805, 372, 880, 432)          # 用户标注红框
ICON_CROP = (812, 380, 858, 420)        # 红框内物品图标（避开红边）


def save(img, tag: str) -> str:
    SHOTS.mkdir(parents=True, exist_ok=True)
    p = SHOTS / f"{tag}_{datetime.now().strftime('%H%M%S')}.png"
    cv2.imwrite(str(p), img)
    return str(p.relative_to(ROOT))


def read_listed(io, flow, img) -> dict:
    """读左栏：上架数量 与 卡片列表。"""
    left = io.ocr(img, roi=(0.0, 0.10, 0.60, 0.95), scale=2.0)
    txt = "".join(z["text"] for z in left)
    listed = None
    if "上架数量" in txt:
        import re
        m = re.search(r"上架数量\s*(\d+)\s*/\s*(\d+)", txt)
        if not m:
            m = re.search(r"上架数量(\d+)[/／](\d+)", txt)
        if m:
            listed = (int(m.group(1)), int(m.group(2)))
    return {"listed": listed, "text": txt[:300]}


def main() -> int:
    doc: dict = {"generated_at": datetime.now().isoformat(timespec="seconds"), "steps": []}
    io = FastAgentIO()
    io.refresh_rect()
    flow = SellFlow(io)
    if not flow.ensure_sell():
        print("无法到达出售页")
        return 2
    img = io.shot()
    before = read_listed(io, flow, img)
    doc["before"] = before
    print("上架数量(before):", before["listed"])

    # 1) 模板匹配定位用户指定的物品
    user = cv2.imread(str(USER_SHOT))
    if user is None:
        print("缺少用户截图")
        return 3
    x0, y0, x1, y1 = ICON_CROP
    tpl = user[y0:y1, x0:x1]
    h, w = img.shape[:2]
    gx0, gy0 = int(0.63 * w), int(0.16 * h)
    gx1, gy1 = int(0.99 * w), int(0.96 * h)
    grid = img[gy0:gy1, gx0:gx1]
    hits = []
    for s in (0.85, 0.9, 0.95, 1.0, 1.05, 1.1):
        t = cv2.resize(tpl, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        if t.shape[0] > grid.shape[0] or t.shape[1] > grid.shape[1]:
            continue
        res = cv2.matchTemplate(grid, t, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(res)
        hits.append((float(mx), s, loc))
    hits.sort(reverse=True)
    best_score, best_s, (bx, by) = hits[0]
    target = ((gx0 + bx + tpl.shape[1] * best_s / 2) / w,
              (gy0 + by + tpl.shape[0] * best_s / 2) / h)
    doc["locate"] = {"score": round(best_score, 3), "scale": best_s,
                     "target": [round(target[0], 4), round(target[1], 4)]}
    print(f"定位：score={best_score:.3f} scale={best_s} 目标=({target[0]:.4f},{target[1]:.4f})")
    save(img, "before_locate")
    if best_score < 0.55:
        print("模板匹配分数过低，放弃（避免卖错物品）")
        OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        return 4

    # 2) 点开表单
    io.click(target[0], target[1], 1.9)
    fimg = io.shot()
    if not flow.form_open(fimg):
        print("表单未打开（可能不可售/已上架）")
        doc["steps"].append({"action": "open_form", "ok": False, "shot": save(fimg, "no_form")})
        OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        return 5
    f0 = flow.read_form(fimg)
    doc["steps"].append({"action": "open_form", "ok": True,
                         "fields": f0.to_dict() if f0 else None, "shot": save(fimg, "form_open")})
    print("表单：", f0.to_dict() if f0 else None)

    # 3) 全选（堆叠>1 时点数量滑条右端）
    clicks = 0
    f = f0
    while f and not f.selected_all and clicks < 3:
        io.click(*FORM_ANCHORS["数量滑块右端"], 0.7)
        clicks += 1
        fimg = io.shot()
        f = flow.read_form(fimg)
        doc["steps"].append({"action": f"qty_slider#{clicks}",
                             "qty": [f.qty, f.qty_max] if f else None,
                             "shot": save(fimg, f"qty{clicks}")})
        print(f"  全选点击{clicks}: qty={f.qty}/{f.qty_max} all={f.selected_all}" if f else "  读取失败")

    # 4) 价格「−」一档
    io.click(*FORM_ANCHORS["价格减"], 0.8)
    fimg = io.shot()
    f2 = flow.read_form(fimg)
    doc["steps"].append({"action": "price_minus", "fields": f2.to_dict() if f2 else None,
                         "shot": save(fimg, "price_minus")})
    print("压价后：", f2.to_dict() if f2 else None)

    # 5) 提交前安全检查
    if not f2 or not f2.expected_income or f2.expected_income <= 0:
        print("预期收入异常，不提交")
        flow.close_form()
        OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        return 6
    if not f2.selected_all:
        print(f"未全选（{f2.qty}/{f2.qty_max}），不提交")
        flow.close_form()
        OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        return 7

    # 6) 上架（唯一提交点）
    try:
        guard_legacy_submit("T03", "sell", "market_sell", dry_run=False)
    except BypassBlocked as exc:
        print(f"提交被安全守卫阻断（未点击上架）：{exc}")
        flow.close_form()
        return 8
    io.click(*LIST_BTN, 2.6)
    after_img = io.shot()
    after = read_listed(io, flow, after_img)
    doc["after"] = after
    doc["submitted"] = True
    doc["shot_after"] = save(after_img, "after_submit")
    print("上架数量(after):", after["listed"])
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    ok = bool(after["listed"] and before["listed"] and after["listed"][0] == before["listed"][0] + 1)
    doc["verified"] = ok
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    print("验证:", "成功（上架数量+1）" if ok else "未确认（看截图）")
    print("json:", OUT)
    return 0 if ok else 0


if __name__ == "__main__":
    raise SystemExit(main())
