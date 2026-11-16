# -*- coding: utf-8 -*-
"""采集「部门-医疗部门-收集品」界面结构与点击坐标."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "src"))

from ui_survey import (cap, clickn, home_to_lobby, is_lobby, load_map, save_map,
                       blob)  # noqa: E402


def find(lines: list[dict], *names: str) -> dict | None:
    for z in lines:
        for n in names:
            if n in z["text"]:
                return z
    return None


def dump(tag: str) -> list[dict]:
    lines, shot = cap(tag)
    print(f"\n=== {tag} ===")
    for z in lines[:40]:
        print(f"  y={z['y']:.3f} x={z['x']:.3f} {z['text']}")
    return lines


def main() -> int:
    m = load_map()
    ok, lines = home_to_lobby()
    print("回大厅:", ok)
    lines = clickn(0.303, 0.051, "dept_open", 2.5)
    lines = dump("dept_hub")
    m["screens"]["dept_hub"] = {"layer": 1, "entry": "大厅→顶栏「部门」",
                                "ocr_sample": [z["text"] for z in lines][:40]}
    med = find(lines, "医疗", "医疗部门")
    if med:
        lines = clickn(med["x"], med["y"], "dept_medical", 2.5)
        lines = dump("dept_medical")
        m["screens"]["dept_medical"] = {
            "layer": 2, "entry": "部门→「医疗部门」",
            "anchor_click": [round(med["x"], 4), round(med["y"], 4)],
            "ocr_sample": [z["text"] for z in lines][:40]}
        col = find(lines, "收集品")
        if col:
            lines = clickn(col["x"], col["y"], "dept_medical_collect", 2.5)
            lines = dump("dept_medical_collect")
            m["screens"]["dept_medical_collect"] = {
                "layer": 2, "entry": "部门→医疗部门→「收集品」",
                "anchor_click": [round(col["x"], 4), round(col["y"], 4)],
                "ocr_sample": [z["text"] for z in lines][:40]}
    save_map(m)
    print("saved")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
