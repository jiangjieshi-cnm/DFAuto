#!/usr/bin/env python
"""阶段 6C：仅用 ESC/TAB 将游戏从 specops_3d 返回 mode_select（管理员）。

规则：
* 每步只按 1 个键；按键后截图/OCR/状态验证；不可确认立即停止；
* 最大 2 次按键（TAB→lobby，ESC→mode_select）；
* 不点击、不进入对局、不买卖/制造/兑换/领取/上架；
* 前台切换由用户本次单独授权。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
OUT = ROOT / "docs" / "audit" / "stage6_logs"
CHECKS: list[dict] = []


def check(level: str, name: str, ok: bool | None, detail: str = "") -> None:
    if level == "PASS" and not ok:
        level = "FAIL"
    CHECKS.append({"level": level, "name": name, "ok": bool(ok),
                   "detail": str(detail)[:1200]})
    print(f"[{level}] {name}" + (f" :: {detail}" if detail else ""))


def cap(win, p):
    from dfauto import winio
    img = winio.capture_window_np(win)
    lines = p.ocr(img, roi="full", use_cache=False)
    return img, lines, p.state(lines=lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--execute", action="store_true")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    result = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "checks": CHECKS,
              "keys": [], "foreground_switched": False, "before": {},
              "after": {}, "result": "", "error": ""}
    if not args.execute:
        check("BLOCKED", "执行授权", None, "缺少 --execute")
        return 2

    from dfauto import config as config_mod
    from dfauto import winio
    from dfauto.perception import default as pdefault
    from dfauto.session import GameSession
    import cv2

    try:
        win = winio.find_game_window()
        if not win or not win.is_alive():
            check("BLOCKED", "游戏窗口", None, "未检测到游戏窗口")
            return 2
        if not win.is_foreground():
            result["foreground_switched"] = True
            win.foreground()
            time.sleep(0.6)
        check("PASS" if win.is_foreground() else "BLOCKED", "前台状态",
              win.is_foreground(), f"foreground={win.is_foreground()}")
        if not win.is_foreground():
            return 2

        p = pdefault()
        stamp = time.strftime("%Y%m%d_%H%M%S")

        def snap(tag):
            img, lines, st = cap(win, p)
            path = OUT / f"6c_return_{tag}_{stamp}.png"
            cv2.imwrite(str(path), img)
            texts = [str(x.text) for x in lines]
            (OUT / f"6c_return_{tag}_{stamp}.txt").write_text(
                "\n".join(texts), encoding="utf-8")
            sha = hashlib.sha256(path.read_bytes()).hexdigest().upper()
            return {"state": st.key, "score": st.score,
                    "evidence": list(st.evidence), "texts": texts,
                    "screenshot": str(path), "sha256": sha}

        before = snap("before")
        result["before"] = before
        check("PASS", "当前状态识别", True,
              f"state={before['state']} texts={before['texts'][:6]}")
        state = before["state"]
        if state == "mode_select":
            check("PASS", "已处于 mode_select", True, "无需按键")
            result["result"] = "ALREADY_MODE_SELECT"
            return 0
        if state not in ("specops_3d", "lobby", "esc_menu"):
            check("BLOCKED", "状态不在可安全返回集合", None,
                  f"state={state}；不发送 ESC/TAB")
            result["result"] = "STOPPED_UNKNOWN_STATE"
            return 2

        sess = GameSession(config_mod.load(), win=win, dry_run=False)

        def press_and_verify(key: str, expected: str) -> bool:
            sess.press(key)
            result["keys"].append(key)
            check("PASS", f"发送按键 {key}", True,
                  f"key={key} expected={expected}")
            time.sleep(1.8)
            cur = snap(f"after_{key}")
            result["after"] = cur
            ok = cur["state"] == expected
            check("PASS" if ok else "FAIL", f"{key} 后页面为 {expected}", ok,
                  f"state={cur['state']} evidence={cur['evidence']}")
            return ok

        # specops_3d -> TAB -> lobby -> ESC -> mode_select
        if state == "specops_3d":
            if not press_and_verify("tab", "lobby"):
                result["result"] = "STOPPED_TAB_NOT_LOBBY"
                return 1
            state = "lobby"
        if state == "lobby":
            if not press_and_verify("esc", "mode_select"):
                result["result"] = "STOPPED_ESC_NOT_MODE_SELECT"
                return 1
        elif state == "esc_menu":
            if not press_and_verify("esc", "lobby"):
                result["result"] = "STOPPED_ESC_MENU_NOT_LOBBY"
                return 1
            if not press_and_verify("esc", "mode_select"):
                result["result"] = "STOPPED_LOBBY_NOT_MODE_SELECT"
                return 1
        # 最终确认（不按键）
        final = snap("final")
        result["after"] = final
        check("PASS" if final["state"] == "mode_select" else "FAIL",
              "最终回到 mode_select", final["state"] == "mode_select",
              f"state={final['state']}")
        result["result"] = ("PASS" if final["state"] == "mode_select"
                            else "FAIL_NOT_MODE_SELECT")
        return 0 if final["state"] == "mode_select" else 1
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"{type(exc).__name__}: {exc}"
        check("FAIL", "ESC/TAB 返回异常", False, result["error"])
        traceback.print_exc()
        return 1
    finally:
        result["checks"] = CHECKS
        (OUT / "6c_return_mode_select_result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print("证据:", OUT / "6c_return_mode_select_result.json")


if __name__ == "__main__":
    raise SystemExit(main())
