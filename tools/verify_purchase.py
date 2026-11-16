# -*- coding: utf-8 -*-
"""核对刚才的采购：交易记录-购买记录中的「航天冷却剂」行 + 顶部资金."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from dfauto.uinav import Navigator  # noqa: E402


def main() -> int:
    nav = Navigator(verbose=False)
    print("当前界面:", nav.where())
    ok = nav.goto("tradehall_history")
    print("到交易记录:", ok)
    lines, shot = nav.io.cap("verify_history")
    print("SHOT", shot)
    for z in lines:
        t = z["text"]
        if "航天冷却剂" in t or "184" in t or "购买记录" in t or "冷却" in t:
            print(f"  y={z['y']:.3f} x={z['x']:.3f} {t}")
    cnt = sum(1 for z in lines if "航天冷却剂" in z["text"])
    print("航天冷却剂 行数:", cnt)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
