# -*- coding: utf-8 -*-
"""验证图1「全选点」红框与现有滑条右端锚点是否重合.

用户口径（2026-11-19）：图1红框框住的滑条最右端 = 各出售弹窗的全选点；
若它与程序里已有的 ``qty_slider_right`` / ``sell_qty_slider_r`` 物理坐标接近，
就用原坐标、不再追加新点。本脚本用红色框线检测算出红框中心，再与锚点比对。

用法：
    python tools/verify_select_all_anchor.py [截图路径]

不传路径时自动找最近一张 ``clipboard-*-575Z*``（上架弹窗全选截图）。
只做图像分析，不连游戏、不发任何输入。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import anchors as A  # noqa: E402

TOLERANCE = 0.02   # 归一化坐标偏差 < 0.02 视为「接近，用原坐标」


def red_box_center(path: Path) -> tuple[float, float, int] | None:
    try:
        from PIL import Image
    except ImportError:
        return None
    im = Image.open(path).convert("RGB")
    w, h = im.size
    px = im.load()
    xs: list[int] = []
    ys: list[int] = []
    for y in range(0, h, 2):
        for x in range(0, w, 2):
            r, g, b = px[x, y]
            if r > 150 and g < 90 and b < 90 and r - g > 80 and r - b > 80:
                xs.append(x)
                ys.append(y)
    if not xs:
        return None
    cx = (min(xs) + max(xs)) / 2
    cy = (min(ys) + max(ys)) / 2
    return cx / w, cy / h, len(xs)


def main() -> int:
    if len(sys.argv) > 1:
        shot = Path(sys.argv[1])
    else:
        cands = sorted(Path("C:/Users/DELL/.workbuddy/clipboard-images").glob(
            "*17-43-47-575Z*"))
        if not cands:
            print("未找到全选点截图，请传路径：python tools/verify_select_all_anchor.py <图>")
            return 2
        shot = cands[-1]
    if not shot.exists():
        print(f"截图不存在: {shot}")
        return 2

    got = red_box_center(shot)
    if not got:
        print(f"未在 {shot.name} 检出红框（需要 PIL）")
        return 2
    rx, ry, n = got
    print(f"截图: {shot.name}")
    print(f"红框中心(归一): ({rx:.3f}, {ry:.3f})  红像素={n}")

    pts = A.ANCHORS["market"]["points"]
    best = None
    for key in ("qty_slider_right", "sell_qty_slider_r"):
        ax, ay = pts[key]
        d = ((ax - rx) ** 2 + (ay - ry) ** 2) ** 0.5
        print(f"锚点 {key}: ({ax:.3f}, {ay:.3f})  偏差={d:.4f}")
        if best is None or d < best[1]:
            best = (key, d)
    key, d = best
    if d < TOLERANCE:
        print(f"结论: 红框与现有 {key} 偏差 {d:.4f} < {TOLERANCE}，"
              f"坐标接近 → 使用原坐标，不追加新点。")
        return 0
    print(f"结论: 偏差 {d:.4f} >= {TOLERANCE}，需人工复核是否改锚点。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
