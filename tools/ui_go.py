# -*- coding: utf-8 -*-
"""游戏 UI 路径网 CLI（v2，点击走提权代理）.

用法：
  python tools/ui_go.py locate
  python tools/ui_go.py home
  python tools/ui_go.py goto specops
  python tools/ui_go.py plan craft_bullets
  python tools/ui_go.py bullet ".300 BLK" ".300 BLK TTV"
  python tools/ui_go.py craft bullets
  python tools/ui_go.py demo
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.uinav import Navigator  # noqa: E402


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 1
    cmd = argv[0]
    nav = Navigator()
    if cmd == "locate":
        nav.where()
        return 0
    if cmd == "home":
        return 0 if nav.home() else 2
    if cmd == "goto":
        ok = nav.goto(argv[1])
        print("结果:", "OK" if ok else "FAIL")
        return 0 if ok else 2
    if cmd == "plan":
        cur, _ = nav.locate()
        print("当前:", cur)
        if cur is None:
            return 2
        path = nav.bfs(cur, argv[1])
        if path is None:
            print("无路径")
            return 2
        print("路径:", " → ".join([cur] + [e["to"] for e in path]))
        for e in path:
            print(" -", e["from"], "→", e["to"], "steps=", e["steps"])
        return 0
    if cmd == "bullet":
        ok = nav.open_bullet(argv[1], argv[2] if len(argv) > 2 else "")
        print("结果:", "OK" if ok else "FAIL")
        return 0 if ok else 2
    if cmd == "craft":
        ok = nav.goto_craft(argv[1] if len(argv) > 1 else "bullets")
        print("结果:", "OK" if ok else "FAIL")
        return 0 if ok else 2
    if cmd == "demo":
        results: list[tuple[str, str, bool]] = []

        def check(label: str, ok: bool) -> bool:
            name, _ = nav.locate()
            results.append((label, str(name), ok))
            return ok

        print("\n===== 1) 回大厅 =====")
        check("home", nav.home())
        print("\n===== 2) 大厅 → 交易行 → 弹药 → .300 BLK =====")
        check("tradehall_buy", nav.goto("tradehall_buy"))
        check("tradehall_ammo", nav.goto("tradehall_ammo"))
        check("ammo_p300_BLK", nav.goto("ammo_p300_BLK"))
        print("\n===== 3) 打开 .300 BLK TTV 购买详情页 =====")
        check("market_item_detail", nav.open_bullet(".300 BLK", ".300 BLK TTV"))
        print("\n===== 4) 从 2 层 ESC 回大厅 =====")
        check("home_from_detail", nav.home())
        print("\n===== 5) 大厅 → 特勤处 → 工作台 → 制造页 =====")
        check("specops", nav.goto("specops"))
        check("facility_bullets", nav.goto("facility_bullets"))
        check("craft_bullets", nav.goto("craft_bullets"))
        print("\n===== 6) 从 3 层回大厅 =====")
        check("home_from_craft", nav.home())
        print("\n===== 7) TAB → 第一人称特勤处 → TAB 回大厅 =====")
        check("specops_3d", nav.goto("specops_3d"))
        check("lobby_after_tab", nav.goto("lobby"))
        print("\n===== 汇总 =====")
        for label, at, ok in results:
            print(f"  {'✓' if ok else '✗'} {label:20s} 实际={at}")
        return 0 if all(ok for _, _, ok in results) else 2
    print(f"未知命令: {cmd}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
