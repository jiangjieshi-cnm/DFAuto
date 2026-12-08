# -*- coding: utf-8 -*-
"""无人值守「出售调度」运行器（复用生产 AutomationRunner 主循环）.

为什么不用 GUI F9：F9 现在走 SupervisorRuntime，只执行计划的 sell_list；
用户要的「每日窗口自动卖防弹背心/子弹」决策器 ``_maybe_sell`` 只在旧
``AutomationRunner._run()`` 主循环里。本脚本直接驱动该主循环，走与 GUI 完全
相同的 flows / 提交闸口 / authorized_action，无旁路。

只做出售：给一个空的 plan（无制造任务、无 buy_list），让主循环只跑
_maybe_sell（sell_plan 决策）+ 领取；到 --until 点自动 stop 并写汇总。

用法（管理员权限、游戏窗口已开）：
    python tools/nightly_sell_run.py --until 07:00

安全：真实提交仍由 config.live_enabled(cfg) 决定；本脚本不改任何开关。
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import config as config_mod  # noqa: E402
from dfauto.automation import AutomationRunner  # noqa: E402
from dfauto import sellplan  # noqa: E402

LOG_DIR = ROOT / "logs"
SUMMARY_DIR = ROOT / "docs" / "audit" / "nightly_auto_runs"


# 说明：早期版本尝试用 AutomationRunner.start() + 空 plan 跑主循环，但
# _task_queue() 在 slots 为空时会用配置优先级兜底塞入制造任务，且 stop() 后
# 主线程可能卡在上游 wait 十多秒。现改为直接驱动 runner._maybe_sell(flows)：
# 复用它的节流/逐小时缓存/授权/日志，但不启动制造主循环，可控启停、只做出售。


def parse_until(s: str) -> datetime:
    now = datetime.now()
    hh, mm = (int(x) for x in s.split(":"))
    t = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if t <= now:
        t += timedelta(days=1)
    return t


def main() -> int:
    global _LOG_LINES
    ap = argparse.ArgumentParser(description="无人值守出售调度运行器")
    ap.add_argument("--until", default="07:00", help="自动停止的本地时间 HH:MM（默认 07:00）")
    ap.add_argument("--seconds", type=int, default=0,
                    help="仅调试用：运行多少秒后停止（覆盖 --until）；生产留 0")
    ap.add_argument("--dry-run", action="store_true",
                    help="仅调试用：强制干跑（覆盖 live_enabled），不真实提交；生产留空")
    args = ap.parse_args()

    LOG_DIR.mkdir(exist_ok=True)
    SUMMARY_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_log = LOG_DIR / f"nightly_sell_{stamp}.log"

    cfg = config_mod.load()
    live = config_mod.live_enabled(cfg)
    if args.dry_run:
        live = False   # 仅调试：禁止真实提交；不改配置文件
    lines: list[str] = []

    def log_cb(msg: str, level: str = "info") -> None:
        line = f"{datetime.now():%Y-%m-%d %H:%M:%S} [{level}] {msg}"
        lines.append(line)
        try:
            with run_log.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except Exception:  # noqa: BLE001
            pass
        print(line, flush=True)

    log_cb(f"夜间出售调度启动：live={live} dry_run={not live} "
           f"auto_stop={args.until} 游戏窗口需已开", "info")
    if not live:
        log_cb("当前为干跑（live_enabled=false），不会真实提交；"
               "如需实战请确认 safety.live_trading=true 且 automation.dry_run=false", "warning")

    # 直接构造会话 + flows，复用 AutomationRunner 的出售决策方法（不启动其制造主循环）
    from dfauto.session import GameSession
    from dfauto.flows import GameFlows

    session = GameSession(cfg, dry_run=not live, log_cb=log_cb)
    if not session.ensure_window():
        log_cb("未找到游戏窗口《三角洲行动》，退出", "error")
        return 1
    flows = GameFlows(session)
    runner = AutomationRunner(cfg, plan=None, log_cb=log_cb)

    state_before = sellplan.load_state()
    until = parse_until(args.until)
    deadline = time.time() + args.seconds if args.seconds > 0 else None
    log_cb(f"计划于 {until:%Y-%m-%d %H:%M} 自动停止"
           + (f"（调试：{args.seconds} 秒后停）" if deadline else "")
           + f"；每 {int((cfg.get('sell_plan') or {}).get('refresh_seconds') or 600)} 秒检查一次出售", "info")
    loop_sec = 15
    # 单次出售检查的整体超时：zxfps 逐小时价补拉(72 样本)可能在缓存过期时重新触网，
    # 若网络挂起，_maybe_sell 会卡住，导致 deadline 判断与收尾永远执行不到（08:24 实测卡死）。
    # 把检查放进 daemon 线程 + join 超时，保证主循环始终能推进到停止/汇总。
    check_timeout = float((cfg.get("sell_plan") or {}).get("check_timeout_seconds") or 120)
    active: dict = {"t": None}

    def _do_check() -> None:
        try:
            scr = flows.screen(force=True)
            if scr == "unknown":
                log_cb("当前界面 unknown，跳过本轮出售检查", "warning")
            else:
                runner._maybe_sell(flows)   # 内部有 refresh_seconds 节流
        except Exception as exc:  # noqa: BLE001
            log_cb(f"出售检查异常：{type(exc).__name__}: {exc}", "error")

    try:
        while (time.time() < deadline if deadline else datetime.now() < until) \
                and not session.stopped.is_set():
            t = active.get("t")
            if t is not None and t.is_alive():
                # 上一轮检查仍在跑（可能卡在网络）——不叠加新线程，等它结束或超时
                log_cb(f"上一轮出售检查仍在运行（可能触网较慢），本轮跳过叠加", "warning")
            else:
                t = threading.Thread(target=_do_check, name="sell-check", daemon=True)
                active["t"] = t
                t.start()
                t.join(timeout=check_timeout)
                if t.is_alive():
                    # 超时：本轮放弃，重置节流时间戳让下一轮能重试；不杀 daemon 线程，
                    # 它若最终返回也只是写状态，不影响进程退出。
                    log_cb(f"出售检查超过 {int(check_timeout)} 秒未完成（疑似触网卡住），"
                           f"跳过本轮；下一轮重试", "error")
                    runner._last_sell_check = 0.0
            # 分段睡眠，响应停止
            end = min(time.time() + loop_sec, deadline) if deadline else time.time() + loop_sec
            while time.time() < end and (time.time() < deadline if deadline else datetime.now() < until):
                if session.stopped.is_set():
                    break
                time.sleep(1)
    except KeyboardInterrupt:
        log_cb("收到中断", "warning")
    finally:
        session.stopped.set()
        log_cb("夜间出售调度已停止", "info")

    state_after = sellplan.load_state()
    summary = _build_summary(state_before, state_after, lines, live, run_log.name)
    summary_path = SUMMARY_DIR / f"summary_{stamp}.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path = SUMMARY_DIR / f"summary_{stamp}.md"
    md_path.write_text(_to_markdown(summary), encoding="utf-8")
    log_cb(f"已停止并生成汇总：{md_path}", "info")
    return 0


def _build_summary(before: dict, after: dict, lines: list[str], live: bool,
                   log_name: str = "") -> dict:
    bi = (before or {}).get("items", {})
    ai = (after or {}).get("items", {})
    per_item: dict[str, dict] = {}
    for name in sorted(set(bi) | set(ai)):
        b, a = bi.get(name, {}), ai.get(name, {})
        per_item[name] = {
            "sold_delta": int(a.get("sold_total") or 0) - int(b.get("sold_total") or 0),
            "sold_total": int(a.get("sold_total") or 0),
            "last_sold_date": a.get("last_sold_date"),
            "last_qty": a.get("last_qty"),
            "last_price": a.get("last_price"),
            "last_note": a.get("last_note"),
        }
    checks = [ln for ln in lines if any(
        k in ln for k in ("出售检查", "出售执行", "上架完成", "上架跳过",
                          "上架失败", "挂单卡片", "出售记录核验", "出售核验"))]
    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "live": live,
        "interval": "02:30 → 07:00（由 WorkBuddy 定时任务拉起/停止）",
        "targets": [t.name for t in sellplan.load_targets(config_mod.load())],
        "per_item": per_item,
        "key_log_lines": checks,
        "log_file": log_name,
    }


def _to_markdown(s: dict) -> str:
    out = [f"# 夜间出售调度汇总（{s['generated_at']}）", "",
           f"- 实战模式：{'LIVE' if s['live'] else 'DRY-RUN'}",
           f"- 运行区间：{s['interval']}",
           f"- 监控标的：{', '.join(s['targets'])}", ""]
    out += ["## 各标的出售情况", "", "| 标的 | 本轮卖出增量 | 累计卖出 | 最近售出日期 | 最近数量@单价 | 结果 |",
            "|---|---|---|---|---|---|"]
    for name, d in s["per_item"].items():
        out.append(f"| {name} | {d['sold_delta']} | {d['sold_total']} | "
                   f"{d['last_sold_date'] or '-'} | {d['last_qty'] or '-'}@{d['last_price'] or '-'} "
                   f"| {d['last_note'] or '-'} |")
    out += ["", "## 关键日志（出售检查/执行/核验）", "", "```"]
    out += s["key_log_lines"]
    out += ["```", ""]
    out += ["> 说明：挂单未立即成交属正常，出售记录可能暂未见；"
            "本轮卖出增量以状态文件 sold_total 为准。"]
    return "\n".join(out)


if __name__ == "__main__":
    raise SystemExit(main())
