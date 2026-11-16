# -*- coding: utf-8 -*-
"""把 live_bus/results.jsonl 里指定 id 的完整 OCR 行按坐标打印（避免 CLI 截断）。

用法： python tools/live_ocr_dump.py 31 32 34 45 46
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "_shots" / "live_bus" / "results.jsonl"


def main(argv: list[str]) -> int:
    ids = {int(x) for x in argv} if argv else None
    for raw in RESULTS.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(raw)
        except Exception:  # noqa: BLE001
            continue
        if ids is not None and int(r.get("id", -1)) not in ids:
            continue
        ocr = r.get("ocr") or []
        print("=" * 100)
        print(f'id={r.get("id")} cmd={r.get("cmd")} shot={Path(str(r.get("shot"))).name}')
        rows = []
        for ln in ocr:
            c = ln.get("center") or [0, 0]
            rows.append((round(float(c[1]), 3), round(float(c[0]), 3), str(ln.get("text", ""))))
        for y, x, t in sorted(rows):
            print(f"  y={y:.3f} x={x:.3f}  {t}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
