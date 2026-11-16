# -*- coding: utf-8 -*-
"""按侧边栏文字点击（自适应坐标）：cap → 在左侧栏找文字 → click → cap.

用法： python tools/th_click.py 收藏 装备 头盔 配件 弹药 ...
每次点击后打印：左侧栏全部行、条件筛选、主区前若干行（用来确认页面切换）。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "src"))

from live_cli import send  # noqa: E402

OUT = ROOT / "_shots" / "th_map"
LOG = OUT / "steps.jsonl"


def norm(s: str) -> str:
    return "".join(str(s).split()).lower()


def ocr_rows(ocr: list[dict]) -> list[tuple[float, float, float, float, str]]:
    rows = []
    for ln in ocr or []:
        c = ln.get("center") or [0, 0]
        rows.append((float(c[0]), float(c[1]), float(ln.get("score") or 0),
                     float(c[1]), str(ln.get("text", ""))))
    return rows


def find_sidebar(ocr: list[dict], label: str) -> dict | None:
    lab = norm(label)
    best = None
    for ln in ocr or []:
        c = ln.get("center") or [0, 0]
        x, y = float(c[0]), float(c[1])
        if x > 0.14 or y < 0.12:
            continue
        t = norm(ln.get("text", ""))
        if not t:
            continue
        if t == lab:
            return ln
        if lab in t or t in lab:
            if best is None:
                best = ln
    return best


def print_state(tag: str, r: dict, note: str = "") -> None:
    print(f"\n### {tag} {note}")
    ocr = r.get("ocr") or []
    left = []
    for ln in ocr:
        c = ln.get("center") or [0, 0]
        x, y = float(c[0]), float(c[1])
        if x <= 0.14 and y >= 0.12:
            left.append((round(y, 3), round(x, 3), ln.get("text", "")))
    print("  左侧栏: " + " | ".join(f"{y:.3f}:{t}" for y, x, t in sorted(left)))
    cond = []
    grid = []
    for ln in ocr:
        c = ln.get("center") or [0, 0]
        x, y = float(c[0]), float(c[1])
        t = str(ln.get("text", ""))
        if 0.18 < y < 0.20 and 0.2 < x < 0.55:
            cond.append((round(x, 3), t))
        if y > 0.19 and x > 0.18 and len(grid) < 8:
            grid.append((round(y, 3), round(x, 3), t))
    print("  条件/标签: " + " | ".join(f"{x:.3f}:{t}" for x, t in sorted(cond)))
    print("  主区: " + " | ".join(f"{y:.3f},{x:.3f}:{t}" for y, x, t in sorted(grid)[:8]))


def main(argv: list[str]) -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    labels = [a for a in argv if not a.startswith("--")]
    for i, label in enumerate(labels):
        r = send("cap", {"tag": f"th_pre_{label}"}, timeout=180)
        ln = find_sidebar(r.get("ocr") or [], label)
        if ln is None:
            print("\n### 未找到侧栏文字:", label)
            print_state(f"miss_{label}", r)
            continue
        c = ln["center"]
        r2 = send("click", {"nx": float(c[0]), "ny": float(c[1]),
                            "tag": f"th_clk_{label}", "wait": float(1.8)},
                  timeout=240)
        rec = {"ts": datetime.now().isoformat(timespec="seconds"), "label": label,
               "clicked": [c[0], c[1]], "shot": r2.get("shot"), "ocr": r2.get("ocr")}
        with LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print_state(f"click:{label}", r2, f"@({c[0]:.3f},{c[1]:.3f})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
