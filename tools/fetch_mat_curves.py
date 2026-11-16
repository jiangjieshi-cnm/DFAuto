# -*- coding: utf-8 -*-
"""抓取三类产物 + 材料的 zxfps 价格曲线（72h 逐小时 / 7d / 30d），落盘 data/material_curves.json.

材料清单来自实机配方：
  战地医疗箱: 无菌敷料包×2 听诊器×1 纯净水×1
  精英防弹背心: 钛合金×2 原木木板×1 高出力粉碎钳×1   (钛合金=二次兑换品，交易行不可见)
  .300 BLK TTV: 高级燃料×1 航天冷却剂×1              (高级燃料=二次兑换品)
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import windows as win_mod  # noqa: E402
from dfauto.market import zxfps_client as zx  # noqa: E402

OUT = ROOT / "data" / "material_curves.json"

TARGETS = {
    # 成品
    "战地医疗箱": "product",
    "精英防弹背心": "product",
    ".300 BLK TTV": "product",
    # 材料
    "无菌敷料包": "material",
    "听诊器": "material",
    "纯净水": "material",
    "钛合金": "exchange_only",
    "原木木板": "material",
    "高出力粉碎钳": "material",
    "高级燃料": "exchange_only",
    "航天冷却剂": "material",
    # 兑换链上游（钛合金/高级燃料的兑换材料，先尽量找）
    "可编程处理器": "exchange_input",
    "清新橘味能量凝胶": "exchange_input",
    "盒装挂耳咖啡": "exchange_input",
    "海盗弯刀": "exchange_input",
}


def _series(client, iid, kind):
    try:
        s = client.fetch_price_history(int(iid), kind=kind)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}
    vals = s.get("values") or []
    labels = s.get("labels") or []
    return {"labels": labels, "values": vals}


def main() -> int:
    client = zx.get_client()
    out: dict = {"generated_at": time.time(), "items": {}}
    for name, kind in TARGETS.items():
        rec: dict = {"kind": kind, "found": False}
        try:
            item = client.find_item(name)
            rec["item"] = item
            rec["found"] = True
        except Exception as exc:  # noqa: BLE001
            rec["find_error"] = f"{type(exc).__name__}: {exc}"
        if rec["found"]:
            iid = int(rec["item"]["id"])
            prof, samples = win_mod.hourly_profile(client, iid)
            rec["hourly_72h"] = {
                "samples": samples,
                "hours": [{"hour": h, "price": prof[h]} for h in range(24)],
            }
            for k in ("72h", "7d", "30d"):
                rec[f"series_{k}"] = _series(client, iid, k)
        out["items"][name] = rec
        print(f"== {name} ({kind}) found={rec['found']} "
              f"id={rec.get('item', {}).get('id')}")
        prof = rec.get("hourly_72h", {}).get("hours") or []
        if prof:
            vals = [(x["hour"], x["price"]) for x in prof if x["price"]]
            if vals:
                lo = min(vals, key=lambda t: t[1])
                hi = max(vals, key=lambda t: t[1])
                print(f"   72h 小时均价: 最低 {lo[1]:,.0f}@{lo[0]}时  最高 {hi[1]:,.0f}@{hi[0]}时")
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("已写入", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

