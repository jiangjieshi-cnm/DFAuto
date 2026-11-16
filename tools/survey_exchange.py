# -*- coding: utf-8 -*-
"""采集「部门→军需处(军网处)→收集品/兑换」界面结构与坐标."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "src"))

from ui_survey import cap, clickn, home_to_lobby, is_lobby, key, load_map, save_map  # noqa: E402


def dump(tag: str, limit: int = 45) -> list[dict]:
    lines, shot = cap(tag)
    print(f"\n=== {tag} ===")
    for z in lines[:limit]:
        print(f"  y={z['y']:.3f} x={z['x']:.3f} {z['text']}")
    return lines


def find(lines: list[dict], *names: str) -> dict | None:
    for z in lines:
        for n in names:
            if n in z["text"]:
                return z
    return None


def main() -> int:
    m = load_map()
    ok, _ = home_to_lobby()
    print("回大厅:", ok)
    lines = clickn(0.303, 0.051, "dept_open2", 2.5)
    qm = find(lines, "军网处", "军需处")
    if qm is None:
        print("未找到军需处 tab")
        return 1
    lines = clickn(qm["x"], qm["y"], "dept_exchange", 2.5)
    lines = dump("exchange_hub")
    m["screens"]["exchange_hub"] = {
        "layer": 2, "entry": "部门→「军需处」(OCR:军网处)",
        "anchor_click": [round(qm["x"], 4), round(qm["y"], 4)],
        "ocr_sample": [z["text"] for z in lines][:45]}
    col = find(lines, "收集品")
    if col:
        lines = clickn(col["x"], col["y"], "exchange_collect", 2.5)
        lines = dump("exchange_collect")
        m["screens"]["exchange_collect"] = {
            "layer": 2, "entry": "部门→军需处→「收集品」",
            "anchor_click": [round(col["x"], 4), round(col["y"], 4)],
            "ocr_sample": [z["text"] for z in lines][:45]}
        tgt = find(lines, "高级燃料", "钛合金")
        print("找到兑换品:", tgt["text"] if tgt else None,
              (round(tgt["x"], 4), round(tgt["y"], 4)) if tgt else None)
        if tgt:
            clickn(tgt["x"], tgt["y"], "exchange_item", 2.0)
            dump("exchange_item_detail", 40)
    save_map(m)
    print("saved")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
