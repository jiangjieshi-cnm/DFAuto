#!/usr/bin/env python
"""阶段 6D/6E 受控尝试：6D 点击顶部“精选”标签（非交易/非对局），6E 只读连续监控。

安全约束：
* 仅 1 次低风险 UI 点击（顶部标签），不点击“前往游玩/开始游戏/前往参与”；
* 不买卖/制造/兑换/领取/上架/消耗；不进入对局；
* 6E 只做连续截图/OCR/状态识别，不点击、不按键；
* 每次动作后重新截图/验证；无法确认立即停止；不自动重试。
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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--execute", action="store_true")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    result: dict = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "checks": CHECKS,
                    "click_count": 0, "6d": {}, "6e": {}, "safety": {
                        "game_asset_actions": 0, "match_entered": False,
                        "auto_retry": 0, "foreground_switched": False}}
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
            result["safety"]["foreground_switched"] = True
            win.foreground()
            time.sleep(0.6)
        check("PASS" if win.is_foreground() else "BLOCKED", "前台状态",
              win.is_foreground(), f"foreground={win.is_foreground()}")
        if not win.is_foreground():
            return 2
        p = pdefault()
        cfg = config_mod.load()
        sess = GameSession(cfg, win=win, dry_run=False)
        stamp = time.strftime("%Y%m%d_%H%M%S")

        def snap(tag: str) -> dict:
            img = winio.capture_window_np(win)
            lines = p.ocr(img, roi="full", use_cache=False)
            st = p.state(lines=lines)
            path = OUT / f"6de_{tag}_{stamp}.png"
            cv2.imwrite(str(path), img)
            texts = [str(x.text) for x in lines]
            (OUT / f"6de_{tag}_{stamp}.txt").write_text(
                "\n".join(texts), encoding="utf-8")
            return {"state": st.key, "score": st.score,
                    "evidence": list(st.evidence), "texts": texts,
                    "screenshot": str(path),
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest().upper()}

        before = snap("before")
        check("PASS" if before["state"] == "mode_select" else "BLOCKED",
              "6D 起始页面为 mode_select", before["state"] == "mode_select",
              f"state={before['state']} texts={before['texts'][:8]}")
        if before["state"] != "mode_select":
            result["6d"] = {"result": "BLOCKED_START_NOT_MODE_SELECT",
                            "before": before}
            return 2

        # 找顶部“精选”标签（只点这个；找不到就停止）
        target = None
        for ln in p.ocr(winio.capture_window_np(win), roi="full", use_cache=False):
            if str(ln.text).strip() in ("精选", "精选 "):
                x0, y0, x1, y1 = ln.box
                target = ((x0 + x1) / 2 / before.get("_w", 960) if False else
                          (x0 + x1) / 2 / 960, (y0 + y1) / 2 / 540,
                          str(ln.text), ln.box)
                break
        if target is None:
            check("BLOCKED", "6D 定位“精选”标签", None, "OCR 未找到，未点击")
            result["6d"] = {"result": "BLOCKED_TARGET_NOT_FOUND", "before": before}
            return 2
        nx, ny, txt, box = target
        sess.click_norm(nx, ny, tag="stage6d_tab_jingxuan")
        result["click_count"] = 1
        check("PASS", "6D 低风险点击“精选”", True,
              f"click ({nx:.4f},{ny:.4f}) text={txt!r} box={box}")
        time.sleep(1.2)
        after = snap("after_click")
        result["6d"] = {"before": before, "click": {"text": txt, "nx": nx, "ny": ny,
                                                    "box": list(box)},
                        "after": after, "click_count": 1}
        state_ok = after["state"] == "mode_select"
        changed = after["sha256"] != before["sha256"] or after["texts"] != before["texts"]
        check("PASS" if state_ok else "FAIL", "6D 点击后仍 mode_select", state_ok,
              f"state={after['state']} evidence={after['evidence']}")
        check("PASS" if changed else "FAIL", "6D 点击后画面/OCR 有变化", changed,
              f"before_sha={before['sha256'][:12]} after_sha={after['sha256'][:12]}")
        check("PASS" if result["click_count"] == 1 else "FAIL",
              "6D 点击次数=1", result["click_count"] == 1, str(result["click_count"]))
        if not (state_ok and changed):
            result["6d"]["result"] = "FAIL_AFTER_CLICK"
            return 1
        result["6d"]["result"] = "PASS"
        # 6E 只在 6D PASS 后执行；只读连续监控
        cycles = []
        t0 = time.time()
        for i in range(10):
            s0 = time.time()
            cur = snap(f"6e_cycle_{i}")
            cycles.append({"i": i, "elapsed": round(time.time() - s0, 3),
                           "state": cur["state"], "sha256": cur["sha256"][:16],
                           "texts": len(cur["texts"])})
            time.sleep(0.8)
        states = [c["state"] for c in cycles]
        result["6e"] = {"cycles": cycles, "duration_s": round(time.time() - t0, 2),
                        "states": states}
        check("PASS" if len(set(states)) == 1 and states[0] == "mode_select"
              else "FAIL", "6E 连续 10 帧状态稳定", len(set(states)) == 1
              and states[0] == "mode_select", f"states={states}")
        check("PASS", "6E 无点击/无按键", result["click_count"] == 1,
              "6E 仅截图/OCR；6D 1 次点击")
        result["6e"]["result"] = "PARTIAL_READ_ONLY"
        result["result"] = "PASS" if state_ok and changed else "FAIL"
        return 0
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"{type(exc).__name__}: {exc}"
        check("FAIL", "6D/6E 执行异常", False, result["error"])
        traceback.print_exc()
        return 1
    finally:
        result["checks"] = CHECKS
        result["summary"] = {lv: sum(1 for c in CHECKS if c["level"] == lv)
                             for lv in ("PASS", "FAIL", "BLOCKED", "NOT TESTED")}
        (OUT / "6d_6e_result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print("证据:", OUT / "6d_6e_result.json")


if __name__ == "__main__":
    raise SystemExit(main())
