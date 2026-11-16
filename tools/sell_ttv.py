# -*- coding: utf-8 -*-
"""陪伴式（日志观测）上架 .300 BLK TTV —— 峰值窗口 + 价格审核.

流程：回大厅 → 交易行-出售 → 弹药分类 → 第一横排找含「300」的格子 → 上架物品对话框
      → 读在售最低价 → 若 ≥ 目标价则提交上架；否则 ESC 等待后重试（最多 N 分钟）。
"""
from __future__ import annotations

import argparse
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from dfauto.ocr import Ocr  # noqa: E402
from dfauto.uinav import AgentIO, Navigator  # noqa: E402
from dfauto.submit_guard import BypassBlocked, guard_legacy_submit  # noqa: E402

LOG_DIR = ROOT / "_shots" / "companion"
SESSION: dict = {}
OCR = Ocr()


def log(msg: str, level: str = "INFO") -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[{ts}] [{level}] {msg}"
    print(line, flush=True)
    p = SESSION.get("log")
    if p:
        with p.open("a", encoding="utf-8") as f:
            f.write(line + "\n")


GRID = (0.60, 0.10, 1.0, 0.95)


def grid_items(shot: str) -> list[dict]:
    img = cv2.imread(shot)
    if img is None:
        return []
    h, w = img.shape[:2]
    x0, y0, x1, y1 = GRID
    crop = img[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]
    out = []
    for ln in OCR.read(crop, scale=4.5):
        bx0, by0, bx1, by1 = ln.box
        cw, ch = crop.shape[1], crop.shape[0]
        out.append({"text": ln.text,
                    "x": round(x0 + (bx0 + bx1) / 2 / cw * (x1 - x0), 4),
                    "y": round(y0 + (by0 + by1) / 2 / ch * (y1 - y0), 4)})
    return out


def blob(lines: list[dict]) -> str:
    return "".join(z["text"] for z in lines)


def parse_lowest(lines: list[dict]) -> int | None:
    pat = re.compile(r"\d{1,3}(?:[,.]\d{3})+|\d{4,}")
    for z in lines:
        if "最低价" in z["text"]:
            vals = [int(re.sub(r"[,.]", "", n)) for n in pat.findall(z["text"])]
            vals = [v for v in vals if 500 <= v <= 100000]
            if vals:
                return max(vals)
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-price", type=int, default=7300, help="低于该价不卖（等峰值）")
    ap.add_argument("--max-wait-min", type=float, default=20)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logp = LOG_DIR / f"sell_ttv_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
    SESSION["log"] = logp
    log(f"会话开始 | 上架 .300 BLK TTV | 最低可卖价={args.min_price:,} | dry_run={args.dry_run}")

    nav = Navigator(verbose=False)
    io = nav.io
    log(f"当前界面: {nav.where()}")
    if "上架物品" in blob(nav.io.cap('probe')[0]):
        io.key("esc", 1.6)
    nav.home()
    if not nav.goto("tradehall_sell"):
        log("进入 交易行-出售 失败", "ERR")
        return 2
    log("已进入 交易行-出售 ✓")

    deadline = time.time() + args.max_wait_min * 60
    attempt = 0
    while time.time() < deadline:
        attempt += 1
        lines, shot = io.cap(f"sell_grid_pre_{attempt}")
        if "请选择要上架的道具" in blob(lines) or "上架数量" in blob(lines):
            io.click(0.627, 0.366, 2.0)  # 弹药分类
            lines, shot = io.cap(f"sell_grid_ammo_{attempt}")
        items = grid_items(shot)
        # 用户提示：第一横排找含「300」的格子
        cand = [z for z in items if "300" in z["text"]]
        cell = cand[0] if cand else {"x": 0.7055, "y": 0.193, "text": "fallback(第一横排第2格)"}
        log(f"第{attempt}次：选择格子 {cell['text']} @({cell['x']},{cell['y']})")
        io.click(cell["x"], cell["y"], 2.4)
        lines, shot = io.cap(f"sell_dialog_{attempt}")
        b = blob(lines)
        if "上架物品" not in b and "出售数量" not in b:
            log("上架对话框未打开，ESC 重试")
            io.key("esc", 1.2)
            time.sleep(3)
            continue
        price = parse_lowest(lines)
        log(f"  上架对话框：在售最低价={price} | 出售数量={[z['text'] for z in lines if '出售数量' in z['text']]}")
        if price is None:
            log("  未解析到在售最低价", "WARN")
        if price is not None and price < args.min_price:
            log(f"  价格 {price:,} < 目标 {args.min_price:,}，等待峰值窗口…")
            io.key("esc", 1.2)
            time.sleep(60)
            continue
        log(f"  价格达标（{price:,} ≥ {args.min_price:,}）→ 提交上架")
        if args.dry_run:
            log("  dry-run：不提交，ESC 退出")
            io.key("esc", 1.4)
            return 0
        try:
            guard_legacy_submit("T02", "sell", "market_sell", dry_run=False)
        except BypassBlocked as exc:
            log(f"提交被安全守卫阻断（未点击上架）：{exc}", "ERR")
            io.key("esc", 1.4)
            return 5
        io.click(0.683, 0.694, 2.6)  # 上架
        lines, shot = io.cap("sell_after_submit")
        b2 = blob(lines)
        log(f"  提交后界面: {b2[:180]}")
        # 可能的二次确认
        for kw, xy in (("确认", (0.583, 0.625)), ("确定", (0.583, 0.625))):
            if kw in b2:
                log(f"  出现二次确认「{kw}」→ 点击")
                io.click(xy[0], xy[1], 2.4)
                lines, shot = io.cap("sell_after_confirm")
                break
        b3 = blob(lines)
        if "上架" in b3 and ("成功" in b3 or "售位" in b3 or "预计收入" not in b3):
            log("  上架提交完成（界面已变化）")
        log(f"  结果界面片段: {b3[:200]}")
        io.key("esc", 1.4)
        return 0
    log("等待峰值窗口超时，未上架", "WARN")
    nav.home()
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
