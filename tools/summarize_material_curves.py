# -*- coding: utf-8 -*-
"""把 data/material_curves.json 汇总成「材料/成品价格与趋势」表（Markdown）.

输出：docs/material_economy_data.md（数据附录），控制台同时打印。
"""
from __future__ import annotations

import json
import statistics
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CURVES = ROOT / "data" / "material_curves.json"
OUT = ROOT / "docs" / "material_economy_data.md"


def _vals(rec: dict, kind: str) -> list[float]:
    s = rec.get(f"series_{kind}") or {}
    out = []
    for v in s.get("values") or []:
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if f > 0:
            out.append(f)
    return out


def _pct(a: float, b: float) -> str:
    if not a or not b:
        return "—"
    return f"{(b / a - 1) * 100:+.1f}%"


def main() -> int:
    data = json.loads(CURVES.read_text(encoding="utf-8"))
    rows = []
    for name, rec in data["items"].items():
        kind = rec.get("kind")
        hourly = [(h["hour"], h["price"]) for h in (rec.get("hourly_72h") or {}).get("hours", [])
                  if h.get("price")]
        v72 = _vals(rec, "72h")
        v7 = _vals(rec, "7d")
        v30 = _vals(rec, "30d")
        last72 = v72[-1] if v72 else (hourly[-1][1] if hourly else None)
        lo = min(hourly, key=lambda t: t[1]) if hourly else None
        hi = max(hourly, key=lambda t: t[1]) if hourly else None
        med7 = statistics.median(v7) if v7 else None
        rows.append({
            "name": name, "kind": kind,
            "now": last72,
            "h_lo": None if not lo else f"{lo[1]:,.0f} @{lo[0]:02d}时",
            "h_hi": None if not hi else f"{hi[1]:,.0f} @{hi[0]:02d}时",
            "med7": med7,
            "chg7": _pct(v7[0], v7[-1]) if len(v7) >= 2 else "—",
            "chg30": _pct(v30[0], v30[-1]) if len(v30) >= 2 else "—",
            "min30": min(v30) if v30 else None,
            "max30": max(v30) if v30 else None,
        })

    lines = ["# 材料/成品价格数据（zxfps 抓取）", "",
             f"- 抓取时间：{time.strftime('%Y-%m-%d %H:%M', time.localtime(data['generated_at']))}",
             "- 来源：tool.zxfps.com `/api/sjz/hour|day`（72h 逐小时 + 7d/30d）",
             "- 钛合金 / 高级燃料 为部门兑换品、禁止交易，zxfps 有物品但**无成交价**（符合预期）", "",
             "| 物品 | 类型 | 现价 | 72h 最低 | 72h 最高 | 7日均 | 7日变化 | 30日变化 | 30日区间 |",
             "|---|---|---:|---|---|---:|---:|---:|---|"]
    for r in rows:
        now = f"{r['now']:,.0f}" if r["now"] else "不可交易"
        med7 = f"{r['med7']:,.0f}" if r["med7"] else "—"
        rng = f"{r['min30']:,.0f}–{r['max30']:,.0f}" if r["min30"] else "—"
        lines.append(f"| {r['name']} | {r['kind']} | {now} | {r['h_lo'] or '—'} | {r['h_hi'] or '—'} | "
                     f"{med7} | {r['chg7']} | {r['chg30']} | {rng} |")
    txt = "\n".join(lines) + "\n"
    OUT.write_text(txt, encoding="utf-8")
    print(txt)
    print("已写入", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
