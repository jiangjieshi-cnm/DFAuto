#!/usr/bin/env python
"""6G 首次设施只读导航：技术中心（严格按 6g_first_facility_plan.md）。

只允许：
  大厅 1 次点击「特勤处」→ 部门页 1 次点击「技术中心」→ 只读识别 → ESC×2。

禁止：
  制造/升级/领取/购买/出售/兑换/开始游戏；home()；自动重试；第二个设施。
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
                   "detail": str(detail)[:2000]})
    print(f"[{level}] {name}" + (f" :: {detail}" if detail else ""))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--execute", action="store_true")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    result = {
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "plan": "docs/audit/stage6_logs/6g_first_facility_plan.md",
        "facility": "技术中心",
        "checks": CHECKS,
        "foreground_switched": False,
        "clicks": 0,
        "keys": [],
        "steps": {},
        "info": {},
        "safety": {"asset_actions": 0, "match_entered": False,
                   "retries": 0, "home_calls": 0},
    }
    if not args.execute:
        check("BLOCKED", "执行授权", None, "缺少 --execute")
        return 2

    from dfauto import config as config_mod
    from dfauto import winio
    from dfauto.perception import default as pdefault
    from dfauto.session import GameSession
    from dfauto.stage6_validation import frame_stability, verify_keywords
    import cv2

    try:
        win = winio.find_game_window()
        if not win or not win.is_alive():
            check("BLOCKED", "游戏进程/窗口", None, "未检测到游戏窗口")
            result["result"] = "BLOCKED_NO_WINDOW"
            return 2
        result["process"] = {"pid": getattr(win, "pid", None),
                             "hwnd": getattr(win, "hwnd", None),
                             "alive": bool(win.is_alive())}
        if not win.is_foreground():
            if result["foreground_switched"]:
                check("BLOCKED", "前台状态", None, "不允许第二次切前台")
                result["result"] = "BLOCKED_NOT_FOREGROUND"
                return 2
            result["foreground_switched"] = True
            win.foreground()
            time.sleep(0.8)
        fg = bool(win.is_foreground())
        check("PASS" if fg else "BLOCKED", "前台状态", fg, str(fg))
        if not fg:
            result["result"] = "BLOCKED_NOT_FOREGROUND"
            return 2
        cfg = config_mod.load()
        sess = GameSession(cfg, win=win, dry_run=False)
        p = pdefault()
        stamp = time.strftime("%Y%m%d_%H%M%S")

        def snap(tag: str) -> dict:
            img = winio.capture_window_np(win)
            if img is None or getattr(img, "size", 0) == 0:
                raise RuntimeError(f"截图失败: {tag}")
            lines = p.ocr(img, roi="full", use_cache=False)
            st = p.state(lines=lines)
            texts = [str(x.text) for x in lines]
            path = OUT / f"6g_tech_{tag}_{stamp}.png"
            cv2.imwrite(str(path), img)
            (OUT / f"6g_tech_{tag}_{stamp}.txt").write_text(
                "\n".join(texts), encoding="utf-8")
            kw = verify_keywords(lines, required=(), optional=("制造", "满级"))
            return {"state": st.key, "score": st.score,
                    "evidence": list(st.evidence), "texts": texts,
                    "keyword_status": kw.status,
                    "missing_optional": list(kw.missing_optional),
                    "shape": list(img.shape), "screenshot": str(path),
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest().upper()}

        def find_text(lines, text: str, y_min=0.0, y_max=1.0):
            for ln in lines:
                t = str(ln.text).strip()
                if t != text:
                    continue
                x0, y0, x1, y1 = ln.box
                cy = (y0 + y1) / 2 / 540
                if not (y_min <= cy <= y_max):
                    continue
                return {"text": t, "box": [x0, y0, x1, y1],
                        "nx": (x0 + x1) / 2 / 960, "ny": cy}
            return None

        def is_lobby(s: dict) -> bool:
            blob = "".join(s["texts"])
            return s["state"] == "lobby" or "行前备战" in blob or "显示装备" in blob

        def is_specops(s: dict) -> bool:
            blob = "".join(s["texts"])
            return s["state"] == "specops" or ("升级制造" in blob and "技术中心" in blob)

        # S0 当前页面
        before = snap("00_lobby_before")
        result["steps"]["lobby_before"] = before
        check("PASS" if is_lobby(before) else "BLOCKED", "S0 当前为大厅",
              is_lobby(before), f"state={before['state']} texts={before['texts'][:12]}")
        if not is_lobby(before):
            result["result"] = "BLOCKED_NOT_LOBBY"
            check("BLOCKED", "初始非大厅，0 点击停止", None, "不擅自回档")
            return 2

        # S1 大厅 -> 部门页：只点击一次
        target = find_text(p.ocr(winio.capture_window_np(win), roi="full", use_cache=False),
                           "特勤处", 0.0, 0.15)
        if not target:
            check("BLOCKED", "定位大厅“特勤处”", None, "OCR 未找到，0 点击")
            result["result"] = "BLOCKED_LOBBY_TARGET_NOT_FOUND"
            return 2
        sess.click_norm(target["nx"], target["ny"])
        result["clicks"] += 1
        check("PASS", "S1 大厅单击“特勤处”1 次", True,
              f"({target['nx']:.4f},{target['ny']:.4f}) box={target['box']}")
        time.sleep(2.5)
        specops = snap("01_specops_after")
        result["steps"]["specops_after"] = specops
        check("PASS" if is_specops(specops) else "FAIL", "S1 到达部门页",
              is_specops(specops), f"state={specops['state']} texts={specops['texts'][:15]}")
        if not is_specops(specops):
            result["result"] = "FAIL_NOT_SPECOPS"
            return 1

        # S2 部门页 -> 技术中心：只点击一次
        tech = find_text(p.ocr(winio.capture_window_np(win), roi="full", use_cache=False),
                         "技术中心", 0.15, 0.45)
        if not tech:
            check("BLOCKED", "定位部门页“技术中心”", None, "OCR 未找到，0 点击")
            result["result"] = "BLOCKED_TECH_TARGET_NOT_FOUND"
            return 2
        sess.click_norm(tech["nx"], tech["ny"])
        result["clicks"] += 1
        check("PASS", "S2 部门页单击“技术中心”1 次", True,
              f"({tech['nx']:.4f},{tech['ny']:.4f}) box={tech['box']}")
        time.sleep(2.2)
        d1 = snap("02_detail_after")
        result["steps"]["detail_after"] = d1

        # S3 详情页：标题 ROI + 制造 + 3 帧稳定
        title_text = ""
        try:
            title_lines = p.ocr(winio.capture_window_np(win), roi="facility_detail.title",
                                use_cache=False)
            title_text = "".join(str(x.text) for x in title_lines)
        except Exception as exc:  # noqa: BLE001
            check("FAIL", "S3 标题 ROI OCR", False, f"{type(exc).__name__}: {exc}")
            result["result"] = "FAIL_TITLE_ROI"
            return 1
        full_blob = "".join(d1["texts"])
        title_ok = "技术中心" in title_text
        manufacture_ok = "制造" in full_blob
        check("PASS" if title_ok else "FAIL", "S3 标题 ROI=技术中心", title_ok, title_text)
        check("PASS" if manufacture_ok else "FAIL", "S3 页面含“制造”", manufacture_ok,
              "仅作为页面辅助证据，不点击")
        if not (title_ok and manufacture_ok):
            result["result"] = "FAIL_DETAIL_PAGE_MISMATCH"
            return 1

        frames = [d1]
        for i in range(2):
            time.sleep(0.8)
            frames.append(snap(f"03_detail_frame{i + 2}"))
        states = [f["state"] for f in frames]
        stable = frame_stability(states)
        result["steps"]["detail_frames"] = frames
        result["detail_stability"] = stable
        check("PASS" if stable["stable"] else "FAIL", "S3 详情页 3 帧稳定",
              stable["stable"], str(stable))
        if not stable["stable"]:
            result["result"] = "FAIL_UNSTABLE_DETAIL"
            return 1
        # 当前生产网络尚未加入 facility_tech；legacy 分类 facility_bullets 但标题 ROI 已确认技术中心。
        classifier_ok = states[0] in ("facility_tech", "facility_bullets")
        check("PASS" if classifier_ok else "FAIL", "S3 页面分类可解释",
              classifier_ok, f"legacy_state={states[0]}（标题 ROI 已确认技术中心）")
        if not classifier_ok:
            result["result"] = "FAIL_CLASSIFIER_UNKNOWN"
            return 1

        # S4 只读信息（不可见 -> UNKNOWN，不推测）
        def find_line(pred):
            for ln in d1["texts"]:
                if pred(ln):
                    return ln
            return None

        level = find_line(lambda t: "Lv." in t or "满级" in t) or "UNKNOWN"
        info = {
            "facility_name": "技术中心" if title_ok else "UNKNOWN",
            "level": level,
            "production_slots": "UNKNOWN",
            "production_status": "UNKNOWN",
            "visible_material_count": "UNKNOWN",
            "visible_production_time": "UNKNOWN",
            "product_info": "UNKNOWN",
            "product_grid_visible": "制造" in full_blob,
            "unknown_reasons": {
                "production_slots": "详情页未显示可判定槽位字段",
                "production_status": "详情页未显示明确生产状态",
                "visible_material_count": "详情页未显示可读材料数量",
                "visible_production_time": "详情页未显示可读剩余时间",
                "product_info": "仅见产品网格图标，未逐项读取名称",
            },
            "raw_texts": d1["texts"],
            "title_roi_text": title_text,
        }
        result["info"] = info
        check("PASS", "S4 只读信息已记录；不可见字段 UNKNOWN", True,
              f"name={info['facility_name']} level={info['level']}")

        # S5 返回：详情 -> specops
        sess.press("esc")
        result["keys"].append("esc#1")
        time.sleep(1.8)
        back1 = snap("04_back_specops")
        result["steps"]["back_specops"] = back1
        check("PASS" if is_specops(back1) else "FAIL", "S5 ESC#1 返回部门页",
              is_specops(back1), f"state={back1['state']} texts={back1['texts'][:12]}")
        if not is_specops(back1):
            result["result"] = "FAIL_BACK_SPECOPS"
            return 1

        # S6 返回：specops -> lobby
        sess.press("esc")
        result["keys"].append("esc#2")
        time.sleep(1.8)
        back2 = snap("05_back_lobby")
        result["steps"]["back_lobby"] = back2
        check("PASS" if is_lobby(back2) else "FAIL", "S6 ESC#2 返回大厅",
              is_lobby(back2), f"state={back2['state']} texts={back2['texts'][:12]}")
        if not is_lobby(back2):
            result["result"] = "FAIL_BACK_LOBBY"
            return 1

        check("PASS", "总点击次数=2", result["clicks"] == 2, str(result["clicks"]))
        check("PASS", "总 ESC 次数=2", len(result["keys"]) == 2, str(result["keys"]))
        check("PASS", "无资产/无对局/无 home/无重试", True,
              "未点击制造/升级/领取/购买/出售/兑换/开始游戏；未调用 home()")
        result["result"] = "PASS"
        return 0
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"{type(exc).__name__}: {exc}"
        check("FAIL", "执行异常，立即停止", False, result["error"])
        traceback.print_exc()
        result["result"] = "FAIL_EXCEPTION"
        return 1
    finally:
        result["checks"] = CHECKS
        result["summary"] = {lv: sum(1 for c in CHECKS if c["level"] == lv)
                             for lv in ("PASS", "FAIL", "BLOCKED")}
        result["clicks"] = result.get("clicks", 0)
        result["keys"] = result.get("keys", [])
        result["safety"]["asset_actions"] = 0
        result["safety"]["match_entered"] = False
        result["safety"]["retries"] = 0
        result["safety"]["home_calls"] = 0
        (OUT / "6g_tech_readonly_result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print("证据:", OUT / "6g_tech_readonly_result.json")


if __name__ == "__main__":
    raise SystemExit(main())
