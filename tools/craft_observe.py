# -*- coding: utf-8 -*-
"""工作台-制造页「只读观察」：定位页面、抓状态、OCR 字段与配方行（不点任何会开工的按钮）.

输出：_shots/craft_obs/*.png + data/craft_state_obs.json
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from dfauto.fastio import FastAgentIO  # noqa: E402

SHOTS = ROOT / "_shots" / "craft_obs"
OUT = ROOT / "data" / "craft_state_obs.json"
SPECOPS = {"工作台": (0.3037, 0.246), "顶栏特勤处": (0.439, 0.051)}
ENTRY_CRAFT = (0.806, 0.837)
RIGHT_PANEL = (0.30, 0.15, 0.95, 0.95)


def blob(lines) -> str:
    return "".join(z["text"] for z in lines)


def shot(io, tag: str) -> tuple:
    img = io.shot()
    SHOTS.mkdir(parents=True, exist_ok=True)
    p = SHOTS / f"{tag}_{datetime.now().strftime('%H%M%S')}.png"
    cv2.imwrite(str(p), img)
    return img, str(p.relative_to(ROOT))


def main() -> int:
    io = FastAgentIO()
    io.refresh_rect()
    io.ensure_foreground()
    doc: dict = {"generated_at": datetime.now().isoformat(timespec="seconds"), "steps": []}

    # 1) 回到特勤处总览
    for attempt in range(6):
        img = io.shot()
        txt = blob(io.ocr(img, scale=1.6))
        doc["steps"].append({"step": "locate", "attempt": attempt, "ocr_head": txt[:120]})
        if "技术中心" in txt or "制药台" in txt:
            break
        if "交易行" in txt or "仓库" in txt or "开始游戏" in txt:
            io.click(*SPECOPS["顶栏特勤处"], 2.4)
            continue
        if "表情" in blob(io.ocr(img, roi=(0.85, 0.85, 1.0, 1.0), scale=2.0)):
            io.key("tab", 1.6)   # 第一人称特勤处 -> 大厅
            continue
        break
    img, p = shot(io, "specops")
    doc["specops"] = {"shot": p, "ocr": blob(io.ocr(img, scale=1.6))[:400]}

    # 2) 工作台设施浮层
    io.click(*SPECOPS["工作台"], 2.6)
    img, p = shot(io, "facility")
    ftxt = blob(io.ocr(img, scale=2.0))
    doc["facility"] = {"shot": p, "ocr": ftxt[:600], "has_制造": "制造" in ftxt}
    print("facility ocr:", ftxt[:200])

    # 3) 制造页
    io.click(*ENTRY_CRAFT, 3.0)
    img, p = shot(io, "craft_page")
    lines = io.ocr(img, scale=2.0)
    doc["craft_page"] = {"shot": p, "ocr": [{"t": z["text"], "x": round(z["x"], 4), "y": round(z["y"], 4)}
                                            for z in lines]}
    print("craft page ocr lines:", [z["text"] for z in lines][:40])

    # 4) 右侧详情面板 + 材料/按钮区域
    for tag, roi in (("right_panel", RIGHT_PANEL), ("materials", (0.3, 0.6, 0.95, 1.0))):
        lines2 = io.ocr(img, roi=roi, scale=2.4)
        doc[tag] = {"ocr": [{"t": z["text"], "x": round(z["x"], 4), "y": round(z["y"], 4)} for z in lines2]}
        print(f"{tag}:", [z["text"] for z in lines2][:20])

    # 5) 左侧配方列表（只 OCR，不点击）
    recipes = io.ocr(img, roi=(0.02, 0.12, 0.33, 0.98), scale=2.4)
    doc["recipe_list"] = [{"t": z["text"], "x": round(z["x"], 4), "y": round(z["y"], 4)} for z in recipes]
    print("recipe list:", [z["text"] for z in recipes][:30])

    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    print("saved", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
