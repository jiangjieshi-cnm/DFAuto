#!/usr/bin/env python
"""6I-Overnight：单设施只读导航（制药台/防具台）。

授权边界：只从目标文本明确识别的 specops 入口点击一次；进入后只截图/OCR/3 帧；
单次 ESC 返回 specops；失败即停，不重试，不 home，不点任何业务按钮。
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
sys.path.insert(0, str(ROOT / "tools"))
OUT = ROOT / "docs" / "audit" / "overnight_20261116"
FACILITIES = {"pharma": ("制药台", "facility_pharma"), "armor": ("防具台", "facility_armor")}
CHECKS: list[dict] = []


def check(level: str, name: str, ok: bool | None, detail: str = "") -> None:
    if level == "PASS" and not ok:
        level = "FAIL"
    CHECKS.append({"level": level, "name": name, "ok": bool(ok), "detail": str(detail)[:1800]})
    print(f"[{level}] {name}" + (f" :: {detail}" if detail else ""))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--facility", choices=sorted(FACILITIES), required=True)
    ap.add_argument("--execute", action="store_true")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    label, state_name = FACILITIES[args.facility]
    result = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "facility": label,
              "target_state": state_name, "clicks": 0, "keys": [], "checks": CHECKS,
              "steps": {}, "info": {}, "foreground_switched": False,
              "safety": {"asset_actions": 0, "match_entered": False,
                         "retries": 0, "home_calls": 0}}
    if not args.execute:
        check("BLOCKED", "执行授权", None, "缺少 --execute")
        return 2

    # 实际截止时间门禁
    from overnight_deadline import require
    gate = require("input")
    result["deadline_gate"] = gate
    check("PASS" if gate["allowed"] else "BLOCKED", "截止时间门禁", gate["allowed"],
          f"07:50 前剩余 {gate['minutes_to_hard_stop']} 分钟")
    if not gate["allowed"]:
        result["result"] = "BLOCKED_DEADLINE"
        (OUT / f"overnight_{args.facility}_result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        return 2

    from dfauto import config as config_mod
    from dfauto import winio
    from dfauto.facility_info import read_facility_info
    from dfauto.perception import default as pdefault
    from dfauto.session import GameSession
    from dfauto.stage6_validation import frame_stability
    import cv2

    stamp = time.strftime("%Y%m%d_%H%M%S")
    try:
        win = winio.find_game_window()
        if not win or not win.is_alive():
            check("BLOCKED", "游戏进程/窗口", None, "未检测到游戏窗口")
            result["result"] = "BLOCKED_NO_WINDOW"
            return 2
        result["process"] = {"pid": getattr(win, "pid", None),
                             "hwnd": getattr(win, "hwnd", None), "alive": bool(win.is_alive())}
        if not win.is_foreground():
            win.foreground()
            result["foreground_switched"] = True
            time.sleep(0.8)
        fg = bool(win.is_foreground())
        check("PASS" if fg else "BLOCKED", "前台状态", fg, str(fg))
        if not fg:
            result["result"] = "BLOCKED_NOT_FOREGROUND"
            return 2
        cfg = config_mod.load()
        sess = GameSession(cfg, win=win, dry_run=False)
        p = pdefault()

        def snap(tag: str) -> dict:
            img = winio.capture_window_np(win)
            if img is None or getattr(img, "size", 0) == 0:
                raise RuntimeError(f"截图失败: {tag}")
            lines = p.ocr(img, roi="full", use_cache=False)
            st = p.state(lines=lines)
            texts = [str(x.text) for x in lines]
            path = OUT / f"overnight_{args.facility}_{tag}_{stamp}.png"
            cv2.imwrite(str(path), img)
            (OUT / f"overnight_{args.facility}_{tag}_{stamp}.txt").write_text(
                "\n".join(texts), encoding="utf-8")
            return {"state": st.key, "score": st.score, "evidence": list(st.evidence),
                    "texts": texts, "shape": list(img.shape),
                    "screenshot": str(path),
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest().upper()}

        def find_text(lines, text: str, y_min=0.0, y_max=1.0):
            for ln in lines:
                if str(ln.text).strip() != text:
                    continue
                x0, y0, x1, y1 = ln.box
                cy = (y0 + y1) / 2 / 540
                if y_min <= cy <= y_max:
                    return {"text": text, "box": [x0, y0, x1, y1],
                            "nx": (x0 + x1) / 2 / 960, "ny": cy}
            return None

        def is_lobby(s):
            b = "".join(s["texts"])
            return s["state"] == "lobby" or "行前备战" in b or "显示装备" in b

        def is_specops(s):
            b = "".join(s["texts"])
            return s["state"] == "specops" or ("升级制造" in b and "Lv." not in b)

        def gate_input(tag: str) -> bool:
            g = require("input")
            result.setdefault("deadline_input_checks", []).append({"tag": tag, **g})
            check("PASS" if g["allowed"] else "BLOCKED", f"输入前截止门禁:{tag}",
                  g["allowed"], f"hard_stop 剩余 {g['minutes_to_hard_stop']} 分钟")
            return bool(g["allowed"])

        before = snap("00_before")
        result["steps"]["before"] = before
        # 允许：大厅 -> specops 一次（若当前不是 specops）
        if is_specops(before):
            current = before
            check("PASS", "起始页为 specops", True, f"state={before['state']}")
        elif is_lobby(before):
            target = find_text(p.ocr(winio.capture_window_np(win), roi="full", use_cache=False),
                               "特勤处", 0.0, 0.15)
            if not target:
                check("BLOCKED", "定位大厅“特勤处”", None, "OCR 未找到，0 点击")
                result["result"] = "BLOCKED_LOBBY_TARGET"
                return 2
            if not gate_input("lobby_特勤处"):
                result["result"] = "BLOCKED_DEADLINE"
                return 2
            sess.click_norm(target["nx"], target["ny"])
            result["clicks"] += 1
            check("PASS", "大厅单击“特勤处”1 次", True,
                  f"({target['nx']:.4f},{target['ny']:.4f}) box={target['box']}")
            time.sleep(2.5)
            current = snap("01_specops")
            result["steps"]["specops"] = current
            check("PASS" if is_specops(current) else "FAIL", "到达 specops",
                  is_specops(current), f"state={current['state']} texts={current['texts'][:12]}")
            if not is_specops(current):
                result["result"] = "FAIL_NOT_SPECOPS"
                return 1
        else:
            check("BLOCKED", "起始页非 lobby/specops", None,
                  f"state={before['state']} texts={before['texts'][:12]}")
            result["result"] = "BLOCKED_UNKNOWN_START"
            return 2

        # 目标设施入口：精确 OCR 文本
        target = find_text(p.ocr(winio.capture_window_np(win), roi="full", use_cache=False),
                           label, 0.15, 0.95)
        if not target:
            check("BLOCKED", f"定位“{label}”入口", None, "OCR 未找到，0 点击")
            result["result"] = "BLOCKED_TARGET_NOT_FOUND"
            return 2
        if not gate_input(f"设施_{label}"):
            result["result"] = "BLOCKED_DEADLINE"
            return 2
        sess.click_norm(target["nx"], target["ny"])
        result["clicks"] += 1
        check("PASS", f"specops 单击“{label}”1 次", True,
              f"({target['nx']:.4f},{target['ny']:.4f}) box={target['box']}")
        time.sleep(2.2)

        frames = [snap("02_detail")]
        for i in range(2):
            time.sleep(0.8)
            frames.append(snap(f"03_frame{i + 2}"))
        result["steps"]["detail_frames"] = frames

        title_text = ""
        try:
            title_lines = p.ocr(winio.capture_window_np(win), roi="facility_detail.title",
                                use_cache=False)
            title_text = "".join(str(x.text) for x in title_lines)
        except Exception as exc:  # noqa: BLE001
            check("FAIL", "标题 ROI OCR", False, f"{type(exc).__name__}: {exc}")
            result["result"] = "FAIL_TITLE_ROI"
            return 1
        full_blob = "".join(frames[0]["texts"])
        title_ok = label in title_text
        manufacture_ok = "制造" in full_blob
        check("PASS" if title_ok else "FAIL", f"标题 ROI 包含“{label}”", title_ok, title_text)
        check("PASS" if manufacture_ok else "FAIL", "页面含“制造”", manufacture_ok,
              "辅助证据，不点击")
        states = [f["state"] for f in frames]
        stable = frame_stability(states)
        result["stability"] = stable
        check("PASS" if stable["stable"] else "FAIL", "详情页 3 帧稳定",
              stable["stable"], str(stable))
        if not (title_ok and manufacture_ok and stable["stable"]):
            result["result"] = "FAIL_PAGE_MISMATCH"
            return 1
        # 标题是核心证据；分类器若仍是旧 unknown/弱签名，记录警告，不伪造状态。
        check("PASS" if frames[0]["state"] else "WARN", "分类器状态存在",
              bool(frames[0]["state"]), f"state={frames[0]['state']}（标题已确认 {label}）")

        info_lines = [type("T", (), {"text": t, "score": 1.0, "box": (0, 0, 0, 0)})()
                      for t in frames[0]["texts"]]
        info = read_facility_info(info_lines, title_lines=title_lines,
                                  product_grid_visible=None)
        result["info"] = info.as_dict()
        result["title_roi_text"] = title_text
        check("PASS", "只读信息已记录", True,
              f"name={info.facility_name} level={info.facility_level}")

        # 返回：只按一次 ESC，然后截图
        if not gate_input("esc_return"):
            result["result"] = "BLOCKED_DEADLINE"
            return 2
        sess.press("esc")
        result["keys"].append("esc")
        time.sleep(1.8)
        back = snap("04_back_specops")
        result["steps"]["back_specops"] = back
        check("PASS" if is_specops(back) else "FAIL", "ESC 后返回 specops",
              is_specops(back), f"state={back['state']} texts={back['texts'][:12]}")
        if not is_specops(back):
            result["result"] = "FAIL_BACK_SPECOPS"
            return 1
        check("PASS", "总点击=2（大厅特勤处+设施）" if result["clicks"] == 2
              else f"总点击={result['clicks']}", result["clicks"] in (1, 2), str(result["clicks"]))
        check("PASS", "总 ESC=1", len(result["keys"]) == 1, str(result["keys"]))
        check("PASS", "无资产/无对局/无 home/无重试", True,
              "未点击制造/升级/领取/购买/出售/兑换/开始游戏；未 home")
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
                             for lv in ("PASS", "FAIL", "BLOCKED", "WARN")}
        (OUT / f"overnight_{args.facility}_result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print("证据:", OUT / f"overnight_{args.facility}_result.json")


if __name__ == "__main__":
    raise SystemExit(main())
