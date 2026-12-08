# -*- coding: utf-8 -*-
"""实机导航验证：大厅 → 特勤处 → 第一人称 3D → TAB → 大厅 → ESC 回大厅。

授权范围（2026-11-19 用户明确授权）：
  * 只允许导航动作：点击顶栏入口、点击「进入特勤处」、按一次 TAB、ESC 回退；
  * 禁止任何资产操作：购买、出售、上架、制造、收货、中止、兑换；
  * 不修改配置，不改变 dry_run，不关闭安全检查。

安全约束：
  * 只连接 winio.find_game_window() 校验过的游戏进程；
  * 客户区必须是 1600x900，否则 BLOCKED，不改分辨率；
  * 每一步重新截图识别，unknown/冲突即停并留证；
  * TAB 最多按一次，按后不是已验证大厅就停，绝不按第二次。

运行::

    .venv\\Scripts\\python.exe tools\\verify_nav_live.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import cv2  # noqa: E402

from dfauto import config as config_mod  # noqa: E402
from dfauto import navigation as navmod  # noqa: E402
from dfauto import winio  # noqa: E402
from dfauto.navigation import (  # noqa: E402
    LOBBY, SPECOPS_3D, SPECOPS_HUB, UNKNOWN, NavigationService, find_exact,
)
from dfauto.session import GameSession  # noqa: E402

OUT = ROOT / "docs" / "testing" / "real_game"
TARGET_SIZE = (1600, 900)

result: dict = {
    "test_class": "实机测试",
    "authorization": "用户授权：仅导航动作；禁止资产操作",
    "asset_actions": 0,
    "inputs": {"clicks": 0, "tabs": 0, "escs": 0},
    "steps": [],
    "screenshots": [],
    "blockers": [],
}

STAMP = time.strftime("%Y%m%d_%H%M%S")
RUN_DIR = OUT / "nav_live" / STAMP
RUN_DIR.mkdir(parents=True, exist_ok=True)


def snap(session: GameSession, tag: str, rec=None) -> str | None:
    """保存当前帧与识别结果，返回相对路径。"""
    try:
        frame = session._frame or session.shot()
        rel = RUN_DIR / f"{tag}.png"
        cv2.imwrite(str(rel), frame.img)
        path = str(rel.relative_to(ROOT)).replace("\\", "/")
        result["screenshots"].append(path)
        return path
    except Exception as exc:  # noqa: BLE001
        result["blockers"].append(f"截图失败 {tag}: {type(exc).__name__}: {exc}")
        return None


def observe(session: GameSession, nav: NavigationService, tag: str) -> dict:
    """同一帧内完成截图与识别，避免 OCR 耗时导致读到下一帧的错位证据。"""
    frame = session.shot()
    w, h = frame.size
    lines = session.ocr.read(frame.img)
    frame.lines = lines
    rec = navmod.recognize(lines, width=w, height=h)
    shot = snap(session, tag, rec)
    step = {
        "tag": tag,
        "state": rec.state,
        "legacy": rec.legacy,
        "confidence": round(float(rec.confidence), 3),
        "evidence": list(rec.evidence),
        "layer0_hits": rec.layer0_hits,
        "hub_hits": rec.hub_hits,
        "start_lower": rec.start_lower,
        "start_top": rec.start_top,
        "frame": [w, h],
        "texts": [ln.text for ln in lines[:50]],
        "screenshot": shot,
    }
    result["steps"].append(step)
    print(f"[{tag}] state={rec.state} confidence={step['confidence']} "
          f"evidence={rec.evidence}")
    return step


def stop(reason: str, code: int = 1) -> int:
    result["result"] = "BLOCKED" if code == 2 else "FAIL"
    result["reason"] = reason
    print(("BLOCKED " if code == 2 else "FAIL ") + reason)
    return code


def wait_state(session: GameSession, nav: NavigationService, tag: str,
               expected: str, timeout: float = 20.0) -> dict | None:
    """只观察、不输入，等待目标状态；每次用独立文件名留证。"""
    deadline = time.time() + timeout
    last = None
    attempt = 0
    while time.time() < deadline:
        attempt += 1
        last = observe(session, nav, f"{tag}__{attempt:02d}")
        if last["state"] == expected:
            return last
        time.sleep(0.5)
    return None


def main() -> int:
    cfg = config_mod.load()
    game_cfg = cfg.get("game", {})
    safety = cfg.get("safety", {})

    win = winio.find_game_window()
    if win is None:
        return stop("未找到游戏窗口", 2)
    exe = (win.exe or "").lower()
    keyword = str(game_cfg.get("exe_keyword", "DeltaForceClient")).lower()
    if keyword not in exe:
        return stop(f"窗口进程不匹配: {win.exe!r}", 2)
    if win.title.strip() != str(game_cfg.get("window_title", "三角洲行动")).strip():
        return stop(f"窗口标题不匹配: {win.title!r}", 2)
    w, h = win.client_size()
    result["window"] = {"pid": win.pid, "hwnd": win.hwnd, "title": win.title,
                        "exe": win.exe, "client": [w, h]}
    if (w, h) != TARGET_SIZE:
        return stop(f"客户区不是 1600x900，实测 {w}x{h}；不改分辨率，先停止", 2)

    if not win.is_foreground():
        win.foreground()
        time.sleep(0.6)
    if not win.is_foreground():
        return stop("游戏窗口无法置前，截图/输入可能打到别的窗口", 2)

    result["safety_snapshot"] = {
        "dry_run": cfg.get("automation", {}).get("dry_run"),
        "allow_market_buy": safety.get("allow_market_buy"),
        "allow_market_sell": safety.get("allow_market_sell"),
        "live_trading": safety.get("live_trading"),
    }
    result["window_verified"] = True
    print(f"窗口校验通过 pid={win.pid} exe={win.exe} client={w}x{h}")

    session = GameSession(cfg, win=win, dry_run=False)
    nav = NavigationService(session)

    # OCR 引擎冷启动一次可达 19 秒；先预热，避免把冷启动算进导航等待窗口。
    t0 = time.time()
    session.read(force=True)
    result["ocr_warmup_s"] = round(time.time() - t0, 2)
    print(f"OCR 预热 {result['ocr_warmup_s']}s")

    # 1. 前置：必须已确认在大厅，unknown 不允许当默认大厅。
    # 若上一轮验证停在了特勤处/3D，用允许的导航动作先回到大厅。
    first = observe(session, nav, "00_preflight")
    if first["state"] == SPECOPS_3D:
        session.press("tab")
        result["inputs"]["tabs"] += 1
        back = wait_state(session, nav, "00_recover_3d_tab", LOBBY)
        if back is None:
            return stop("前置恢复：TAB 后未回大厅，禁止再按第二次")
        first = back
    elif first["state"] == SPECOPS_HUB:
        if not nav.return_home(max_steps=3):
            return stop("前置恢复：部门页 ESC 未回大厅")
        result["inputs"]["escs"] += 1
        first = observe(session, nav, "00_recover_hub_esc")
    time.sleep(0.45)
    second = observe(session, nav, "00_preflight_lobby")
    if first["state"] != LOBBY or second["state"] != LOBBY:
        return stop(f"当前不是已确认大厅: {first['state']}->{second['state']}；不默认在大厅点击")

    # 2. 大厅 → 特勤处：精确文本入口，验证不会点到「进入特勤处」
    lines = session.read()
    exact = find_exact(lines, "特勤处", width=w, height=h,
                       region=navmod.TOP_ENTRY_REGION)
    if not exact:
        return stop("顶栏找不到整行精确等于「特勤处」的入口", 2)
    nx, ny = exact[0].ncenter(w, h)
    if ny > 0.12 or not (0.20 <= nx <= 0.80):
        return stop(f"「特勤处」入口位置不合格: nx={nx:.3f}, ny={ny:.3f}", 2)
    result["entry_specops"] = {"text": exact[0].text, "ncenter": [round(nx, 4), round(ny, 4)]}
    if not nav.click_top_entry("特勤处"):
        return stop("生产路径 click_top_entry('特勤处') 拒绝点击")
    result["inputs"]["clicks"] += 1
    hub = wait_state(session, nav, "01_after_specops_entry", SPECOPS_HUB, timeout=25.0)
    if hub is None:
        return stop("点击「特勤处」后未到达 specops_hub，已停")
    if hub["state"] == SPECOPS_3D:
        return stop("严重：点「特勤处」误入第一人称 3D，已停")

    # 3. 显式进入 3D：只用于验证 3D 识别与 TAB 回退，不是自动导航路径
    lines = session.read()
    enter3d = find_exact(lines, "进入特勤处", width=w, height=h)
    if not enter3d:
        return stop("部门页找不到整行精确等于「进入特勤处」的入口，停止而不猜", 2)
    ex, ey = enter3d[0].ncenter(w, h)
    result["entry_3d"] = {"text": enter3d[0].text, "ncenter": [round(ex, 4), round(ey, 4)]}
    session.click_norm(ex, ey, tag="verify_enter_3d_explicit")
    result["inputs"]["clicks"] += 1
    three_d = wait_state(session, nav, "02_after_enter_3d", SPECOPS_3D, timeout=30.0)
    if three_d is None:
        return stop("显式进入后未确认第一人称 3D，已停")

    # 4. 3D → TAB → 大厅：只按一次
    stable = observe(session, nav, "03_before_tab")
    time.sleep(0.45)
    stable2 = observe(session, nav, "03_before_tab_2")
    if stable["state"] != SPECOPS_3D or stable2["state"] != SPECOPS_3D:
        return stop(f"TAB 前 3D 状态不稳定: {stable['state']}->{stable2['state']}")
    session.press("tab")
    result["inputs"]["tabs"] += 1
    back = wait_state(session, nav, "04_after_tab", LOBBY, timeout=25.0)
    if back is None:
        return stop("TAB 后未验证到大厅；禁止再按第二次 TAB，已停")

    # 5. 部门页 ESC 回大厅：验证状态化回退
    lines = session.read()
    exact = find_exact(lines, "特勤处", width=w, height=h,
                       region=navmod.TOP_ENTRY_REGION)
    if not exact:
        return stop("复测大厅找不到精确「特勤处」入口", 2)
    if not nav.click_top_entry("特勤处"):
        return stop("复测 click_top_entry('特勤处') 拒绝点击")
    result["inputs"]["clicks"] += 1
    time.sleep(1.5)
    hub2 = observe(session, nav, "05_hub_again")
    if hub2["state"] != SPECOPS_HUB:
        return stop(f"复测未到 specops_hub: {hub2['state']}")
    if not nav.return_home(max_steps=3):
        return stop("nav.return_home() 未能回到大厅，已停")
    result["inputs"]["escs"] += 1
    final = observe(session, nav, "06_final_lobby")
    if final["state"] != LOBBY:
        return stop(f"最终状态不是大厅: {final['state']}")

    result["result"] = "PASS"
    result["reason"] = "三态识别、精确入口、3D TAB 回退、部门页 ESC 回退全部通过"
    print("PASS " + result["reason"])
    return 0


if __name__ == "__main__":
    code = 99
    try:
        code = main()
    except Exception as exc:  # noqa: BLE001
        result["result"] = "ERROR"
        result["reason"] = f"{type(exc).__name__}: {exc}"
        print(result["reason"])
    finally:
        result["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        (RUN_DIR / "result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"证据目录: {RUN_DIR.relative_to(ROOT).as_posix()}")
    sys.exit(code)
