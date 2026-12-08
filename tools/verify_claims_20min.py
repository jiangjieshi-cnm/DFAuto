# -*- coding: utf-8 -*-
"""实机实验：跑约 20 分钟，验证两个「领取」钩子能否被真实触发并执行。

验证对象（对应 AutomationRunner._run 主循环里的两个路过型钩子）：
  ① 特勤处制造领取：flows.claim_all()            —— 主循环 scr=='specops_home' 时触发
  ② 交易行收益领取：runner._daily_income_claim()  —— 主循环 scr=='market' 时触发

做法：直接构造生产的 GameSession/GameFlows/AutomationRunner（live 由 config 决定），
每轮顺序走到两个界面、执行领取，全程走生产原语，不做买卖/制造提交。
领取原语不触网（纯 OCR+点击），故不套线程超时；改用外部监控看日志时间戳判断卡死。

用法（管理员、游戏窗口已开）：
    python tools/verify_claims_20min.py --seconds 1200
    python tools/verify_claims_20min.py --seconds 1200 --dry-run
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import config as config_mod  # noqa: E402
from dfauto.session import GameSession  # noqa: E402
from dfauto.flows import GameFlows  # noqa: E402
from dfauto.automation import AutomationRunner  # noqa: E402

LOG_DIR = ROOT / "logs"
LOG_DIR.mkdir(exist_ok=True)
stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
logfile = LOG_DIR / f"verify_claims_{stamp}.log"


def main() -> int:
    ap = argparse.ArgumentParser(description="实机验证两个领取钩子（20分钟）")
    ap.add_argument("--seconds", type=int, default=1200, help="总运行时长（默认1200秒=20分钟）")
    ap.add_argument("--dry-run", action="store_true", help="只识别不点击")
    ap.add_argument("--round-gap", type=int, default=20, help="每轮间隔秒（默认20）")
    args = ap.parse_args()

    def log(msg: str, level: str = "info") -> None:
        line = f"{datetime.now():%Y-%m-%d %H:%M:%S} [{level}] {msg}"
        try:
            with logfile.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except Exception:  # noqa: BLE001
            pass
        print(line, flush=True)

    cfg = config_mod.load()
    live = config_mod.live_enabled(cfg) and not args.dry_run
    log(f"领取钩子实机验证启动：live={live} dry_run={not live} "
        f"时长={args.seconds}s 每轮间隔={args.round_gap}s")

    session = GameSession(cfg, dry_run=not live, log_cb=log)
    if not session.ensure_window():
        log("未找到游戏窗口，退出", "error")
        return 1
    flows = GameFlows(session)
    runner = AutomationRunner(cfg, plan=None, log_cb=log)

    stats = {
        "rounds": 0,
        "facility_home_ok": 0,       # 成功到达特勤处总览的轮数
        "facility_claim_runs": 0,    # claim_all 被真实调用的轮数
        "facility_claimed_units": 0,
        "market_nav_ok": 0,          # 成功到达交易行出售页的轮数
        "market_claim_ok": 0,        # 收益领取实际发生（含今日已领）
        "market_none": 0,
        "errors": 0,
    }
    deadline = time.time() + args.seconds
    round_no = 0
    state_path = config_mod.DATA / "market_income_claim.json"

    try:
        while time.time() < deadline and not session.stopped.is_set():
            round_no += 1
            stats["rounds"] = round_no
            log(f"===== 第 {round_no} 轮开始（剩余 {int(deadline - time.time())}s）=====")

            # --- ① 特勤处制造领取（对应主循环 scr=='specops_home' 的 claim_all）---
            try:
                home = flows.ensure_specops_home()
                if home:
                    stats["facility_home_ok"] += 1
                    scr = flows.screen()
                    n = flows.claim_all()          # 真实调用生产钩子
                    stats["facility_claim_runs"] += 1
                    stats["facility_claimed_units"] += int(n or 0)
                    log(f"[特勤处领取] 触发✓ 界面={scr}，claim_all 返回={n} 件", "info")
                else:
                    log("[特勤处领取] 未能到达特勤处总览（ensure_specops_home=False）", "warning")
            except Exception as exc:  # noqa: BLE001
                stats["errors"] += 1
                log(f"[特勤处领取] 异常：{exc!r}", "warning")

            # --- ② 交易行收益领取（对应主循环 scr=='market' 的 _daily_income_claim）---
            try:
                ok = flows._market_ensure("sell")
                if ok:
                    stats["market_nav_ok"] += 1
                    lines = session.texts()
                    banner = [t for t in lines if ("交易" in t and "领取" in t) or "可领取" in t]
                    runner._last_income_claim = None
                    runner._daily_income_claim(flows)   # 生产钩子：内部唯一一次点击
                    res = runner._last_income_claim
                    log(f"[交易行领取] 横幅={banner} 本次结果={res}")
                    if res == "claimed":
                        stats["market_claim_ok"] += 1
                        log("[交易行领取] 触发✓ 实际点击领取", "info")
                    elif res == "none":
                        stats["market_none"] += 1
                        log("[交易行领取] 检查执行✓，当前无可领收益（none）", "info")
                    else:
                        today = time.strftime("%Y-%m-%d")
                        already = False
                        try:
                            already = (state_path.exists()
                                       and json.loads(state_path.read_text(encoding="utf-8") or "{}")
                                       .get("last_claim_date") == today)
                        except Exception:  # noqa: BLE001
                            pass
                        if already:
                            stats["market_claim_ok"] += 1
                            log("[交易行领取] 今日已领取过（每日一次防重复生效），本轮跳过", "info")
                        else:
                            log("[交易行领取] 本轮未执行（开关/状态未知）", "warning")
                else:
                    log("[交易行领取] 未能进入交易行出售页", "warning")
            except Exception as exc:  # noqa: BLE001
                stats["errors"] += 1
                log(f"[交易行领取] 异常：{exc!r}", "warning")

            # 每轮落盘现场截图（覆盖同一张，便于随时看最新）
            if round_no == 1:
                flows.dump("verify_claims_latest")

            # 睡眠到下一轮，同时响应 deadline
            end = min(time.time() + args.round_gap, deadline)
            while time.time() < end and not session.stopped.is_set():
                time.sleep(0.5)
    except KeyboardInterrupt:
        log("收到中断", "warning")
    finally:
        session.stopped.set()

    dur = args.seconds - max(0, int(deadline - time.time()))
    log(f"实验结束：实际运行约 {dur}s，统计={stats}", "info")

    summary = LOG_DIR / f"verify_claims_{stamp}.md"
    body = f"""# 领取钩子实机验证（约 20 分钟）

- 启动：{datetime.now():%Y-%m-%d %H:%M}（运行约 {dur}s）
- live={live}
- 轮数：**{stats['rounds']}**
- ① 特勤处制造领取：到达特勤处 {stats['facility_home_ok']} 轮，claim_all 真实执行 **{stats['facility_claim_runs']}** 轮，累计领取 **{stats['facility_claimed_units']}** 件
- ② 交易行收益领取：到达交易行 {stats['market_nav_ok']} 轮，实际领取/今日已领 **{stats['market_claim_ok']}** 轮，无可领收益 {stats['market_none']} 轮
- 异常：{stats['errors']}
- 日志：`{logfile.name}`

判读：claim_all=0 表示钩子执行了但当前无已完成产物；收益 none 表示检查执行了但无成交收益可领。两者都算钩子被真实触发并运行。
"""
    try:
        summary.write_text(body, encoding="utf-8")
        log(f"汇总已写入 {summary.name}", "info")
    except Exception as exc:  # noqa: BLE001
        log(f"写汇总失败：{exc!r}", "error")
    return 0


if __name__ == "__main__":
    sys.exit(main())
