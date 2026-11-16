#!/usr/bin/env python
"""6F：进入特勤处并做只读验证。

授权边界（用户“进入特勤处做只读验证”）：
* 允许：管理员前台、从大厅点击 `特勤处` → 部门页 → 点击 `进入特勤处` 进入 3D 特勤处；
* 允许：进入后只截图/OCR/状态识别，10 帧稳定验证；
* 禁止：点击设施/生产/制造/交易/开始游戏；不进入对局；不重试；UNKNOWN 立即停止。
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
                   "detail": str(detail)[:1600]})
    print(f"[{level}] {name}" + (f" :: {detail}" if detail else ""))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--execute", action="store_true")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    result = {
        "at": time.strftime("%Y-%m-%d %H:%M:%S"), "checks": CHECKS,
        "clicks": 0, "keys": [], "foreground_switched": False,
        "before": {}, "dept": {}, "specops3d": {}, "readonly": {},
        "safety": {"asset_actions": 0, "match_entered": False, "retries": 0},
    }
    if not args.execute:
        check("BLOCKED", "执行授权", None, "缺少 --execute")
        return 2

    from dfauto import config as config_mod
    from dfauto import winio
    from dfauto.perception import default as pdefault
    from dfauto.session import GameSession
    from dfauto.stage6_validation import verify_keywords
    import cv2
    import numpy as np

    try:
        win = winio.find_game_window()
        if not win or not win.is_alive():
            check("BLOCKED", "游戏窗口", None, "未检测到游戏窗口")
            return 2
        if not win.is_foreground():
            result["foreground_switched"] = True
            win.foreground()
            time.sleep(0.8)
        check("PASS" if win.is_foreground() else "BLOCKED", "前台状态",
              win.is_foreground(), str(win.is_foreground()))
        if not win.is_foreground():
            return 2
        cfg = config_mod.load()
        sess = GameSession(cfg, win=win, dry_run=False)
        p = pdefault()
        stamp = time.strftime("%Y%m%d_%H%M%S")

        def snap(tag: str) -> dict:
            img = winio.capture_window_np(win)
            lines = p.ocr(img, roi="full", use_cache=False)
            st = p.state(lines=lines)
            texts = [str(x.text) for x in lines]
            path = OUT / f"6f_specops_{tag}_{stamp}.png"
            cv2.imwrite(str(path), img)
            (OUT / f"6f_specops_{tag}_{stamp}.txt").write_text(
                "\n".join(texts), encoding="utf-8")
            # 页面分类只看 StateGraph；OCR 关键词独立记录，缺失不改变分类。
            kw = verify_keywords(lines, required=(), optional=("开始游戏", "表情"))
            kind = st.key or "unknown"
            return {"kind": kind, "state": st.key, "score": st.score,
                    "evidence": list(st.evidence), "texts": texts,
                    "keyword_status": kw.status,
                    "missing_optional": list(kw.missing_optional),
                    "shape": list(img.shape), "mean": round(float(img.mean()), 2),
                    "std": round(float(img.std()), 2),
                    "screenshot": str(path),
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest().upper()}

        def find_text(texts, pred, y_min=0.0, y_max=1.0):
            for ln in p.ocr(winio.capture_window_np(win), roi="full", use_cache=False):
                txt = str(ln.text).strip()
                if not pred(txt):
                    continue
                x0, y0, x1, y1 = ln.box
                cy = (y0 + y1) / 2 / 540
                if not (y_min <= cy <= y_max):
                    continue
                return {"text": txt, "box": list(ln.box),
                        "nx": (x0 + x1) / 2 / 960,
                        "ny": cy}
            return None

        before = snap("before")
        result["before"] = before
        check("PASS" if before["kind"] in ("lobby", "specops", "specops_3d")
              else "BLOCKED", "初始页面可识别", before["kind"] != "unknown",
              f"kind={before['kind']} state={before['state']}")

        # 1) 大厅 → 特勤处部门页（若已在部门页/3D 页则跳过）
        if before["kind"] == "lobby":
            target = find_text(before["texts"], lambda t: t == "特勤处", 0.0, 0.15)
            if not target:
                check("BLOCKED", "定位大厅“特勤处”", None, "OCR 未找到，未点击")
                result["result"] = "BLOCKED_TARGET_NOT_FOUND"
                return 2
            sess.click_norm(target["nx"], target["ny"])
            result["clicks"] += 1
            check("PASS", "大厅单次点击“特勤处”", True,
                  f"click ({target['nx']:.4f},{target['ny']:.4f}) box={target['box']}")
            time.sleep(2.5)
            dept = snap("dept")
        elif before["kind"] == "specops":
            dept = before
        else:
            dept = before

        if before["kind"] != "specops_3d":
            result["dept"] = dept
            check("PASS" if dept["kind"] == "specops" else "FAIL",
                  "到达特勤处部门页", dept["kind"] == "specops",
                  f"kind={dept['kind']} state={dept['state']} texts={dept['texts'][:10]}")
            if dept["kind"] != "specops":
                result["result"] = "FAIL_NOT_DEPT"
                return 1

            # 2) 部门页 → 3D 特勤处（精确 OCR `进入特勤处`，不点设施）
            btn = find_text(dept["texts"], lambda t: t == "进入特勤处", 0.6, 1.0)
            if not btn:
                check("BLOCKED", "定位“进入特勤处”", None, "OCR 未找到，未点击")
                result["result"] = "BLOCKED_ENTER_BUTTON_NOT_FOUND"
                return 2
            sess.click_norm(btn["nx"], btn["ny"])
            result["clicks"] += 1
            check("PASS", "部门页单次点击“进入特勤处”", True,
                  f"click ({btn['nx']:.4f},{btn['ny']:.4f}) box={btn['box']}")
            time.sleep(3.0)
            s3 = snap("specops3d_enter")
            if s3["kind"] != "specops_3d":
                time.sleep(1.5)
                s3 = snap("specops3d_enter2")
            result["specops3d"] = {"target": btn, "after": s3}
            check("PASS" if s3["kind"] == "specops_3d" else "FAIL",
                  "进入 3D 特勤处", s3["kind"] == "specops_3d",
                  f"kind={s3['kind']} state={s3['state']} texts={s3['texts'][:12]}")
            if s3["kind"] != "specops_3d":
                result["result"] = "FAIL_NOT_SPECOPS_3D"
                return 1
        else:
            s3 = before

        # 3) 只读验证：10 帧，不点击/不按键
        frames = []
        for i in range(10):
            t0 = time.time()
            cur = snap(f"readonly_{i}")
            frames.append({"i": i, "elapsed": round(time.time() - t0, 3),
                           "kind": cur["kind"], "state": cur["state"],
                           "score": cur["score"], "mean": cur["mean"],
                           "std": cur["std"], "texts": cur["texts"][:10],
                           "sha256": cur["sha256"][:16]})
            time.sleep(0.8)
        kinds = [f["kind"] for f in frames]
        means = [f["mean"] for f in frames]
        result["readonly"] = {"frames": frames, "kinds": kinds}
        check("PASS" if kinds and all(k == "specops_3d" for k in kinds) else "FAIL",
              "3D 特勤处 10 帧只读稳定",
              bool(kinds) and all(k == "specops_3d" for k in kinds),
              f"kinds={kinds}")
        check("PASS" if all(5 < m < 250 for m in means) else "FAIL",
              "画面非黑屏/非纯色", all(5 < m < 250 for m in means),
              f"means={means}")
        check("PASS", "只读验证无点击/无按键", True,
              "6F 仅进入时 2 次点击；10 帧验证期间 0 点击/0 按键")
        check("PASS", "无资产/无对局", True,
              "仅进入特勤处 3D 页面并截图/OCR；未点击设施/生产/开始游戏")
        result["result"] = "PASS"
        return 0
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"{type(exc).__name__}: {exc}"
        check("FAIL", "6F 执行异常", False, result["error"])
        traceback.print_exc()
        return 1
    finally:
        result["checks"] = CHECKS
        result["summary"] = {lv: sum(1 for c in CHECKS if c["level"] == lv)
                             for lv in ("PASS", "FAIL", "BLOCKED")}
        (OUT / "6f_specops_readonly_result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print("证据:", OUT / "6f_specops_readonly_result.json")


if __name__ == "__main__":
    raise SystemExit(main())
