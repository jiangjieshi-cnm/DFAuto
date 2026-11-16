#!/usr/bin/env python
"""测试后单次 ESC 返回大厅（不点击、不循环、不重试）。"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
OUT = ROOT / "docs" / "audit" / "stage6_logs"


def main() -> int:
    from dfauto import config as config_mod
    from dfauto import winio
    from dfauto.perception import default as pdefault
    from dfauto.session import GameSession
    import cv2

    win = winio.find_game_window()
    result = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "keys": [], "clicks": 0}
    if not win or not win.is_alive():
        result["result"] = "BLOCKED_NO_WINDOW"
        return 2
    if not win.is_foreground():
        win.foreground()
        time.sleep(0.5)
    if not win.is_foreground():
        result["result"] = "BLOCKED_NOT_FOREGROUND"
        return 2
    cfg = config_mod.load()
    sess = GameSession(cfg, win=win, dry_run=False)
    p = pdefault()
    stamp = time.strftime("%Y%m%d_%H%M%S")

    def snap(tag: str) -> dict:
        img = winio.capture_window_np(win)
        lines = p.ocr(img, roi="full", use_cache=False)
        st = p.state(lines=lines)
        path = OUT / f"6de_return_{tag}_{stamp}.png"
        cv2.imwrite(str(path), img)
        return {"state": st.key, "evidence": list(st.evidence),
                "texts": [str(x.text) for x in lines], "screenshot": str(path)}

    before = snap("before")
    result["before"] = before
    # 单次 ESC；不点击、不 TAB、不循环
    sess.press("esc")
    result["keys"] = ["esc"]
    time.sleep(1.0)
    after = snap("after")
    result["after"] = after
    blob = "".join(after["texts"])
    lobby = after["state"] == "lobby" or (
        "行前备战" in blob and ("仓库" in blob or "特勤处" in blob))
    result["result"] = "PASS_RETURNED_LOBBY" if lobby else "STOPPED_NON_LOBBY"
    result["lobby_confirmed"] = lobby
    (OUT / "6de_return_lobby_once_result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("result", "keys", "clicks")},
                     ensure_ascii=False))
    print("before:", before["state"], before["texts"][:8])
    print("after :", after["state"], after["texts"][:12])
    return 0 if lobby else 1


if __name__ == "__main__":
    raise SystemExit(main())
