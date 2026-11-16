# -*- coding: utf-8 -*-
"""架构审计：ui_network 节点/边明细 + 关键字段 + 数据孤儿检查（只读）。"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


def main() -> int:
    net = json.loads((DATA / "ui_network.json").read_text(encoding="utf-8"))
    print("== ui_network 顶层 ==")
    for k, v in net.items():
        if isinstance(v, (dict, list)):
            print(f"  {k}: {type(v).__name__} len={len(v)}")
        else:
            print(f"  {k}: {v}")
    print("\n  anchor:", json.dumps(net.get("anchor"), ensure_ascii=False))
    print("  lobby_plus:", json.dumps(net.get("lobby_plus"), ensure_ascii=False))
    print("  recovery:", json.dumps(net.get("recovery"), ensure_ascii=False))
    print("  domains:", json.dumps(net.get("domains"), ensure_ascii=False)[:200])
    print("  coords:", json.dumps(net.get("coords"), ensure_ascii=False)[:300])

    print("\n== 节点明细 ==")
    for name, nd in net["nodes"].items():
        print(f"{name:20s} L{nd.get('layer')} sig={nd.get('signature')} "
              f"min_hits={nd.get('min_hits')} prio={nd.get('priority')} "
              f"req={nd.get('require')} neg={nd.get('negative')} "
              f"anchors={list((nd.get('anchors') or {}).keys())}")

    print("\n== 边明细 ==")
    for i, e in enumerate(net["edges"]):
        steps = e.get("steps", [])
        sdesc = ";".join(f"{s.get('type')}({s.get('nx', s.get('key', s.get('text', s.get('n', ''))))})"
                         for s in steps)
        print(f"E{i:02d} {e.get('from'):18s}->{e.get('to'):20s} "
              f"steps=[{sdesc}] expect_any={e.get('expect_any')} from_any={e.get('from_any')} "
              f"require_text={e.get('require_text')} nav_only={e.get('nav_only')}")

    print("\n== 数据文件是否被代码引用（孤儿检查） ==")
    code = ""
    for p in list((ROOT / "src" / "dfauto").glob("*.py")) + list((ROOT / "tools").glob("*.py")):
        code += p.read_text(encoding="utf-8", errors="ignore")
    for p in sorted(DATA.glob("*.json")):
        used = p.name in code
        print(f"  {p.name:32s} {'USED' if used else 'ORPHAN?'}  {p.stat().st_size} B")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
