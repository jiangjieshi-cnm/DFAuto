# -*- coding: utf-8 -*-
"""出售页：定位弹药分类 → 模板匹配找 TTV 格子 → 点开「上架物品」表单读取字段（绝不点“上架”）.

产出 data/sell_ttv_probe.json + 证据截图。
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from dfauto.fastio import FastAgentIO  # noqa: E402

SHOTS = ROOT / "_shots" / "sell_ttv"
OUT = ROOT / "data" / "sell_ttv_probe.json"
GRID = {"x0": 0.6428, "y0": 0.1671, "cw": 0.03386, "ch": 0.06019, "cols": 10, "rows": 8}
AMMO_YS = [0.360, 0.372, 0.345]


def now() -> str:
    return datetime.now().strftime("%H%M%S")


def save(img, tag) -> str:
    SHOTS.mkdir(parents=True, exist_ok=True)
    p = SHOTS / f"{tag}_{now()}.png"
    cv2.imwrite(str(p), img)
    return str(p.relative_to(ROOT))


def blob(lines) -> str:
    return "".join(z["text"] for z in lines)


def ensure_sell(io) -> bool:
    io.ensure_foreground()
    for _ in range(10):
        img = io.shot()
        top = blob(io.ocr(img, roi=(0.0, 0.0, 1.0, 0.13), scale=2.0))
        left = blob(io.ocr(img, roi=(0.0, 0.10, 0.60, 0.95), scale=2.0))
        if "上架数量" in top or "上架数量" in left:
            return True
        if "购买" in top and "出售" in top:
            io.click(0.169, 0.103, 1.8)
            continue
        if "交易行" in top:
            io.click(0.371, 0.051, 2.0)
            continue
        return False
    return False


def form_visible(io, img) -> tuple[bool, dict]:
    lines = io.ocr(img, scale=2.0)
    b = blob(lines)
    if "上架物品" not in b:
        return False, {}
    fields = {}
    anchors = {}
    for z in lines:
        t = z["text"]
        for k in ("上架物品", "在售最低价", "参考价格", "预期收入", "出售数量", "使用售位", "上架"):
            if k in t and k not in anchors:
                anchors[k] = [round(z["x"], 4), round(z["y"], 4), t]
        m = re.search(r"(\d[\d,]{2,})", t)
        if m:
            key = t[:4]
            fields.setdefault(key, []).append(m.group(1))
    return True, {"anchors": anchors, "lines": [z["text"] for z in lines]}


def find_ttv_cells(img, tpl) -> list[dict]:
    h, w = img.shape[:2]
    x0 = int(GRID["x0"] * w)
    y0 = int(GRID["y0"] * h)
    x1 = int(0.985 * w)
    y1 = int((GRID["y0"] + GRID["rows"] * GRID["ch"]) * h)
    grid = img[y0:y1, x0:x1]
    out = []
    for s in (0.85, 0.9, 0.95, 1.0, 1.05, 1.1):
        t = cv2.resize(tpl, None, fx=s, fy=s)
        if t.shape[0] > grid.shape[0] or t.shape[1] > grid.shape[1]:
            continue
        res = cv2.matchTemplate(grid, t, cv2.TM_CCOEFF_NORMED)
        ys, xs = np.where(res >= 0.62)
        for yy, xx in zip(ys, xs):
            out.append({"score": round(float(res[yy, xx]), 3),
                        "x": round((x0 + xx + t.shape[1] / 2) / w, 4),
                        "y": round((y0 + yy + t.shape[0] / 2) / h, 4)})
    out.sort(key=lambda d: -d["score"])
    kept = []
    for b in out:
        if all(abs(b["x"] - k["x"]) > GRID["cw"] * 0.7 or abs(b["y"] - k["y"]) > GRID["ch"] * 0.7
               for k in kept):
            kept.append(b)
    return kept[:8]


def cell_zoom(img, cx, cy, tag) -> str:
    h, w = img.shape[:2]
    hw, hh = int(GRID["cw"] * w * 0.55), int(GRID["ch"] * h * 0.55)
    px, py = int(cx * w), int(cy * h)
    crop = img[py - hh:py + hh, px - hw:px + hw]
    big = cv2.resize(crop, None, fx=10, fy=10, interpolation=cv2.INTER_LANCZOS4)
    return save(big, tag)


def main() -> int:
    io = FastAgentIO()
    io.refresh_rect()
    if not ensure_sell(io):
        print("FAIL ensure_sell")
        return 2
    doc: dict = {"generated_at": datetime.now().isoformat(timespec="seconds"), "attempts": []}

    # TTV 图标模板（来自 035413 弹药出售页 row0 col1，26px 原生裁剪）
    tpl_path = ROOT / "_shots" / "sell_research" / "ttv_tpl_native.png"
    if tpl_path.exists():
        tpl = cv2.imread(str(tpl_path))
    else:
        src = cv2.imread(str(ROOT / "_shots" / "live_bus" / "shots" / "035413_933_sell_ammo_again.png"))
        h, w = src.shape[:2]
        cx = int((GRID["x0"] + 1.5 * GRID["cw"]) * w)
        cy = int((GRID["y0"] + 0.5 * GRID["ch"]) * h)
        hw = hh = 12
        tpl = src[cy - hh:cy + hh, cx - hw:cx + hw]
        cv2.imwrite(str(tpl_path), tpl)
    print("tpl", tpl.shape)

    found = None
    for y in AMMO_YS:
        io.click(0.627, y, 1.4)
        img = io.shot()
        matches = find_ttv_cells(img, tpl)
        doc["attempts"].append({"cat_y": y, "shot": save(img, f"cat{y:.3f}".replace(".", "")),
                                "matches": matches[:5]})
        print(f"cat_y={y}: TTV 候选 {len(matches)} 个；前3={matches[:3]}")
        if len(matches) >= 3:
            found = (y, img, matches)
            break
    if not found:
        print("未找到 TTV 格子（可能分类不对或库存为空）")
        OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        return 3

    y, img, matches = found
    doc["category_y"] = y
    doc["ttv_matches"] = matches
    # 逐个点开前 3 个匹配，读取表单
    for i, m in enumerate(matches[:3]):
        io.click(m["x"], m["y"], 1.8)
        shot = io.shot()
        ok, info = form_visible(io, shot)
        rec = {"match": m, "form": ok, "info": info,
               "zoom": cell_zoom(img, m["x"], m["y"], f"ttv_cell{i}"),
               "shot_form": save(shot, f"form{i}")}
        doc.setdefault("probes", []).append(rec)
        print(f"TTV cell{i} form={ok} anchors={info.get('anchors')}")
        if ok:
            io.key("esc", 1.0)
            chk = io.shot()
            still, _ = form_visible(io, chk)
            if still:
                io.key("esc", 1.0)
                print("  ESC 未关闭，补按一次")
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    print("saved", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
