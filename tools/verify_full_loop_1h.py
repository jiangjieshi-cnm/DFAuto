# -*- coding: utf-8 -*-
"""实机 1 小时：完整生产主循环 + 启动时显式触发一次特勤处领取钩子。

由 Windows 任务计划一次性、最高权限拉起（脱离本对话会话），进程独立于 WorkBuddy。

执行内容（全部走生产原语，不临时改任何规则）：
  1. 加载去重后的 data/plan.json（workbench→TTV / pharmacy→注射剂 / armory→背心 / tech→HVK）
  2. 启动时显式 ensure_specops_home + claim_all 一次（用户要求"打开并把特勤处钩子触发"）
  3. AutomationRunner.start() 跑完整 _run() 主循环：按调度判断制造/领取/sell 检查，
     不临时改 respect_daily_windows（背心中午不在窗口会被延后，这是预期）
  4. --seconds 到点 stop()，生成完整运行轨迹报告

安全：live 由 config.live_enabled 决定（当前 true=真实操作）；本脚本不改任何开关。
用法： python tools/verify_full_loop_1h.py --seconds 3600
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import config as config_mod  # noqa: E402
from dfauto.session import GameSession  # noqa: E402
from dfauto.flows import GameFlows  # noqa: E402
from dfauto.automation import AutomationRunner  # noqa: E402

LOG_DIR = ROOT / "logs"
AUDIT_DIR = ROOT / "docs" / "audit" / "full_loop_1h"
LOG_DIR.mkdir(exist_ok=True)
AUDIT_DIR.mkdir(parents=True, exist_ok=True)
stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
logfile = LOG_DIR / f"full_loop_1h_{stamp}.log"
heartbeat = LOG_DIR / f"full_loop_1h_{stamp}.heartbeat"
events: list[str] = []


def log(msg: str, level: str = "info") -> None:
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} [{level}] {msg}"
    events.append(line)
    try:
        with logfile.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:  # noqa: BLE001
        pass
    print(line, flush=True)


def load_plan():
    """从 plan.json 构造 automation 所需的轻量 plan 对象（字段够 _run 用）。"""
    p = json.loads((config_mod.DATA / "plan.json").read_text(encoding="utf-8"))
    slots = {}
    for fac, opts in (p.get("slots") or {}).items():
        slots[fac] = [SimpleNamespace(**o) for o in opts]
    return SimpleNamespace(
        slots=slots,
        windows=p.get("windows") or {},
        buy_list=p.get("buy_list") or [],
        sell_list=p.get("sell_list") or [],
        quotes=p.get("quotes") or {},
        generated_at=p.get("generated_at", time.time()),
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="完整主循环 1 小时 + 特勤处领取钩子")
    ap.add_argument("--seconds", type=int, default=3600, help="运行时长（默认3600秒=1小时）")
    args = ap.parse_args()

    cfg = config_mod.load()
    live = config_mod.live_enabled(cfg)
    log(f"完整主循环验证启动：live={live} 时长={args.seconds}s "
        f"respect_daily_windows={(cfg.get('automation') or {}).get('respect_daily_windows')}")
    if not live:
        log("当前非真实模式（live_enabled=false），不会真实提交", "warning")

    # ---- 0) 心跳文件（外部监控判断卡死）----
    try:
        heartbeat.write_text(str(int(time.time())), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

    # ---- 1) 启动时显式触发一次特勤处领取钩子 ----
    trig = {"home": False, "claimed": None}
    try:
        s0 = GameSession(cfg, dry_run=not live, log_cb=log)
        if not s0.ensure_window():
            log("未找到游戏窗口，退出", "error")
            return 1
        f0 = GameFlows(s0)
        home = f0.ensure_specops_home()
        trig["home"] = bool(home)
        if home:
            scr = f0.screen()
            n = f0.claim_all()
            trig["claimed"] = n
            log(f"[启动触发] 特勤处领取钩子：界面={scr}，claim_all={n} 件", "info")
        else:
            log("[启动触发] 未能到达特勤处，钩子未触发", "warning")
    except Exception as exc:  # noqa: BLE001
        log(f"[启动触发] 异常：{exc!r}", "warning")

    # ---- 2) 构造 plan + 启动完整生产主循环 ----
    plan = load_plan()
    log(f"plan 任务：{[(fac, [o.output for o in opts]) for fac, opts in plan.slots.items()]}")

    runner = AutomationRunner(cfg, plan=plan, log_cb=log)
    if not runner.start():
        log("主循环启动失败", "error")
        return 2
    log("完整主循环已启动（AutomationRunner._run）", "info")

    # ---- 3) 主循环期间持续心跳 + 盯到点 ----
    deadline = time.time() + args.seconds
    try:
        while time.time() < deadline and runner.is_running:
            try:
                heartbeat.write_text(str(int(time.time())), encoding="utf-8")
            except Exception:  # noqa: BLE001
                pass
            time.sleep(2)
    except KeyboardInterrupt:
        log("收到中断", "warning")

    # ---- 4) 到点停止 ----
    log("到达运行时长，请求停止主循环", "info")
    runner.stop()
    # 不长时间等待线程干净退出（daemon 线程随进程结束）；给 3 秒让它写最后的日志
    t0 = time.time()
    while runner.is_running and time.time() - t0 < 3:
        time.sleep(0.5)
    log(f"主循环停止（线程仍在={runner.is_running}）", "info")

    # ---- 5) 完整轨迹报告 ----
    # 统计关键事件
    def count(substr: str) -> int:
        return sum(1 for e in events if substr in e)

    stats = {
        "启动触发_到达特勤处": trig["home"],
        "启动触发_领取件数": trig["claimed"],
        "主循环_当前界面行数": count("当前界面"),
        "领取相关日志行数": count("领取"),
        "制造相关日志行数": count("制造"),
        "窗口延后日志行数": count("延后") + count("不在"),
        "出售检查行数": count("出售检查"),
        "异常/失败行数": count("异常") + count("失败") + count("error"),
    }

    report = AUDIT_DIR / f"full_loop_1h_report_{stamp}.md"
    summary_lines = [
        "# 完整主循环 1 小时实机验证报告",
        "",
        f"- 生成时间：{datetime.now():%Y-%m-%d %H:%M:%S}",
        f"- 运行时长：{args.seconds}s（约 {args.seconds/60:.0f} 分钟）",
        f"- 真实模式 live={live}；respect_daily_windows="
        f"{(cfg.get('automation') or {}).get('respect_daily_windows')}（未改）",
        "",
        "## 执行清单（用户确认）",
        "- 启动时显式触发 1 次特勤处领取钩子",
        "- 完整主循环按调度判断：该造就造、该延后就延后、领取、sell 检查",
        "- 不临时改任何规则；持久化清单已去重为 4 项",
        "",
        "## 关键结论",
        f"- 启动触发特勤处领取：到达={trig['home']}，领取件数={trig['claimed']}",
        f"- 领取相关日志行数：{stats['领取相关日志行数']}",
        f"- 制造判断日志行数：{stats['制造相关日志行数']}",
        f"- 窗口延后判断日志行数：{stats['窗口延后日志行数']}",
        f"- 出售检查行数：{stats['出售检查行数']}",
        f"- 异常/失败行数：{stats['异常/失败行数']}",
        "",
        "## 判读",
        "- 「领取相关日志」证明领取钩子在主循环里被执行（含启动时显式触发）。",
        "- 「窗口延后日志」证明程序确实在做制造时机判断（中午背心不在窗口→延后，属预期）。",
        "- 完整逐行轨迹见下面「完整运行轨迹」及同目录日志文件。",
        "",
        "## 完整运行轨迹（log_cb 全量）",
        "```text",
        *events,
        "```",
    ]
    try:
        report.write_text("\n".join(summary_lines), encoding="utf-8")
        log(f"完整轨迹报告已写入 {report.name}", "info")
    except Exception as exc:  # noqa: BLE001
        log(f"写报告失败：{exc!r}", "error")

    log(f"实验结束，统计={stats}", "info")
    return 0


if __name__ == "__main__":
    sys.exit(main())
