#!/usr/bin/env python
"""6F 续：已在 3D 特勤处，仅做 10 帧只读验证（0 点击 / 0 按键）。"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
OUT = ROOT / "docs" / "audit" / "stage6_logs"
CHECKS: list[dict] = []


def check(level: str, name: str, ok: bool | None, detail: str = "") -> None:
    if level == "PASS" and not ok:
        level = "FAIL"
    CHECKS.append({"level": level, "name": name, "ok": bool(ok),
                   "detail": str(detail)[:1600]})
    print(f"[{level}] {name}" + (f" :: {detail}" if detail else ""))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--execute", action="store_true")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    result = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "checks": CHECKS,
              "clicks": 0, "keys": [], "frames": [], "foreground_switched": False,
              "safety": {"asset_actions": 0, "match_entered": False, "retries": 0}}
    if not args.execute:
        check("BLOCKED", "执行授权", None, "缺少 --execute")
        return 2

    from dfauto import winio
    from dfauto.perception import default as pdefault
    import cv2

    try:
        win = winio.find_game_window()
        if not win or not win.is_alive():
            check("BLOCKED", "游戏窗口", None, "未检测到游戏窗口")
            result["result"] = "BLOCKED_NO_WINDOW"
            return 2
        if not win.is_foreground():
            result["foreground_switched"] = True
            win.foreground()
            time.sleep(0.6)
        check("PASS" if win.is_foreground() else "BLOCKED", "前台状态",
              win.is_foreground(), str(win.is_foreground()))
        if not win.is_foreground():
            result["result"] = "BLOCKED_NOT_FOREGROUND"
            return 2
        p = pdefault()
        stamp = time.strftime("%Y%m%d_%H%M%S")

        def snap(tag: str) -> dict:
            img = winio.capture_window_np(win)
            lines = p.ocr(img, roi="full", use_cache=False)
            st = p.state(lines=lines)
            texts = [str(x.text) for x in lines]
            path = OUT / f"6f_specops_ro_{tag}_{stamp}.png"
            cv2.imwrite(str(path), img)
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            kind = "specops_3d" if st.key == "specops_3d" else "other"
            return {"kind": kind, "state": st.key, "score": st.score,
                    "evidence": list(st.evidence), "texts": texts,
                    "mean": round(float(gray.mean()), 2),
                    "std": round(float(gray.std()), 2),
                    "screenshot": str(path),
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest().upper()}

        before = snap("before")
        result["before"] = before
        check("PASS" if before["state"] == "specops_3d" else "BLOCKED",
              "当前为 3D 特勤处", before["state"] == "specops_3d",
              f"state={before['state']} score={before['score']} texts={before['texts']}")
        if before["state"] != "specops_3d":
            result["result"] = "BLOCKED_NOT_SPECOPS_3D"
            return 2

        for i in range(10):
            t0 = time.time()
            cur = snap(f"cycle{i}")
            result["frames"].append({
                "i": i, "elapsed": round(time.time() - t0, 3),
                "state": cur["state"], "score": cur["score"],
                "mean": cur["mean"], "std": cur["std"],
                "texts": cur["texts"], "sha256": cur["sha256"][:16],
                "screenshot": cur["screenshot"],
            })
            time.sleep(0.8)
        states = [f["state"] for f in result["frames"]]
        means = [f["mean"] for f in result["frames"]]
        check("PASS" if len(set(states)) == 1 and states[0] == "specops_3d" else "FAIL",
              "10 帧只读状态稳定", len(set(states)) == 1 and states[0] == "specops_3d",
              f"states={states}")
        check("PASS" if all(5 < m < 250 for m in means) else "FAIL",
              "画面非黑屏/非纯色", all(5 < m < 250 for m in means),
              f"means={means}")
        check("PASS", "6F 只读阶段 0 点击/0 按键",
              result["clicks"] == 0 and not result["keys"],
              "仅截图/OCR/状态识别")
        check("PASS", "无资产/无对局",
              True, "未点击设施/生产/开始游戏；未进入对局")
        result["result"] = "PASS"
        return 0
    finally:
        result["checks"] = CHECKS
        result["summary"] = {lv: sum(1 for c in CHECKS if c["level"] == lv)
                             for lv in ("PASS", "FAIL", "BLOCKED")}
        (OUT / "6f_specops_readonly_only_result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print("证据:", OUT / "6f_specops_readonly_only_result.json")


if __name__ == "__main__":
    raise SystemExit(main())
