#!/usr/bin/env python
"""阶段 6C：关闭活动弹窗后执行单次 lobby 点击（用户已授权，管理员运行）。

安全约束：
* 只点击 1 次“继续/地续”关闭弹窗 + 1 次“前往游玩”；不重试；
* 不点击“前往参与”，不进入活动/奖励流程；
* 每次点击后截图/OCR/状态验证；无法确认立即停止；
* 不执行任何资产/交易操作。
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


def cap_state(win, p):
    from dfauto import winio
    img = winio.capture_window_np(win)
    lines = p.ocr(img, roi="full", use_cache=False)
    return img, lines, p.state(lines=lines)


def find_text(lines, predicate, w, h):
    for ln in lines:
        txt = str(ln.text or "")
        if predicate(txt):
            x0, y0, x1, y1 = ln.box
            return ((x0 + x1) / 2 / w, (y0 + y1) / 2 / h, txt, ln.box)
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--execute", action="store_true")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    result = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "checks": CHECKS,
              "click_count": 0, "clicks": [], "foreground_switched": False,
              "before": {}, "after_close": {}, "after_lobby": {}, "error": ""}
    print("== 阶段 6C：关闭活动弹窗 + 单次 lobby 点击 ==")
    if not args.execute:
        check("BLOCKED", "执行授权", None, "缺少 --execute")
        return 2

    from dfauto import config as config_mod
    from dfauto import winio
    from dfauto.perception import default as pdefault
    from dfauto.session import GameSession

    try:
        win = winio.find_game_window()
        if not win or not win.is_alive():
            check("BLOCKED", "游戏窗口", None, "未检测到游戏窗口")
            return 2
        check("PASS", "游戏窗口", True, f"hwnd={hex(win.hwnd)} pid={win.pid}")
        if not win.is_foreground():
            result["foreground_switched"] = True
            win.foreground()
            time.sleep(0.6)
            check("PASS" if win.is_foreground() else "BLOCKED", "前台切换",
                  win.is_foreground(), f"foreground={win.is_foreground()}")
            if not win.is_foreground():
                return 2
        p = pdefault()
        cfg = config_mod.load()
        sess = GameSession(cfg, win=win, dry_run=False)
        stamp = time.strftime("%Y%m%d_%H%M%S")

        def snapshot(tag: str):
            img, lines, st = cap_state(win, p)
            h, w = img.shape[:2]
            path = OUT / f"6c_popup_{tag}_{stamp}.png"
            import cv2
            cv2.imwrite(str(path), img)
            texts = [str(x.text) for x in lines]
            (OUT / f"6c_popup_{tag}_{stamp}.txt").write_text(
                "\n".join(texts), encoding="utf-8")
            sha = hashlib.sha256(path.read_bytes()).hexdigest().upper()
            return {"state": st.key, "score": st.score,
                    "evidence": list(st.evidence), "texts": texts,
                    "screenshot": str(path), "sha256": sha}

        before = snapshot("before")
        result["before"] = before
        check("PASS", "初始截图/OCR", True,
              f"state={before['state']} screenshot={before['screenshot']}")

        popup_text = any(("全新联动" in t) or ("地续" in t) or (t.strip() == "继续")
                         for t in before["texts"])
        if before["state"] == "lobby":
            check("PASS", "已处于 lobby", True, "无需点击")
            result["result"] = "ALREADY_LOBBY"
            return 0
        if before["state"] == "mode_select" and not popup_text:
            check("PASS", "初始为 mode_select", True, "直接执行单次 lobby 点击")
        else:
            check("PASS" if popup_text or before["state"] == "reward_popup"
                  else "BLOCKED", "识别到活动弹窗", popup_text or before["state"] == "reward_popup",
                  f"state={before['state']} texts={before['texts'][:8]}")
            close = find_text(before["lines"] if "lines" in before else [],
                              lambda t: ("续" in t and len(t) <= 4), 0, 0) if False else None
            # 重新从当前帧 OCR 行找“续”按钮（不依赖上一步返回行对象）
            img, lines, st = cap_state(win, p)
            h, w = img.shape[:2]
            close = find_text(lines, lambda t: ("续" in t and len(t) <= 4), w, h)
            if close is None:
                check("BLOCKED", "定位关闭按钮", None, "未找到“继续/地续”，未点击")
                return 2
            nx, ny, txt, box = close
            result["clicks"].append({"action": "close_popup", "nx": nx, "ny": ny,
                                     "text": txt, "box": list(box)})
            sess.click_norm(nx, ny, tag="stage6c_close_popup")
            result["click_count"] += 1
            check("PASS", "关闭活动弹窗 #1", True,
                  f"click ({nx:.4f},{ny:.4f}) text={txt!r}")
            time.sleep(2.0)
            after_close = snapshot("after_close")
            result["after_close"] = after_close
            check("PASS" if after_close["state"] == "mode_select" else "FAIL",
                  "关闭弹窗后回到 mode_select", after_close["state"] == "mode_select",
                  f"state={after_close['state']} texts={after_close['texts'][:8]}")
            if after_close["state"] != "mode_select":
                result["result"] = "STOPPED_AFTER_CLOSE_NOT_MODE_SELECT"
                return 1

        # 当前应已 mode_select；单次点击“前往游玩”
        img, lines, st = cap_state(win, p)
        h, w = img.shape[:2]
        check("PASS" if st.key == "mode_select" else "FAIL", "lobby 点击前 mode_select",
              st.key == "mode_select", f"state={st.key}")
        if st.key != "mode_select":
            return 2
        target = find_text(lines, lambda t: "前往游玩" in t, w, h)
        if target is None:
            check("BLOCKED", "定位“前往游玩”", None, "OCR 未找到，未点击")
            return 2
        nx, ny, txt, box = target
        result["clicks"].append({"action": "lobby", "nx": nx, "ny": ny,
                                 "text": txt, "box": list(box)})
        sess.click_norm(nx, ny, tag="stage6c_lobby_once")
        result["click_count"] += 1
        check("PASS", "单次 lobby 点击 #2", True,
              f"click ({nx:.4f},{ny:.4f}) text={txt!r}")
        time.sleep(2.5)
        final = snapshot("after_lobby")
        result["after_lobby"] = final
        # 轮询 3 次，不点击
        for i in range(3):
            if final["state"] == "lobby":
                break
            time.sleep(1.0)
            final = snapshot(f"after_lobby_poll{i}")
            result["after_lobby"] = final
        check("PASS" if final["state"] == "lobby" else "FAIL",
              "点击后页面为 lobby", final["state"] == "lobby",
              f"state={final['state']} evidence={final['evidence']}")
        check("PASS", "无资产操作", True, "未买卖/制造/兑换/领取/上架/消耗")
        result["result"] = "PASS" if final["state"] == "lobby" else "FAIL_NOT_LOBBY"
        return 0 if final["state"] == "lobby" else 1
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"{type(exc).__name__}: {exc}"
        check("FAIL", "执行异常", False, result["error"])
        traceback.print_exc()
        return 1
    finally:
        result["checks"] = CHECKS
        (OUT / "6c_popup_then_lobby_result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print("证据:", OUT / "6c_popup_then_lobby_result.json")


if __name__ == "__main__":
    raise SystemExit(main())
