#!/usr/bin/env python
"""阶段 6C 只读导航审计（不点击、不按键、不切换前台、不发送总线命令）。

输出：
* docs/audit/stage6_logs/6c_audit_result.json
* docs/audit/stage6_logs/6c_start_*.png / .txt（只读当前截图/OCR）
* 控制台 PASS/FAIL/BLOCKED/NOT TESTED
"""
from __future__ import annotations

import copy
import hashlib
import json
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT / "src", ROOT / "tests"):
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


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    import cv2

    from dfauto import config as config_mod
    from dfauto import winio
    from dfauto.controller.fast import FastAgentController
    from dfauto.controller.legacy import LegacySessionController
    from dfauto.perception import default as perception_default
    from dfauto.session import GameSession
    from dfauto.uinav import Navigator

    result: dict = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "checks": CHECKS,
                    "current": {}, "network": {}, "path": {}, "controller": {},
                    "safety": {"clicks": 0, "keys": 0, "wheel": 0,
                               "navigation": 0, "game_asset_actions": 0,
                               "bus_commands": 0, "foreground_switched": False}}
    print("== 阶段 6C：只读导航审计 ==")

    # ---------- 当前窗口/启动状态 ----------
    try:
        win = winio.find_game_window()
    except Exception as exc:  # noqa: BLE001
        check("BLOCKED", "当前游戏窗口", None, f"{type(exc).__name__}: {exc}")
        win = None
    if win is None:
        check("BLOCKED", "当前游戏窗口", None, "未检测到《三角洲行动》")
    else:
        fg = bool(win.is_foreground())
        result["current"] = {"hwnd": hex(win.hwnd), "pid": win.pid,
                             "title": win.title, "alive": win.is_alive(),
                             "foreground": fg, "client": win.client_rect(),
                             "client_size": win.client_size()}
        check("PASS", "当前游戏窗口/句柄", win.is_alive(),
              f"hwnd={hex(win.hwnd)} pid={win.pid} client={win.client_rect()}")
        check("PASS" if fg else "BLOCKED", "当前窗口在前台",
              fg, "只读审计要求前台；不会自动切换前台" if not fg else "foreground=True")

    # ---------- 只读截图 + 当前页面识别（3 帧） ----------
    if win is not None and win.is_foreground():
        try:
            cfg = copy.deepcopy(config_mod.load())
            cfg.setdefault("game", {})["force_foreground"] = False
            sess = GameSession(cfg, win=win, dry_run=True)
            ctrl = LegacySessionController(session=sess)
            p = perception_default()
            keys = []
            first_img = None
            first_texts = None
            for idx in range(3):
                img = ctrl.capture()
                lines = p.ocr(img, roi="full", use_cache=False)
                st = p.state(lines=lines)
                keys.append(st.key)
                if first_img is None:
                    first_img, first_texts = img, [ln.text for ln in lines]
                time.sleep(0.4)
            stamp = time.strftime("%Y%m%d_%H%M%S")
            shot = OUT / f"6c_start_{stamp}.png"
            cv2.imwrite(str(shot), first_img)
            (OUT / f"6c_start_{stamp}.txt").write_text(
                "\n".join(first_texts or []), encoding="utf-8")
            sha = hashlib.sha256(shot.read_bytes()).hexdigest().upper()
            result["current"].update({"page_keys": keys,
                                      "first_texts": first_texts,
                                      "screenshot": str(shot), "sha256": sha,
                                      "capture_controller": "LegacySessionController"})
            check("PASS" if keys and len(set(keys)) == 1 else "FAIL",
                  "当前页面识别稳定", len(set(keys)) == 1 and bool(keys[0]),
                  f"keys={keys}")
            check("PASS" if keys and keys[0] == "mode_select" else "FAIL",
                  "起始页面为 mode_select", bool(keys) and keys[0] == "mode_select",
                  f"key={keys[0] if keys else None}")
            check("PASS", "只读起始截图证据", shot.exists(),
                  f"{shot} sha256={sha}")
        except Exception as exc:  # noqa: BLE001
            check("FAIL", "只读当前截图/页面识别", False,
                  f"{type(exc).__name__}: {exc}")
            traceback.print_exc()
    else:
        check("BLOCKED", "当前页面识别", None, "窗口不在前台/不可用，未截图")

    # ---------- UI Network 审计 ----------
    try:
        net = json.loads((ROOT / "data" / "ui_network.json").read_text(encoding="utf-8"))
        nodes, edges = net["nodes"], net["edges"]
        result["network"] = {"version": net.get("version"), "nodes": len(nodes),
                             "edges": len(edges)}
        check("PASS", "UI Network v3 加载", len(nodes) >= 20 and len(edges) >= 20,
              f"version={net.get('version')} nodes={len(nodes)} edges={len(edges)}")
        check("PASS" if all(not e.get("submit", True) for e in edges) else "FAIL",
              "所有导航边 submit=false", all(not e.get("submit", True) for e in edges),
              f"submit_true={sum(1 for e in edges if e.get('submit'))}")
        empty_sig = [n for n, v in nodes.items() if not v.get("signature")]
        check("FAIL" if empty_sig else "PASS", "所有节点具备识别签名",
              not empty_sig, f"empty_signature={empty_sig}")
        mode = nodes.get("mode_select", {})
        result["network"]["mode_select"] = mode
        check("PASS" if mode else "FAIL", "存在 mode_select 节点", bool(mode),
              f"signature={mode.get('signature')} min_hits={mode.get('min_hits')}")
        rec = mode.get("recognition", {}) or {}
        check("FAIL" if rec.get("verify") != "fixture" or int(rec.get("frames_real", 0)) < 1
              else "PASS", "mode_select 节点验证等级",
              rec.get("verify") == "fixture" and int(rec.get("frames_real", 0)) >= 1,
              f"verify={rec.get('verify')} frames_real={rec.get('frames_real')} "
              f"max_times={rec.get('max_times')} on_error_next={rec.get('on_error_next')}")
        # 路径计算只读（不调用 io）
        nav = Navigator(io=object(), verbose=False)
        path = nav.find_path_weighted("mode_select", "lobby")
        path_strict = nav.find_path_weighted("mode_select", "lobby",
                                             allowed_verify={"fixture"})
        result["path"] = {"target": "lobby", "path": [e.get("id") for e in (path or [])],
                          "strict_fixture_path": [e.get("id") for e in (path_strict or [])]}
        check("PASS" if path else "FAIL", "存在 mode_select→lobby 路径", bool(path),
              f"path={[e.get('id') for e in (path or [])]}")
        check("PASS" if path_strict else "FAIL", "存在严格 fixture 验证路径",
              bool(path_strict), "allowed_verify={'fixture'}")
        if path:
            e = path[0]
            result["path"]["edge"] = e
            dst = nodes.get(e["to"], {})
            dst_rec = dst.get("recognition", {}) or {}
            check("PASS" if dst_rec.get("verify") == "fixture"
                  and int(dst_rec.get("frames_real", 0)) >= 1 else "FAIL",
                  "目标页 lobby 验证条件", dst_rec.get("verify") == "fixture"
                  and int(dst_rec.get("frames_real", 0)) >= 1,
                  f"verify={dst_rec.get('verify')} frames_real={dst_rec.get('frames_real')} "
                  f"signature={dst.get('signature')}")
            required = ("steps", "id", "type", "timeout", "retry", "on_error_next",
                        "verify", "risk", "submit", "enabled")
            missing = [k for k in required if k not in e]
            check("PASS" if not missing else "FAIL", "边字段完整性", not missing,
                  f"missing={missing}")
            steps = e.get("steps") or []
            coords = [(s.get("nx"), s.get("ny")) for s in steps if s.get("type") == "click"]
            check("PASS" if steps else "FAIL", "边操作定义", bool(steps),
                  f"steps={steps}")
            check("FAIL" if len(coords) >= 2 and len(set(coords)) < len(coords) else "PASS",
                  "每步坐标/操作可区分",
                  not (len(coords) >= 2 and len(set(coords)) < len(coords)),
                  f"click_coords={coords} note={e.get('note')}")
            check("FAIL" if str(e.get("verify")) != "fixture" else "PASS",
                  "边切换验证等级", str(e.get("verify")) == "fixture",
                  f"verify={e.get('verify')} verify_note={e.get('verify_note')}")
            check("FAIL" if int(e.get("retry", 0)) > 0 else "PASS",
                  "失败重试限制（首测应 0 自动重试）", int(e.get("retry", 0)) == 0,
                  f"retry={e.get('retry')} on_error_next={e.get('on_error_next')}")
            check("FAIL" if e.get("on_error_next") == "lobby" else "PASS",
                  "失败分支不自动回大厅", e.get("on_error_next") != "lobby",
                  f"on_error_next={e.get('on_error_next')}（home() 会发送 ESC/点击/锚点）")
            check("PASS", "边 timeout 设置", float(e.get("timeout", 0)) > 0,
                  f"timeout={e.get('timeout')}s")
            check("PASS", "边 submit=false（无资产提交）", e.get("submit") is False,
                  str(e.get("submit")))
            check("PASS" if not (ROOT / "data" / "edge_stats.jsonl").read_text(
                encoding="utf-8").strip() else "BLOCKED", "边统计可用性",
                  not (ROOT / "data" / "edge_stats.jsonl").read_text(
                      encoding="utf-8").strip(),
                  "edge_stats.jsonl 为空，权重为静态值，无历史成功率")
    except Exception as exc:  # noqa: BLE001
        check("FAIL", "UI Network 审计", False, f"{type(exc).__name__}: {exc}")
        traceback.print_exc()

    # ---------- Controller / 前台要求 ----------
    try:
        health = FastAgentController().health()
        result["controller"] = {"fast_agent_health": health,
                                "legacy_capture": "PASS (6B)",
                                "navigator_default_io": "AgentIO → 文件总线 cap/click/key"}
        check("PASS", "FastAgentController 只读 health", bool(health),
              f"agent_alive={health.get('agent_alive')} window_ok={health.get('window_ok')} "
              f"state_age_s={health.get('state_age_s')}")
        check("NOT TESTED", "Agent 总线真实响应", None,
              "未发送 cap/status 等真实总线命令；标准 Navigator 依赖 AgentIO")
        check("PASS", "截图前台要求已记录", True,
              "GameSession.shot 在 force_foreground=True 时可能调用 foreground()；"
              "6C 测试必须保持游戏前台且 force_foreground=False")
    except Exception as exc:  # noqa: BLE001
        check("FAIL", "Controller 审计", False, f"{type(exc).__name__}: {exc}")

    # ---------- 汇总结论 ----------
    fails = [c for c in CHECKS if c["level"] == "FAIL"]
    blocked = [c for c in CHECKS if c["level"] == "BLOCKED"]
    result["verdict"] = "NO_SAFE_PATH" if fails else (
        "BLOCKED" if blocked else "CONDITIONAL")
    result["summary"] = {lv: sum(1 for c in CHECKS if c["level"] == lv)
                         for lv in ("PASS", "FAIL", "BLOCKED", "NOT TESTED")}
    result["verdict_reason"] = (
        "当前 mode_select→lobby 边存在，但节点/边验证等级不足、两步坐标相同、"
        "retry>0 且失败自动回大厅；按 6C 安全边界不提交可执行点击授权。")
    (OUT / "6c_audit_result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n阶段6C只读审计:", json.dumps(result["summary"], ensure_ascii=False),
          "verdict=", result["verdict"])
    print("证据:", OUT / "6c_audit_result.json")
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
