# -*- coding: utf-8 -*-
"""陪伴式（日志观测）自动买「航天冷却剂」——价格阈值审核 + 逐笔日志.

流程：回大厅 → 交易行-购买 → 找「航天冷却剂」→ 读在售最低价 → 阈值审核
      → 通过则买入 3 个（每次买前重读价格，超阈值即停）→ 交易记录核对 → 回大厅。
所有动作写双份日志：控制台 + _shots/companion/buy_coolant_<时间>.log
点击经提权代理执行（普通进程点不动游戏）。
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from dfauto.uinav import Navigator  # noqa: E402
from dfauto.submit_guard import BypassBlocked, guard_legacy_submit  # noqa: E402

LOG_DIR = ROOT / "_shots" / "companion"
SESSION: dict = {}


def log(msg: str, level: str = "INFO") -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[{ts}] [{level}] {msg}"
    print(line, flush=True)
    p = SESSION.get("log")
    if p:
        with p.open("a", encoding="utf-8") as f:
            f.write(line + "\n")


def parse_price(lines: list[dict]) -> int | None:
    """解析详情页「在售最低价」——优先进同一条 OCR 文本里解析，避免把挂单数当价格."""
    pat = re.compile(r"\d{1,3}(?:[,.\s]\d{3})+|\d{4,}")

    def _nums(t: str) -> list[int]:
        out = []
        for n in pat.findall(t):
            try:
                out.append(int(re.sub(r"[,.\s]", "", n)))
            except ValueError:
                continue
        return out

    for z in lines:
        if "最低价" in z["text"] or "在售" in z["text"]:
            vals = _nums(z["text"])
            if vals:
                return max(vals)
    # 兜底：左上半区（在售最低价所在位置）取最大
    vals = []
    for z in lines:
        if z["x"] < 0.5 and z["y"] < 0.25:
            vals.extend(_nums(z["text"]))
    return max(vals) if vals else None


def find_text(lines: list[dict], needle: str, region=(0.18, 0.12, 1.0, 0.95)) -> dict | None:
    for z in lines:
        if region[0] <= z["x"] <= region[2] and region[1] <= z["y"] <= region[3]:
            if needle in z["text"]:
                return z
    return None


def game_running() -> bool:
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq DeltaForceClient-Win64-Shipping.exe"],
                             capture_output=True, text=True, encoding="gbk",
                             errors="ignore", timeout=20).stdout
        return "DeltaForceClient" in out
    except Exception:  # noqa: BLE001
        return False


def wegame_running() -> bool:
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq wegame.exe"],
                             capture_output=True, text=True, encoding="gbk",
                             errors="ignore", timeout=20).stdout
        return "wegame.exe" in out.lower()
    except Exception:  # noqa: BLE001
        return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-price", type=int, default=358000, help="单价阈值（哈夫币）")
    ap.add_argument("--qty", type=int, default=3)
    args = ap.parse_args()

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    logp = LOG_DIR / f"buy_coolant_{stamp}.log"
    SESSION["log"] = logp
    log(f"会话开始 | 目标=航天冷却剂 x{args.qty} | 单价阈值={args.max_price:,} | 日志={logp.name}")

    # 预检：WeGame / 游戏 运行状态；游戏没开则调 P0 启动模块
    log(f"预检: wegame={'运行中' if wegame_running() else '未运行'} | "
        f"game={'运行中' if game_running() else '未运行'}")
    if not game_running():
        log("游戏未运行 → 调用 P0 启动模块（自动开 WeGame/点启动/到特勤处）")
        r = subprocess.run([sys.executable, str(ROOT / "tools" / "game_boot.py"),
                            "--until", "specops"], cwd=str(ROOT), timeout=1200)
        log(f"P0 返回码 {r.returncode} | game={'运行中' if game_running() else '仍无'}")
        if not game_running():
            log("P0 启动失败，终止", "ERR")
            return 2

    nav = Navigator(verbose=False)
    log(f"当前界面: {nav.where()}")
    if not nav.home():
        log("回大厅失败，终止", "ERR")
        return 2
    log("已回到大厅 ✓")

    if not nav.goto("tradehall_buy"):
        log("进入交易行失败，终止", "ERR")
        return 2
    log("已进入 交易行-购买 ✓")

    # 在 收藏/最近购买 网格里找 航天冷却剂
    lines, _ = nav.io.cap("buy_scan_collect")
    hit = find_text(lines, "航天冷却剂")
    if hit is None:
        log("当前网格无「航天冷却剂」，切到 收集品 分类搜索")
        nav.io.click(0.069, 0.512, 2.0)
        for i in range(10):
            lines, _ = nav.io.cap(f"buy_scan_collect_{i}")
            hit = find_text(lines, "航天冷却剂")
            if hit:
                break
            nav.io.wheel(-3, [0.78, 0.45], 1.0)
    if hit is None:
        log("未找到「航天冷却剂」，终止", "ERR")
        return 3
    log(f"定位到 航天冷却剂 格子 @({hit['x']:.3f},{hit['y']:.3f})，点击打开详情")
    nav.io.click(hit["x"], hit["y"], 2.4)

    # 详情页：价格阈值审核
    lines, _ = nav.io.cap("buy_detail")
    price = parse_price(lines)
    if price is None:
        log("详情页未解析到在售最低价，终止", "ERR")
        return 4
    log(f"在售最低价 = {price:,} | 阈值 {args.max_price:,} → {'通过' if price <= args.max_price else '不通过'}")
    if price > args.max_price:
        log(f"价格 {price:,} 高于阈值，放弃购买（审核拦截）", "WARN")
        nav.home()
        return 0

    # 逐笔买入
    bought = 0
    spent = 0
    for i in range(1, args.qty + 1):
        lines, _ = nav.io.cap(f"buy_recheck_{i}")
        cur = parse_price(lines) or price
        if cur > args.max_price:
            log(f"第{i}笔前价格 {cur:,} 超阈值，停止", "WARN")
            break
        log(f"第{i}笔：点击购买条（单价 {cur:,}）")
        try:
            guard_legacy_submit("T01", "buy", "market_buy", dry_run=False)
        except BypassBlocked as exc:
            log(f"提交被安全守卫阻断（未点击购买）：{exc}", "ERR")
            nav.home()
            return 5
        nav.io.click(0.851, 0.851, 1.6)
        bought += 1
        spent += cur
        log(f"第{i}笔已点击 ✓ 累计 {bought} 个 / 约 {spent:,}")

    # 交易记录核对（直接点 交易记录 tab，兼容任意交易行子页）
    log("核对 交易记录-购买记录")
    nav.io.click(0.236, 0.103, 2.4)
    lines, _ = nav.io.cap("buy_history_check")
    rows = [z["text"] for z in lines if "航天冷却剂" in z["text"]]
    log(f"交易记录中「航天冷却剂」行数: {len(rows)}")
    nav.home()
    log(f"完成：尝试买入 {bought}/{args.qty} 个，估算花费 {spent:,}；已回大厅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
