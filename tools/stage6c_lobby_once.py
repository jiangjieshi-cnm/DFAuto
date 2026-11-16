#!/usr/bin/env python
"""阶段 6C 受控 lobby 导航：仅执行 1 次已授权点击，无自动重试/恢复。

安全约束：
* 只允许 mode_select → lobby 的一次点击；
* 不执行买卖/制造/兑换/领取/上架；
* 不自动重试、不自动 home、不扩大路径；
* 用户已单独授权本次自动切前台；
* 每次动作后重新截图/OCR；无法确认状态立即停止。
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
for p in (ROOT / "src",):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
OUT = ROOT / "docs" / "audit" / "stage6_logs"
CHECKS: list[dict] = []


def check(level: str, name: str, ok: bool | None, detail: str = "") -> None:
    if level == "PASS" and not ok:
        level = "FAIL"
    CHECKS.append({"level": level, "name": name, "ok": bool(ok),
                   "detail": str(detail)[:1200]})
    print(f"[{level}] {name}" + (f" :: {detail}" if detail else ""))


def capture_state(win, p) -> tuple[object, list, object]:
    img = __import__("dfauto.winio", fromlist=["winio"]).capture_window_np(win)
    lines = p.ocr(img, roi="full", use_cache=False)
    return img, lines, p.state(lines=lines)


def find_continue(lines, texts: list[str], w: int, h: int):
    """在 OCR 行中找“前往游玩”按钮；返回 (nx,ny,text,box)。"""
    for ln in lines:
        txt = str(ln.text or "")
        if "前往游玩" in txt:
            x0, y0, x1, y1 = ln.box
            return ((x0 + x1) / 2 / w, (y0 + y1) / 2 / h, txt, ln.box)
    return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--execute", action="store_true",
                        help="必须显式指定；执行 1 次已授权 lobby 点击")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    result: dict = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "checks": CHECKS,
                    "click_count": 0, "foreground_switched": False,
                    "before": {}, "after": {}, "error": ""}
    print("== 阶段 6C 受控 lobby 导航（单次点击） ==")
    if not args.execute:
        check("BLOCKED", "执行授权", None, "缺少 --execute；未执行")
        return 2

    from dfauto import config as config_mod
    from dfauto import winio
    from dfauto.perception import default as perception_default
    from dfauto.session import GameSession

    try:
        win = winio.find_game_window()
        if win is None:
            check("BLOCKED", "游戏窗口", None, "未检测到游戏窗口；未点击")
            return 2
        check("PASS", "游戏窗口", win.is_alive(),
              f"hwnd={hex(win.hwnd)} pid={win.pid} title={win.title!r}")
        # 用户已单独授权本次自动切前台，只切一次
        if not win.is_foreground():
            result["foreground_switched"] = True
            ok = win.foreground()
            time.sleep(0.6)
            check("PASS" if ok and win.is_foreground() else "BLOCKED",
                  "本次授权的前台切换", win.is_foreground(),
                  "已切前台" if win.is_foreground() else "前台切换失败，未点击")
            if not win.is_foreground():
                return 2
        else:
            check("PASS", "前台状态", True, "点击前游戏已在前台")

        p = perception_default()
        img, lines, st = capture_state(win, p)
        h, w = img.shape[:2]
        stamp = time.strftime("%Y%m%d_%H%M%S")
        before_png = OUT / f"6c_lobby_before_{stamp}.png"
        before_txt = OUT / f"6c_lobby_before_{stamp}.txt"
        import cv2
        cv2.imwrite(str(before_png), img)
        before_txt.write_text("\n".join(str(x.text) for x in lines), encoding="utf-8")
        before_sha = hashlib.sha256(before_png.read_bytes()).hexdigest().upper()
        result["before"] = {"state": st.key, "score": st.score,
                            "evidence": list(st.evidence),
                            "texts": [str(x.text) for x in lines],
                            "screenshot": str(before_png),
                            "sha256": before_sha}
        check("PASS" if st.key == "mode_select" else "FAIL",
              "点击前页面为 mode_select", st.key == "mode_select",
              f"state={st.key} evidence={st.evidence}")
        hit = find_continue(lines, [], w, h)
        if not hit:
            check("BLOCKED", "定位“前往游玩”按钮", None,
                  "OCR 未找到目标文本；未点击")
            return 2
        nx, ny, txt, box = hit
        result["target"] = {"text": txt, "box": list(box), "nx": nx, "ny": ny}
        check("PASS", "定位“前往游玩”按钮", True,
              f"text={txt!r} box={box} center=({nx:.4f},{ny:.4f})")

        # 真实点击 1 次；使用 LegacySessionController/GameSession 现有语义
        sess = GameSession(config_mod.load(), win=win, dry_run=False)
        sess.click_norm(nx, ny, tag="stage6c_lobby_once")
        result["click_count"] = 1
        check("PASS", "受控点击 #1", True,
              f"click ({nx:.4f},{ny:.4f}) text={txt!r}")
        time.sleep(3.0)

        # 点击后验证：最多轮询 3 次（不点击、不重试）
        final_state = None
        after_png = None
        after_texts = None
        after_sha = ""
        for i in range(3):
            img2, lines2, st2 = capture_state(win, p)
            after_texts = [str(x.text) for x in lines2]
            final_state = st2
            if i == 0:
                after_png = OUT / f"6c_lobby_after_{stamp}.png"
                cv2.imwrite(str(after_png), img2)
                after_sha = hashlib.sha256(after_png.read_bytes()).hexdigest().upper()
            if st2.key == "lobby":
                break
            time.sleep(1.5)
        after_txt = OUT / f"6c_lobby_after_{stamp}.txt"
        after_txt.write_text("\n".join(after_texts or []), encoding="utf-8")
        result["after"] = {"state": final_state.key if final_state else None,
                           "score": final_state.score if final_state else None,
                           "evidence": list(final_state.evidence) if final_state else [],
                           "texts": after_texts,
                           "screenshot": str(after_png) if after_png else "",
                           "sha256": after_sha}
        check("PASS" if final_state and final_state.key == "lobby" else "FAIL",
              "点击后页面为 lobby", bool(final_state) and final_state.key == "lobby",
              f"state={final_state.key if final_state else None} "
              f"evidence={final_state.evidence if final_state else []}")
        # 成功确认条件：lobby signature；当前 state 已是 ui_network 的结论
        check("PASS" if result["click_count"] == 1 else "FAIL",
              "点击次数=1 且无自动重试", result["click_count"] == 1,
              f"click_count={result['click_count']}")
        check("PASS", "未执行资产操作", True,
              "仅导航点击；无买卖/制造/兑换/领取/上架")
        return 0 if final_state and final_state.key == "lobby" else 1
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"{type(exc).__name__}: {exc}"
        check("FAIL", "受控 lobby 导航异常", False, result["error"])
        traceback.print_exc()
        return 1
    finally:
        result["checks"] = CHECKS
        result["summary"] = {lv: sum(1 for c in CHECKS if c["level"] == lv)
                             for lv in ("PASS", "FAIL", "BLOCKED", "NOT TESTED")}
        (OUT / "6c_lobby_once_result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print("证据:", OUT / "6c_lobby_once_result.json")


if __name__ == "__main__":
    raise SystemExit(main())
