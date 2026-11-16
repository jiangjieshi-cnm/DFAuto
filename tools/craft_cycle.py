# -*- coding: utf-8 -*-
"""自动制造循环（开发准备版，只读 dry-run）：进工作台-制造页 → 读状态 → 给出下一步计划。

状态机（依据 2026-11-15 实机观察 + data/ui_click_map.json screens.craft_bullets）：
  A 空闲可开工：右下主按钮 = 「一键补齐」或「生产」
  B 生产中：右侧显示「剩余时间：HH:MM:SS」+「中止」按钮
  C 待收货：右下主按钮 = 「收货」→ 点击后出「获得奖励」弹窗 → 点「继续」
  D 材料不足：一键补齐清单里缺材料（需去交易行买 / 部门兑换）

本工具**只读**：绝不点「一键补齐」「生产」「中止」「收货」。

    python tools/craft_cycle.py            # 读状态并打印计划
    python tools/craft_cycle.py --json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from dfauto.fastio import FastAgentIO  # noqa: E402
from dfauto.ocr import parse_duration  # noqa: E402

SHOTS = ROOT / "_shots" / "craft_cycle"
SPECOPS_CARD = {"工作台": (0.3037, 0.246)}
TRADE_NAV = (0.371, 0.051)
SPECOPS_NAV = (0.439, 0.051)
CRAFT_ENTRY = (0.806, 0.837)
MAIN_BTN_ROI = (0.78, 0.83, 0.97, 0.94)
DETAIL_ROI = (0.30, 0.15, 0.72, 0.32)
MATERIAL_ROI = (0.30, 0.60, 0.95, 1.0)
RECIPE_ROI = (0.02, 0.12, 0.33, 0.98)
BATCH = timedelta(hours=8)
BATCHES_PER_DAY = 3


def blob(lines) -> str:
    return "".join(z["text"] for z in lines)


class CraftCycle:
    def __init__(self, io: FastAgentIO | None = None) -> None:
        self.io = io or FastAgentIO()
        self.io.refresh_rect()

    # ---------------------------------------------------------------- 导航
    def goto_craft_page(self, tries: int = 8) -> bool:
        """从任意页面回到 工作台-制造页（只点击导航，不做提交动作）。"""
        self.io.ensure_foreground()
        for _ in range(tries):
            img = self.io.shot()
            txt = blob(self.io.ocr(img, scale=1.6))
            if "参考价格" in txt and "仓库数量" in txt and "全部类型" in txt:
                return True                                  # 已在制造页
            if "一键补齐" in txt or "剩余时间" in txt or "中止" in txt:
                return True                                  # 制造页另一种状态
            if "技术中心" in txt or "制药台" in txt:          # 特勤处总览
                self.io.click(*SPECOPS_CARD["工作台"], 2.6)
                continue
            if "制造" in txt and ("满级" in txt or "生产" in txt or "Lv" in txt):
                self.io.click(*CRAFT_ENTRY, 3.0)             # 设施浮层 → 制造
                continue
            if "上架数量" in txt or ("购买" in txt and "出售" in txt):
                self.io.click(*SPECOPS_NAV, 2.4)             # 交易行 → 特勤处
                continue
            if "交易行" in txt or "开始游戏" in txt or "仓库" in txt:
                self.io.click(*SPECOPS_NAV, 2.4)             # 顶栏 → 特勤处
                continue
            self.io.key("esc", 1.4)
        return False

    # ---------------------------------------------------------------- 读状态
    def read_state(self, img=None) -> dict:
        img = self.io.shot() if img is None else img
        detail = [z["text"] for z in self.io.ocr(img, roi=DETAIL_ROI, scale=2.6)]
        main_btn = [z["text"] for z in self.io.ocr(img, roi=MAIN_BTN_ROI, scale=2.4)]
        recipes = [{"t": z["text"], "y": round(z["y"], 4)}
                   for z in self.io.ocr(img, roi=RECIPE_ROI, scale=2.4)]
        mats = [z["text"] for z in self.io.ocr(img, roi=MATERIAL_ROI, scale=2.2)]
        text = " ".join(detail + main_btn + [r["t"] for r in recipes] + mats)

        remaining = None
        for t in detail + mats:
            if "剩余时间" in t or ":" in t:
                d = parse_duration(t)
                if d:
                    remaining = d
                    break
        item = None
        for t in detail:
            if "*" in t or "TTV" in t.upper() or re.search(r"[*\u00d7]", t):
                item = t
                break
        if item is None:
            for t in detail:
                if re.search(r"\d", t) and len(t) > 4:
                    item = t
                    break
        state = "unknown"
        if remaining:
            state = "crafting"
        elif "收货" in "".join(main_btn):
            state = "ready_to_claim"
        elif "一键补齐" in "".join(main_btn):
            state = "idle_materials_missing"
        elif "生产" in "".join(main_btn) or "制造" in "".join(main_btn):
            state = "idle_can_start"
        return {"state": state, "item": item, "remaining_s": remaining,
                "main_btn_text": "".join(main_btn), "detail": detail,
                "materials": mats[:12], "recipes": recipes[:10]}

    def plan(self, st: dict) -> dict:
        now = datetime.now()
        if st["state"] == "crafting" and st["remaining_s"]:
            done = now + timedelta(seconds=st["remaining_s"])
            step = ("等待完成→点「收货」→再点「一键补齐/生产」开第二批"
                    if st["remaining_s"] < 600 else "生产中，定时轮询；剩余 <10 分钟时准备收货")
            return {"action": "wait", "cron_at": done.isoformat(timespec="minutes"),
                    "next_step": step,
                    "batches_left_today": 2,
                    "schedule_hint": "每 8h 一批：完成即收货→立即开下一批（3 批/天）"}
        if st["state"] == "ready_to_claim":
            return {"action": "claim", "cron_at": now.isoformat(timespec="minutes"),
                    "next_step": "点主按钮「收货」→ 弹窗点「继续」→ 再开下一批"}
        if st["state"] == "idle_can_start":
            return {"action": "start", "cron_at": now.isoformat(timespec="minutes"),
                    "next_step": "选配方 → 点「生产」→ 读剩余时间"}
        if st["state"] == "idle_materials_missing":
            return {"action": "buy_materials", "cron_at": now.isoformat(timespec="minutes"),
                    "next_step": "点「一键补齐」读清单 → 去交易行买缺料（见 tools/buy_coolant.py 模式）"}
        return {"action": "unknown", "next_step": "截图人工确认"}


def main(argv) -> int:
    ap = argparse.ArgumentParser(description="工作台制造状态只读观察（dry-run）")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--shot", action="store_true", help="保存截图")
    args = ap.parse_args(argv)

    cc = CraftCycle()
    if not cc.goto_craft_page():
        print("无法到达制造页")
        return 2
    img = cc.io.shot()
    st = cc.read_state(img)
    pl = cc.plan(st)
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "client_rect": cc.io.rect, "state": st, "plan": pl}
    if args.shot:
        SHOTS.mkdir(parents=True, exist_ok=True)
        p = SHOTS / f"craft_{datetime.now().strftime('%H%M%S')}.png"
        cv2.imwrite(str(p), img)
        out["shot"] = str(p.relative_to(ROOT))
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
    else:
        print(f"状态: {st['state']}  item={st['item']}  剩余={st['remaining_s']}s")
        print(f"主按钮: {st['main_btn_text']!r}")
        print(f"计划: {pl}")
        print(f"配方列表: {[r['t'] for r in st['recipes'][:8]]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
