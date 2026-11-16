# -*- coding: utf-8 -*-
"""探路：交易行-出售 页如何选中「.300 BLK TTV」并打开上架对话框（不提交）."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from dfauto.uinav import Navigator  # noqa: E402


def dump(nav, tag: str, needles=()) -> list[dict]:
    lines, shot = nav.io.cap(tag)
    print(f"\n=== {tag} ===  shot={Path(shot).name}")
    print("  blob:", "".join(z["text"] for z in lines)[:260])
    for z in lines:
        if any(n in z["text"] for n in needles) or (z["y"] > 0.55 and z["x"] > 0.55):
            print(f"  y={z['y']:.3f} x={z['x']:.3f} {z['text']}")
    return lines


def main() -> int:
    nav = Navigator(verbose=False)
    print("当前:", nav.where())
    nav.home()
    nav.goto("tradehall_buy")
    nav.io.click(0.169, 0.103, 2.2)          # 出售 tab
    dump(nav, "sell_tab", ("上架", "等待", "收益"))
    nav.io.click(0.627, 0.366, 2.0)          # 仓库分类：弹药
    lines = dump(nav, "sell_ammo_grid", ("上架", "TTV", "300", "BLK"))
    hit = None
    for z in lines:
        if z["x"] > 0.55 and ("300" in z["text"] or "TTV" in z["text"] or "BLK" in z["text"]):
            hit = z
            break
    if hit is None:
        print("网格里没直接读到 TTV，尝试滚动网格")
        for i in range(8):
            nav.io.wheel(-3, [0.78, 0.45], 1.0)
            lines = dump(nav, f"sell_ammo_scroll_{i}", ("TTV", "300", "BLK"))
            for z in lines:
                if z["x"] > 0.55 and ("TTV" in z["text"] or "BLK" in z["text"]):
                    hit = z
                    break
            if hit:
                break
    if hit is None:
        print("未找到 TTV 格子")
        return 1
    print(f"\nTTV 格子 @({hit['x']:.3f},{hit['y']:.3f})，单击尝试")
    nav.io.click(hit["x"], hit["y"], 2.2)
    lines = dump(nav, "after_single_click", ("上架", "数量", "价格", "预期", "TTV"))
    blob = "".join(z["text"] for z in lines)
    if "上架物品" not in blob and "出售数量" not in blob:
        print("单击未开对话框，尝试双击")
        nav.io.double_click(hit["x"], hit["y"], 2.5)
        lines = dump(nav, "after_double_click", ("上架", "数量", "价格", "预期", "TTV"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
