# -*- coding: utf-8 -*-
"""出售页：分类识别 + 弹药分类点击行为观察（只观察，不上架）.

- 分类图标条 x≈0.627，y 依次探测，表头 "请选择要上架的XX" 可 OCR 得到分类名。
- 找到「弹药」分类后，点击第一横排每个非空 cell，截图保存，观察 tooltip / 上架表单。
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from dfauto.fastio import FastAgentIO  # noqa: E402

SHOTS = ROOT / "_shots" / "sell_cat"
GRID = {"x0": 0.6428, "y0": 0.1671, "cw": 0.03386, "ch": 0.06019}
HEADER_ROI = (0.60, 0.128, 0.98, 0.178)
CAT_X = 0.627
CAT_YS = [0.185, 0.243, 0.298, 0.352, 0.407, 0.463, 0.515, 0.565]


def now_ts() -> str:
    return datetime.now().strftime("%H%M%S")


def save(img, tag) -> str:
    SHOTS.mkdir(parents=True, exist_ok=True)
    p = SHOTS / f"{tag}_{now_ts()}.png"
    cv2.imwrite(str(p), img)
    return str(p)


def blob(lines) -> str:
    return "".join(z["text"] for z in lines)


def header_name(io, img) -> str:
    txt = blob(io.ocr(img, roi=HEADER_ROI, scale=3.0))
    return txt


def ensure_sell(io) -> bool:
    """回到 交易行-出售 页。注意：出售页按 ESC 会关闭整个交易行，所以不用 ESC 兜底。"""
    io.ensure_foreground()
    for _ in range(10):
        img = io.shot()
        top = blob(io.ocr(img, roi=(0.0, 0.0, 1.0, 0.13), scale=2.0))
        left = blob(io.ocr(img, roi=(0.0, 0.10, 0.60, 0.95), scale=2.0))
        if "上架数量" in top or "上架数量" in left:
            return True
        if "购买" in top and "出售" in top:      # 交易行购买页 -> 出售 tab
            io.click(0.169, 0.103, 1.5)
            continue
        if "交易行" in top:                      # 特勤处/大厅顶栏 -> 交易行
            io.click(0.371, 0.051, 2.0)
            continue
        if "表情" in blob(io.ocr(img, roi=(0.85, 0.85, 1.0, 1.0), scale=2.0)):
            io.click(0.371, 0.051, 2.0)          # 第一人称特勤处顶栏
            continue
        return False
    return False


def filled_cells(img) -> list[tuple[int, int, float]]:
    h, w = img.shape[:2]
    out = []
    for r in range(8):
        for c in range(10):
            cx = int((GRID["x0"] + (c + 0.5) * GRID["cw"]) * w)
            cy = int((GRID["y0"] + (r + 0.5) * GRID["ch"]) * h)
            hw, hh = int(GRID["cw"] * w * 0.40), int(GRID["ch"] * h * 0.40)
            cell = img[cy - hh:cy + hh, cx - hw:cx + hw]
            if cell.size:
                out.append((r, c, float(cell.std())))
    return out


def main() -> int:
    io = FastAgentIO()
    io.refresh_rect()
    if not ensure_sell(io):
        print("not sell page")
        return 2
    base = io.shot()
    print("base header:", header_name(io, base))
    save(base, "base")

    cats = []
    for y in CAT_YS:
        io.click(CAT_X, y, 1.4)
        img = io.shot()
        name = header_name(io, img)
        cats.append({"y": y, "name": name, "shot": save(img, f"cat_{str(y).replace('.', '')}")})
        print(f"cat y={y}: {name!r}")
        if "弹药" in name:
            # 已定位弹药，继续扫完不影响，但保存该图
            pass

    ammo = next((c for c in cats if "弹药" in c["name"]), None)
    if ammo is None:
        print("未识别到弹药分类；改用网格非空数最多的分类")
        ammo = cats[2] if len(cats) > 2 else cats[0]
    io.click(CAT_X, ammo["y"], 1.5)
    img = io.shot()
    print("弹药页 header:", header_name(io, img))
    save(img, "ammo_page")

    # 点击第一横排前 6 个非空 cell，观察 tooltip / 表单
    cells = [c for c in filled_cells(img) if c[0] == 0 and c[2] > 14]
    print("row0 filled:", [(c[1], round(c[2], 1)) for c in cells])
    h, w = img.shape[:2]
    for (r, c, _s) in cells[:6]:
        cx = (GRID["x0"] + (c + 0.5) * GRID["cw"])
        cy = (GRID["y0"] + (r + 0.5) * GRID["ch"])
        io.click(cx, cy, 1.8)
        shot = io.shot()
        lines = io.ocr(shot, scale=2.0)
        b = blob(lines)
        form = any(k in b for k in ("上架物品", "在售最低价", "参考价格", "预期收入"))
        print(f"cell col{c}: form={form} 头部={[z['text'] for z in lines if z['y'] < 0.20][:6]}")
        save(shot, f"click_col{c}")
        if form:
            for z in lines:
                if any(k in z["text"] for k in ("上架物品", "最低价", "出售数量", "售位", "参考", "收入", "上架")):
                    print("    anchor:", z["text"], round(z["x"], 4), round(z["y"], 4))
            io.key("esc", 1.0)
    io.key("esc", 1.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
