# -*- coding: utf-8 -*-
"""交易行-购买-.300 BLK 价格快照（追加到 data/price_snapshots.jsonl；不购买）."""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))
from dfauto.fastio import FastAgentIO  # noqa: E402
from dfauto.ocr import parse_int  # noqa: E402

OUT = ROOT / "data" / "price_snapshots.jsonl"
TAB_BUY = (0.102, 0.103)
CAT_AMMO = (0.066, 0.365)
SIDEBAR_POS = [0.085, 0.60]
SIDEBAR_ROI = (0.02, 0.12, 0.18, 0.97)
GRID_ROI = (0.15, 0.08, 1.0, 0.55)


def blob(lines) -> str:
    return "".join(z["text"] for z in lines)


def ensure_buy(io) -> bool:
    io.ensure_foreground()
    for _ in range(8):
        img = io.shot()
        txt = blob(io.ocr(img, roi=(0.0, 0.0, 1.0, 0.14), scale=1.6))
        if "购买" in txt and "出售" in txt:
            return True
        if "交易行" in txt:
            io.click(0.371, 0.051, 2.2)
            continue
        io.key("esc", 1.2)
    return False


def main() -> int:
    io = FastAgentIO()
    io.refresh_rect()
    if not ensure_buy(io):
        print("无法进入交易行")
        return 2
    io.click(*TAB_BUY, 1.8)
    io.click(*CAT_AMMO, 2.2)
    for _ in range(6):
        io.wheel(3, SIDEBAR_POS, 0.35)
    hit = None
    for _ in range(7):
        img = io.shot()
        for z in io.ocr(img, roi=SIDEBAR_ROI, scale=2.2):
            t = z["text"].replace(" ", "").upper()
            if "300" in t or "BLK" in t:
                hit = z
                break
        if hit:
            break
        io.wheel(-3, SIDEBAR_POS, 0.6)
    if not hit:
        print("侧栏未找到 .300 BLK")
        return 3
    io.click(hit["x"], hit["y"], 2.4)
    img = io.shot()
    lines = io.ocr(img, roi=GRID_ROI, scale=2.0)
    items = []
    cur = None
    for z in lines:
        t = z["text"]
        if "300" in t.upper() or "BLK" in t.upper() or "TTV" in t.upper():
            cur = {"name": t, "x": round(z["x"], 4), "y": round(z["y"], 4)}
            items.append(cur)
    for z in lines:
        if re.fullmatch(r"[\d,\.\s]{3,}", z["text"]):
            v = parse_int(z["text"])
            if v and v > 50:
                # 价格标签位于物品名右下约 (+0.19, +0.10)：按“预期位置”最近分配
                def dist(it):
                    ex, ey = it["x"] + 0.19, it["y"] + 0.10
                    return abs(ex - z["x"]) * 1.0 + abs(ey - z["y"]) * 1.5
                cand = [it for it in items if "price" not in it]
                if cand:
                    min(cand, key=dist)["price"] = v
    snap = {"ts": datetime.now().isoformat(timespec="seconds"),
            "source": "交易行-购买-.300 BLK", "items": items}
    OUT.parent.mkdir(exist_ok=True)
    with OUT.open("a", encoding="utf-8") as f:
        f.write(json.dumps(snap, ensure_ascii=False) + "\n")
    print(json.dumps(snap, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
