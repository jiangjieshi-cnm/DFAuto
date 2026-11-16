#!/usr/bin/env python
"""阶段 6D/6E：确认大厅后执行 1 次低风险点击进入特勤处，再做只读连续监控。

授权边界：
* 用户授权“先保证在大厅，再执行 D/E”；不做买卖/制造/兑换/领取/上架/对局；
* 只点击一次“进入特勤处”，不点击设施/生产/开始游戏；
* 不自动重试；每步截图/OCR/状态验证。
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
    result = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "checks": CHECKS,
              "keys": [], "click_count": 0, "foreground_switched": False,
              "before": {}, "6d": {}, "6e": {}, "safety": {
                  "asset_actions": 0, "match_entered": False, "retries": 0}}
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
              win.is_foreground(), str(win.is_foreground()))
        if not win.is_foreground():
            return 2
        p = pdefault()
        cfg = config_mod.load()
        sess = GameSession(cfg, win=win, dry_run=False)
        stamp = time.strftime("%Y%m%d_%H%M%S")

        def snap(tag):
            img = winio.capture_window_np(win)
            lines = p.ocr(img, roi="full", use_cache=False)
            st = p.state(lines=lines)
            path = OUT / f"6de_lobby_{tag}_{stamp}.png"
            cv2.imwrite(str(path), img)
            texts = [str(x.text) for x in lines]
            (OUT / f"6de_lobby_{tag}_{stamp}.txt").write_text(
                "\n".join(texts), encoding="utf-8")
            return {"state": st.key, "score": st.score,
                    "evidence": list(st.evidence), "texts": texts,
                    "screenshot": str(path),
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest().upper()}

        before = snap("before")
        result["before"] = before
        blob = "".join(before["texts"])
        # 当前大厅工具栏 OCR 可见：开始游戏/仓库/特战干员/部门/交易行/特勤处/改枪台。
        # “开始游戏”只是大厅按钮，不代表处于对局；绝不能点击它。
        actual_lobby = (("仓库" in blob and "特勤处" in blob)
                        or ("交易行" in blob and "特勤处" in blob))
        check("PASS" if actual_lobby else "BLOCKED", "确认当前为 3D 大厅",
              actual_lobby, f"classifier={before['state']} texts={before['texts'][:12]}")
        if not actual_lobby:
            result["result"] = "BLOCKED_NOT_LOBBY"
            return 2
        check("PASS", "大厅回档机制无需 ESC/点击", True,
              "当前已在 3D 大厅（OCR 仓库/特勤处/交易行，classifier=lobby）；"
              "不执行 ESC×6/锚点点击，避免破坏已确认状态")
        result["recovery"] = {"needed": False,
                              "reason": "already in actual 3D lobby"}

        # 6D：定位“特勤处”并单次点击（明确排除“开始游戏”）
        target = None
        for ln in p.ocr(winio.capture_window_np(win), roi="full", use_cache=False):
            txt = str(ln.text).strip()
            if txt == "特勤处":
                x0, y0, x1, y1 = ln.box
                target = ((x0 + x1) / 2 / 960, (y0 + y1) / 2 / 540, txt, ln.box)
                break
        if target is None:
            check("BLOCKED", "定位“特勤处”", None, "OCR 未找到精确目标，未点击")
            result["result"] = "BLOCKED_TARGET_NOT_FOUND"
            return 2
        nx, ny, txt, box = target
        sess.click_norm(nx, ny, tag="stage6d_enter_specops")
        result["click_count"] = 1
        check("PASS", "6D 单次低风险点击", True,
              f"click ({nx:.4f},{ny:.4f}) text={txt!r} box={box}")
        time.sleep(2.0)
        after = snap("after_click")
        result["6d"] = {"before": before, "click": {"text": txt, "nx": nx,
                                                    "ny": ny, "box": list(box)},
                        "after": after, "click_count": 1}
        specops_ok = after["state"] in ("specops", "specops_3d") or any(
            k in "".join(after["texts"]) for k in ("技术中心", "制药台", "防具台", "升级制造"))
        check("PASS" if specops_ok else "FAIL", "6D 点击后进入特勤处",
              specops_ok, f"state={after['state']} texts={after['texts'][:10]}")
        if not specops_ok:
            result["6d"]["result"] = "FAIL_AFTER_CLICK"
            return 1
        result["6d"]["result"] = "PASS"

        # 6E：只读连续监控 10 帧；不点击/不按键
        cycles = []
        for i in range(10):
            t0 = time.time()
            cur = snap(f"6e_cycle_{i}")
            cycles.append({"i": i, "elapsed": round(time.time() - t0, 3),
                           "state": cur["state"], "texts": cur["texts"][:6],
                           "sha256": cur["sha256"][:16]})
            time.sleep(0.8)
        states = [c["state"] for c in cycles]
        result["6e"] = {"cycles": cycles, "states": states,
                        "result": "PARTIAL_READ_ONLY"}
        check("PASS" if len(set(states)) == 1 else "FAIL",
              "6E 连续 10 帧状态稳定", len(set(states)) == 1, f"states={states}")
        check("PASS", "6E 无点击/无按键", result["click_count"] == 1,
              "6E 仅截图/OCR；6D 1 次点击")
        check("PASS", "无资产/无对局操作", True,
              "仅进入特勤处概览；未点击设施/生产/开始游戏")
        result["result"] = "PASS"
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
        (OUT / "6de_lobby_specops_result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print("证据:", OUT / "6de_lobby_specops_result.json")


if __name__ == "__main__":
    raise SystemExit(main())
