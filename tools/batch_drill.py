# -*- coding: utf-8 -*-
"""批量出售流程实机演练（不点「上架」）。

用户 2026-11-15 批准的演练：
  扫描仓库 → 找一个「出售数量 x/y 且 y>1」的堆叠物品 → 开表单
  → 数量滑条右端连点 2 次 → 核对 出售数量 n/n → 价格「−」点 1 次 → 读预期收入
  → ESC 关闭（绝不点「上架」）

输出：data/batch_drill.json + _shots/batch_drill/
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
from dfauto.sellflow import SellFlow  # noqa: E402

OUT = ROOT / "data" / "batch_drill.json"
SHOTS = ROOT / "_shots" / "batch_drill"


def save(img, tag: str) -> str:
    SHOTS.mkdir(parents=True, exist_ok=True)
    p = SHOTS / f"{tag}_{datetime.now().strftime('%H%M%S')}.png"
    cv2.imwrite(str(p), img)
    return str(p.relative_to(ROOT))


def main() -> int:
    io = FastAgentIO()
    io.refresh_rect()
    flow = SellFlow(io)
    if not flow.ensure_sell():
        print("无法到达出售页")
        return 2
    img = io.shot()
    cells = flow.scan_cells(img)
    # 优先探测大件（std 高）+ 上部行；跳过最底行（可能是聊天/背景误判）
    cand = sorted([c for c in cells if c["r"] <= 11], key=lambda c: (-c["std"], c["r"], c["c"]))
    doc: dict = {"generated_at": datetime.now().isoformat(timespec="seconds"),
                 "scan_filled": len(cells), "probes": [], "rect": io.rect}
    print(f"非空 cell {len(cells)}，开始找堆叠数>1 的物品…")

    target = None
    for cell in cand[:10]:
        io.click(cell["x"], cell["y"], 1.8)
        fimg = io.shot()
        if not flow.form_open(fimg):
            doc["probes"].append({"cell": cell, "form": False})
            continue                      # 没表单：不按 ESC（避免退出交易行）
        f = flow.read_form(fimg)
        rec = {"cell": cell, "form": True, "fields": f.to_dict() if f else None,
               "shot": save(fimg, f"probe_r{cell['r']}c{cell['c']}")}
        doc["probes"].append(rec)
        print(f"  r{cell['r']}c{cell['c']}: {f.to_dict() if f else None}")
        if f and f.qty_max and f.qty_max > 1:
            target = (cell, f)
            flow.close_form(fimg)         # 先关掉，交给 batch_probe 完整走一遍
            break
        flow.close_form(fimg)

    if target is None:
        doc["result"] = "未找到堆叠数>1的物品（当前装备箱里都是单件）"
        OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        print(doc["result"])
        return 3

    cell, f0 = target
    print(f"目标 r{cell['r']}c{cell['c']}：{f0.to_dict()}")
    res = flow.batch_probe(cell)          # 全选 + 压价，绝不提交
    doc["batch_probe"] = res
    # 再截一张当前表单状态
    fimg = io.shot()
    doc["after_shot"] = save(fimg, "after_batch")
    flow.close_form(fimg)
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")

    print("\n=== 演练结果 ===")
    print(json.dumps(res, ensure_ascii=False, indent=1)[:1200])
    print("json:", OUT)
    return 0 if res.get("ok") else 4


if __name__ == "__main__":
    raise SystemExit(main())
