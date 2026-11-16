# -*- coding: utf-8 -*-
"""架构审计：ui_network 结构校验（悬空边、孤儿节点、字段覆盖、BFS 可达性）。"""
from __future__ import annotations

import json
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NET = json.loads((ROOT / "data" / "ui_network.json").read_text(encoding="utf-8"))
NODES = set(NET["nodes"])
EDGES = NET["edges"]


def main() -> int:
    print("== 悬空边（to 不在 nodes） ==")
    dangling = [(i, e["from"], e["to"]) for i, e in enumerate(EDGES) if e.get("to") not in NODES]
    for d in dangling:
        print("  E%02d %s -> %s" % d)
    print(f"  共 {len(dangling)} 条")

    print("\n== 边字段覆盖 ==")
    for f in ("expect_any", "from_any", "require_text", "timeout", "retry", "on_fail",
              "on_error", "weight", "cost", "max_times", "note"):
        cnt = sum(1 for e in EDGES if e.get(f))
        print(f"  {f:12s} {cnt}/{len(EDGES)}")

    print("\n== 节点字段覆盖 ==")
    for f in ("require", "negative", "priority", "anchors", "note", "roi", "signature"):
        cnt = sum(1 for n in NET["nodes"].values() if n.get(f))
        print(f"  {f:12s} {cnt}/{len(NODES)}")

    print("\n== 孤儿节点（无入边且无出边） ==")
    src = {e.get("from") for e in EDGES}
    dst = {e.get("to") for e in EDGES}
    for n in sorted(NODES):
        if n not in src and n not in dst:
            print("  ", n)
    print("\n== 不可从 lobby 到达的节点 ==")
    adj = {}
    for e in EDGES:
        adj.setdefault(e.get("from"), []).append(e.get("to"))
    seen = {"lobby"}
    q = deque(["lobby"])
    while q:
        cur = q.popleft()
        for nxt in adj.get(cur, []):
            if nxt not in seen and nxt in NODES:
                seen.add(nxt)
                q.append(nxt)
    for n in sorted(NODES - seen):
        print("  ", n)
    print(f"  可达 {len(seen)}/{len(NODES)}")

    print("\n== 边起点/终点统计（前 8） ==")
    from collections import Counter
    c = Counter(e.get("from") for e in EDGES)
    for k, v in c.most_common(8):
        print(f"  {k:20s} {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
