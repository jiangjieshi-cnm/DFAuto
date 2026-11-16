# -*- coding: utf-8 -*-
"""从 live_bus/results.jsonl 提取「交易行物品详情页」快照：标题/在售最低价/描述/7日曲线底部标注.

用法： python tools/extract_market_snapshot.py
输出： data/market_ingame_snapshot.json
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "_shots" / "live_bus" / "results.jsonl"
OUT = ROOT / "data" / "market_ingame_snapshot.json"


def _num(t: str):
    m = re.findall(r"\d[\d,]*", t or "")
    if not m:
        return None
    try:
        return int(m[0].replace(",", ""))
    except Exception:  # noqa: BLE001
        return None


def main() -> int:
    recs: dict[str, dict] = {}
    for raw in RESULTS.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(raw)
        except Exception:  # noqa: BLE001
            continue
        ocr = r.get("ocr") or []
        if not ocr:
            continue
        texts = [(float(ln["center"][0]), float(ln["center"][1]), str(ln.get("text") or ""))
                 for ln in ocr if ln.get("center")]
        low = next((t for x, y, t in texts if "在售最低价" in t), None)
        if not low:
            continue
        # 标题：y 0.14~0.19 且在右半屏
        title = next((t for x, y, t in texts if 0.13 <= y <= 0.20 and x > 0.70), None)
        if not title:
            continue
        key = title
        if key in recs:
            continue
        rec = {
            "title": title,
            "low_price": _num(low),
            "shot": Path(str(r.get("shot"))).name,
            "ts": r.get("ts"),
            "description": [t for x, y, t in texts if 0.23 <= y <= 0.56 and x > 0.72],
            # 7 日曲线底部标注（y>0.83 的一排数字）
            "chart_bottom": [{"x": round(x, 3), "text": t} for x, y, t in sorted(texts) if y > 0.83],
            "chart_top": [t for x, y, t in texts if 0.17 <= y <= 0.40 and 0.05 < x < 0.55
                          and re.fullmatch(r"[\d,]+", t.strip())],
        }
        recs[key] = rec
    OUT.write_text(json.dumps({"generated_at": time.time(), "items": recs},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    for k, v in recs.items():
        print(f"{k:<12} 最低价={v['low_price']:,}" if v["low_price"] else f"{k:<12} 最低价=?")
        print(f"   chart_bottom={[c['text'] for c in v['chart_bottom']]}")
        print(f"   desc={' '.join(v['description'])[:120]}")
    print("已写入", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
