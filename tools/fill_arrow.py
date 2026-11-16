# -*- coding: utf-8 -*-
"""补齐「箭矢」口径并合并进 data/ui_click_map.json（一次性脚本）."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "src"))

from ui_survey import (OUT, cap_grid, clickn, load_map, open_tradehall_ammo,  # noqa: E402
                       parse_grid, save_map, wheel)


def main() -> int:
    m = load_map()
    lines = open_tradehall_ammo()
    wheel(-3, [0.09, 0.45], "fill_arrow_down", 1.0)
    clickn(0.088, 0.691, "fill_arrow_click", 2.0)
    grid, shot = cap_grid("fill_arrow_grid")
    items = parse_grid(grid)
    print("箭矢 items:", [(it["name"], it["click_norm"]) for it in items])
    screen = m["screens"].setdefault("tradehall_ammo", {"layer": 1, "calibers": []})
    calibers = [c for c in screen.get("calibers", []) if c["name"] != "箭矢"]
    calibers.append({"name": "箭矢", "scroll_steps": 1, "sidebar_ocr": "箭矢(OCR:天)",
                     "click_norm": [0.088, 0.691], "items": items,
                     "grid_shot": Path(shot).name if shot else None})
    screen["calibers"] = calibers
    save_map(m)
    print("口径数:", len(calibers))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
