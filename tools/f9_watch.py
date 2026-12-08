# -*- coding: utf-8 -*-
"""F9 实跑看护：读最新 f9_live 日志 + 心跳，追加写入看护日志；严重异常可发 F12 急停。

由 Windows 任务计划每 6 分钟拉起（脱离 WorkBuddy 会话）。只读日志，不碰游戏，
除非 --emit-f12 且判定为严重异常（此时写急停标记 + 发一次全局 F12）。
"""
from __future__ import annotations

import argparse
import ctypes
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

LOG_DIR = ROOT / "logs"
FLAG_PATH = ROOT / "data" / "supervisor" / "f9_emergency_stop.flag"
WATCH_LOG = LOG_DIR / f"f9_watch_{datetime.now():%Y%m%d}.log"

# 严重异常特征：出现这些说明领取/执行被安全闸门拒绝或进程崩溃，需要急停
SEVERE_PAT = re.compile(
    r"SubmitAuthority|未配置|拒绝启动|拒绝提交|Traceback|SUPERVISOR_ERROR|"
    r"watchdog_error|UNKNOWN_HOLD|RuntimeError|AssertionError"
)


def _latest_live() -> Path | None:
    files = [p for pat in ("f9_live_*.log", "full_econ_*.log")
             for p in LOG_DIR.glob(pat)]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return files[0] if files else None


def _f12_tap() -> None:
    u32 = ctypes.windll.user32
    u32.keybd_event(0x7B, 0, 0, 0)   # F12 down
    time.sleep(0.05)
    u32.keybd_event(0x7B, 0, 2, 0)   # F12 up


def watch_once(emit_f12: bool = False) -> dict:
    live = _latest_live()
    stat = {
        "run": live.stem if live else "none",
        "claim_ok": 0, "claim_fail": 0, "craft": 0, "sell": 0,
        "error": 0, "heartbeat_age": None, "severe": False, "severe_lines": [],
    }
    text = ""
    if live is not None:
        try:
            text = live.read_text(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    for ln in text.splitlines():
        if "领取" in ln:
            if any(k in ln for k in ("成功", "件", "claim_all=", "claim=")):
                stat["claim_ok"] += 1
            elif any(k in ln for k in ("失败", "异常", "拒绝")):
                stat["claim_fail"] += 1
        if "制造" in ln:
            stat["craft"] += 1
        if "上架" in ln or "出售" in ln or "sell" in ln.lower():
            stat["sell"] += 1
        if "[error]" in ln.lower() or "异常" in ln:
            stat["error"] += 1
        if SEVERE_PAT.search(ln):
            stat["severe"] = True
            if len(stat["severe_lines"]) < 6:
                stat["severe_lines"].append(ln.strip())

    if live is not None:
        hb = LOG_DIR / (live.stem + ".heartbeat")
        st_path = LOG_DIR / (live.stem + ".state.json")
        state_status = ""
        if st_path.exists():
            try:
                state_status = str(json.loads(st_path.read_text(encoding="utf-8"))
                                   .get("status") or "")
            except Exception:  # noqa: BLE001
                state_status = ""
        if hb.exists():
            try:
                stat["heartbeat_age"] = int(time.time()) - int(hb.read_text().strip())
            except Exception:  # noqa: BLE001
                pass
        # 心跳停滞才算卡死；阈值 600s（执行任务/点击时心跳由独立线程维持，
        # 若主线程被单次操作长时间占用，600s 才视为异常）。
        # 已结束（status=done）的 run 不再按心跳判卡死。
        if (stat["heartbeat_age"] is not None and stat["heartbeat_age"] > 600
                and state_status not in ("done", "failed")):
            stat["severe"] = True
            stat["severe_lines"].append(
                f"心跳停滞 {stat['heartbeat_age']}s（状态={state_status or '?'}，疑似卡死）")

    flag = "SEVERE" if stat["severe"] else "OK"
    line = (f"{datetime.now():%Y-%m-%d %H:%M:%S} | {flag} | run={stat['run']} | "
            f"领取成功={stat['claim_ok']} 领取失败={stat['claim_fail']} "
            f"制造={stat['craft']} 上架/出售={stat['sell']} 报错={stat['error']} "
            f"心跳age={stat['heartbeat_age']}s")
    try:
        with WATCH_LOG.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
            for sl in stat["severe_lines"]:
                fh.write(f"    ! {sl}\n")
    except Exception:  # noqa: BLE001
        pass

    if stat["severe"] and emit_f12:
        try:
            FLAG_PATH.parent.mkdir(parents=True, exist_ok=True)
            FLAG_PATH.write_text(str(time.time()), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
        _f12_tap()
        stat["f12_emitted"] = True
    return stat


def main() -> int:
    ap = argparse.ArgumentParser(description="F9 实跑每6分钟看护")
    ap.add_argument("--emit-f12", action="store_true",
                    help="严重异常时写急停标记并发一次全局 F12")
    args = ap.parse_args()
    stat = watch_once(emit_f12=args.emit_f12)
    print(json.dumps(stat, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
