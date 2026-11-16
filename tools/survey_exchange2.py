# -*- coding: utf-8 -*-
"""在 部门→军需处 里定位「高级燃料 / 钛合金」兑换品所在部门与分类，并记录坐标."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "src"))

from ui_survey import blob, cap, clickn, home_to_lobby, key, load_map, save_map  # noqa: E402

DEPTS = [("后勤部门", 0.236), ("战术部门", 0.303), ("研发部门", 0.371),
         ("战斗部门", 0.100), ("医疗部门", 0.168)]
SUBTABS = [("收集品", 0.169), ("材料箱", 0.237), ("特殊道具", 0.372), ("医药箱", 0.304)]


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
    lines = clickn(0.303, 0.051, "ex_dept_open", 2.5)
    qm = find(lines, "军国处", "军网处", "军需处")
    if qm is None:
        print("未找到军需处")
        return 1
    clickn(qm["x"], qm["y"], "ex_open", 2.5)
    found = []
    for name, dx in DEPTS:
        lines = clickn(dx, 0.071, f"ex_dept_{dx}", 1.8)
        for sub, sx in SUBTABS:
            lines = clickn(sx, 0.123, f"ex_sub_{dx}_{sx}", 1.8)
            hit = find(lines, "高级燃料", "钛合金", "可编程处理器", "能量凝胶")
            if hit:
                print(f"命中 {name}/{sub}: {hit['text']} @({hit['x']:.3f},{hit['y']:.3f})")
                found.append({"dept": name, "dept_tab": [dx, 0.071],
                              "sub": sub, "sub_tab": [sx, 0.123],
                              "item": hit["text"],
                              "item_click": [round(hit["x"], 4), round(hit["y"], 4)]})
    m["screens"]["exchange_hits"] = found
    save_map(m)
    print("saved hits:", len(found))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
