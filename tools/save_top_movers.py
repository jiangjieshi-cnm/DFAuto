# -*- coding: utf-8 -*-
"""保存昨日/7日涨跌榜 + 倒子弹收益，供报告与工具使用."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.market import zxfps_client as zx  # noqa: E402

OUT = ROOT / "data" / "top_movers.json"


def main() -> int:
    c = zx.get_client()
    data: dict = {"generated_at": time.time(), "generated_at_str":
                  time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())}
    for name, (cat, period) in {
        "ammo_1d_down": ("ammo", "1"),
        "ammo_7d_down": ("ammo", "7-1"),
        "ammo_7d_up": ("ammo", "7-2"),
        "item_1d_down": ("item", "1"),
        "collectible_7d_up": ("collectible", "7-2"),
    }.items():
        try:
            data[name] = c.fetch_tops(cat, period, 10)
        except Exception as exc:  # noqa: BLE001
            data[name] = {"error": f"{type(exc).__name__}: {exc}"}
    try:
        data["ammo_yesterday_flip"] = c.fetch_ammo_zr_yc(-1)
    except Exception as exc:  # noqa: BLE001
        data["ammo_yesterday_flip"] = {"error": f"{type(exc).__name__}: {exc}"}
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print("已写入", OUT)
    for k in ("ammo_1d_down", "ammo_7d_up", "ammo_yesterday_flip"):
        print(f"== {k}")
        for r in (data.get(k) or [])[:5]:
            print("  ", r.get("name"), "bl=", r.get("bl"), "price=", r.get("price"),
                  "profit=", r.get("profit"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
