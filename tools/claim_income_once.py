# -*- coding: utf-8 -*-
"""一次性实验：真实进游戏执行「交易收益领取」收取功能。

只做一件事：导航到交易行出售页 → 读「可领取」横幅 → 点领取图标 → 复查结果。
不改任何配置、不动买卖提交、不启动调度循环。全程落盘日志 + 调试截图。

用法（管理员权限、游戏窗口已开）：
    python tools/claim_income_once.py
    python tools/claim_income_once.py --dry-run    # 只识别不点击（安全演练）
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import config as config_mod  # noqa: E402
from dfauto.session import GameSession  # noqa: E402
from dfauto.flows import GameFlows  # noqa: E402

LOG_DIR = ROOT / "logs"
LOG_DIR.mkdir(exist_ok=True)
stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
logfile = LOG_DIR / f"claim_income_once_{stamp}.log"


def main() -> int:
    ap = argparse.ArgumentParser(description="一次性实验：交易收益领取")
    ap.add_argument("--dry-run", action="store_true", help="只识别不点击（安全演练）")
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
    auto = cfg.get("automation", {}) or {}
    claim_on = bool(auto.get("claim_income_daily", True))
    log(f"收取功能实验启动：live={live} dry_run={not live} "
        f"claim_income_daily(开关)={claim_on}")

    session = GameSession(cfg, dry_run=not live, log_cb=log)
    if not session.ensure_window():
        log("未找到游戏窗口《三角洲行动》，退出", "error")
        return 1
    log("游戏窗口已就绪")
    flows = GameFlows(session)

    scr0 = flows.screen()
    log(f"当前界面：{scr0}")

    # 导航到交易行出售页（领取图标在出售页顶部横幅）
    ok = flows._market_ensure("sell")
    log(f"导航到交易行出售页：{'成功' if ok else '失败'}")
    if not ok:
        flows.dump("claim_income_nav_fail")
        return 2
    log(f"导航后界面：{flows.screen()}")

    # 领取前：读横幅 + 截图
    lines_before = session.texts()
    banner_before = [t for t in lines_before
                     if ("交易" in t and "领取" in t) or "可领取" in t]
    log(f"领取前：文本行数={len(lines_before)}；可领取横幅命中={banner_before}")
    flows.dump("claim_income_before")

    # 核心：执行领取（真实点击 / 演练只识别）
    res = flows.claim_market_income()
    log(f"claim_market_income 返回：{res}")

    # 领取后：复查横幅是否消失 + 截图
    time.sleep(1.2)
    lines_after = session.texts()
    banner_after = [t for t in lines_after
                    if ("交易" in t and "领取" in t) or "可领取" in t]
    log(f"领取后：可领取横幅命中={banner_after}"
        f"（{res == 'claimed' and not banner_after and '已消失✓' or '未消失/本就无可领'}）")
    flows.dump("claim_income_after")

    # 佐证：读游戏币余额（放最后，避免货币浮层干扰领取点击）
    if res == "claimed":
        try:
            bal = flows.market_read_balance(click=live)
            log(f"领取后余额：{bal}")
        except Exception as exc:  # noqa: BLE001
            log(f"读取余额异常：{exc!r}", "warning")

    log("实验结束")
    return 0


if __name__ == "__main__":
    sys.exit(main())
