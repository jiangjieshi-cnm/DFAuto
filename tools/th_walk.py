# -*- coding: utf-8 -*-
"""交易行地图勘测：按步骤点击/按键，每步截图+OCR 落盘.

用法： python tools/th_walk.py steps.json [--min-x 0.18] [--only-tags a,b]

steps.json: [{"tag":"cat_equip","click":[0.066,0.339],"wait":1.5},
             {"tag":"close","key":"esc","wait":1.0}, ...]
输出：_shots/th_map/<tag>.png + _shots/th_map/steps.jsonl（含 OCR）
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "src"))

from live_cli import send  # noqa: E402

OUT = ROOT / "_shots" / "th_map"
LOG = OUT / "steps.jsonl"


def fmt(r: dict, min_x: float) -> list[str]:
    rows = []
    for ln in r.get("ocr") or []:
        c = ln.get("center") or [0, 0]
        if float(c[0]) < min_x:
            continue
        rows.append((round(float(c[1]), 3), round(float(c[0]), 3), str(ln.get("text", ""))))
    rows.sort()
    return [f"    y={y:.3f} x={x:.3f}  {t}" for y, x, t in rows]


def main(argv: list[str]) -> int:
    steps_p = Path(argv[0])
    if not steps_p.is_absolute():
        steps_p = ROOT / steps_p
    steps = json.loads(steps_p.read_text(encoding="utf-8"))
    min_x = 0.18
    only: set[str] | None = None
    for i, a in enumerate(argv[1:]):
        if a == "--min-x":
            min_x = float(argv[i + 2])
        if a == "--only-tags":
            only = set(x.strip() for x in argv[i + 2].split(","))
    OUT.mkdir(parents=True, exist_ok=True)
    for st in steps:
        tag = str(st["tag"])
        if only and tag not in only:
            continue
        if "click" in st:
            r = send("click", {"nx": float(st["click"][0]), "ny": float(st["click"][1]),
                               "tag": f"th_{tag}", "wait": float(st.get("wait", 1.5))},
                     timeout=240)
            act = f"click({st['click'][0]:.3f},{st['click'][1]:.3f})"
        else:
            r = send("key", {"key": str(st.get("key", "esc")), "tag": f"th_{tag}",
                             "wait": float(st.get("wait", 1.0))}, timeout=240)
            act = f"key({st.get('key', 'esc')})"
        shot = r.get("shot") or ""
        lines = r.get("ocr") or []
        rec = {"tag": tag, "act": act, "shot": shot, "ok": r.get("ok"), "ocr": lines}
        with LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(f"\n### {tag}  {act}  ok={r.get('ok')}")
        for line in fmt(r, min_x):
            print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
