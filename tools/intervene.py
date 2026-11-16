# -*- coding: utf-8 -*-
"""介入脚本：顶置游戏窗口 → 截图 OCR → 判断当前处于哪个阶段."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "src"))

from game_boot import Boot  # noqa: E402
from live_cli import send  # noqa: E402


def main() -> int:
    b = Boot(until="specops", dry=False)
    ok = b.ensure_game_foreground()
    print("foreground:", ok)
    r = send("cap", {"tag": "intervene_state"}, timeout=180)
    print("SHOT:", r.get("shot"))
    for ln in (r.get("ocr") or [])[:40]:
        c = ln["center"]
        print(f"{c[1]:.3f} {c[0]:.3f} {ln['text']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
