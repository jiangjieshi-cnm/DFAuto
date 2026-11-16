# -*- coding: utf-8 -*-
"""自动售卖流程（开发准备版，默认 dry-run，绝不自动提交上架）.

设计要点（依据 docs/sell_ui_research.md 实机探测 + 用户 2026-11-15 12:51 讲解）：
  * 出售页 = 左栏上架槽位 + 右栏仓库（**9 竖排格子**，横排数随拓展箱变化，物品可占多格）
  * 单击物品格弹出「上架物品」表单；表单里读 在售最低价 / 参考价格 / 预期收入 / 出售数量
  * 批量出售流程（用户实测）：点格子 → 数量滑条右端连点 2 次 → 核对左上「出售数量 n/n」全选
    → 价格「−」点 1 次 → 核对预期收入 → 点「上架」
  * 费率不硬编码：fee = 1 - 预期收入/(参考价格×数量)，实测 13.1%~14.5% 浮动
  * 安全：只有确认表单存在才允许 ESC（无表单时 ESC 会退出交易行）；
    「上架」按钮 (0.682,0.693) 必须显式 confirm 才点；
    agent 目前只支持 key/click/wheel，**没有文本输入** → 价格只能靠 ±按钮微调

用法：
    .venv\\Scripts\\python.exe -m dfauto.sellflow --scan          # 只扫描仓库网格，列出非空格
    .venv\\Scripts\\python.exe -m dfauto.sellflow --probe 0 0     # 点开第 r,c 格读表单（不提交）
    .venv\\Scripts\\python.exe -m dfauto.sellflow --plan TTV      # 模板找物品+读表单+算净收入（不提交）
    .venv\\Scripts\\python.exe -m dfauto.sellflow --batch-probe   # 批量流程演练：全选+压价，但不点上架
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from . import perception as perception_mod
from .submit_guard import guard_legacy_submit
from .fastio import FastAgentIO
from .ocr import parse_int

ROOT = Path(__file__).resolve().parents[2]

# 仓库 = 9 竖排；横排数随拓展箱变化（动态检测，不用固定 rows）
GRID = {"x0": 0.6433, "y0": 0.1671, "cw": 0.03386, "ch": 0.06019, "cols": 9, "rows": 13}
LIST_BTN = (0.6820, 0.6930)        # 上架按钮：提交动作，默认禁止
SELL_TAB = (0.169, 0.103)
TRADEHALL_NAV = (0.371, 0.051)
SPECOPS_NAV = (0.439, 0.051)

# 表单控件锚点（用户截图逐像素实测，原生 960×540）
FORM_ANCHORS = {
    "上架物品": (0.2354, 0.2339),
    "在售最低价": (0.2898, 0.3143),
    "物品名称": (0.6247, 0.3040),
    "出售数量": (0.6061, 0.4830),
    "使用售位": (0.7555, 0.4826),
    "数量减": (0.5875, 0.5204),
    "数量滑块右端": (0.7547, 0.5194),
    "数量加": (0.7760, 0.5204),
    "参考价格": (0.6568, 0.5603),
    "价格输入框": (0.6830, 0.5960),
    "价格减": (0.5880, 0.5972),
    "价格加": (0.7760, 0.5963),
    "预期收入": (0.6996, 0.6469),
    "上架": (0.6820, 0.6930),
}
FORM_KEYS = ("上架物品", "在售最低价", "参考价格", "预期收入", "出售数量", "使用售位")

# 金额解析：兼容 OCR 把千分位逗号读成点/空格的情况（"437.953"→437953）
AMOUNT_RE = re.compile(r"\d{1,3}(?:[,.\s]\d{3})+|\d{3,}")


def _amount(text: str | None) -> int | None:
    if not text:
        return None
    m = AMOUNT_RE.search(text)
    if not m:
        return None
    return int(re.sub(r"[,.\s]", "", m.group(0)))

# 扫描时用于解析表单的字段模式（容错 OCR 噪声）
FIELD_PATTERNS = {
    "在售最低价": r"最低价",
    "参考价格": r"参考价",
    "预期收入": r"预期收入",
    "出售数量": r"出售数量",
    "使用售位": r"使用售位",
}


@dataclass
class FormFields:
    lowest_price: int | None = None
    ref_price: int | None = None
    expected_income: int | None = None
    price_input: int | None = None
    qty: int | None = None
    qty_max: int | None = None
    slots_used: int | None = None
    slots_max: int | None = None
    item_name: str | None = None
    raw: dict = field(default_factory=dict)

    @property
    def selected_all(self) -> bool:
        return bool(self.qty and self.qty_max and self.qty >= self.qty_max)

    @property
    def fee_rate(self) -> float | None:
        price = self.price_input or self.lowest_price or self.ref_price
        if not (price and self.qty and self.expected_income):
            return None
        gross = price * self.qty
        return 1.0 - self.expected_income / gross if gross else None

    @property
    def net_per_unit(self) -> float | None:
        if self.expected_income and self.qty:
            return self.expected_income / self.qty
        return None

    def to_dict(self) -> dict:
        return {"item": self.item_name, "lowest_price": self.lowest_price,
                "ref_price": self.ref_price, "price_input": self.price_input,
                "expected_income": self.expected_income, "qty": self.qty,
                "qty_max": self.qty_max, "selected_all": self.selected_all,
                "slots": [self.slots_used, self.slots_max],
                "fee_rate": round(self.fee_rate, 4) if self.fee_rate is not None else None,
                "net_per_unit": round(self.net_per_unit, 1) if self.net_per_unit else None}


class SellFlow:
    def __init__(self, io: FastAgentIO | None = None) -> None:
        self.io = io or FastAgentIO()
        self.perception = perception_mod.default()
        self.io.refresh_rect()

    # ---------------------------------------------------------------- 导航
    def blob(self, lines) -> str:
        return "".join(z["text"] for z in lines)

    def ensure_sell(self, tries: int = 10) -> bool:
        """到达 交易行-出售。注意：无表单时不要按 ESC（会退出交易行）。"""
        self.io.ensure_foreground()
        for _ in range(tries):
            img = self.io.shot()
            top = self.blob(self.perception.ocr_dicts(img, roi=(0.0, 0.0, 1.0, 0.13), scale=1.6))
            left = self.blob(self.perception.ocr_dicts(img, roi=(0.0, 0.10, 0.60, 0.95), scale=1.6))
            if "上架数量" in top or "上架数量" in left:
                return True
            if "购买" in top and "出售" in top:
                self.io.click(*SELL_TAB, 1.8)
                continue
            if "交易行" in top:
                self.io.click(*TRADEHALL_NAV, 2.4)
                continue
            # 其他页面（制造页/设施浮层等）：ESC 逐层退出；出售页本身已在上面 return，
            # 因此这里的 ESC 不会误关「出售页」——若已在出售页而无「上架数量」说明是异常态。
            self.io.key("esc", 1.4)
        return False

    # ---------------------------------------------------------------- 网格
    def grid_roi(self, img: np.ndarray) -> tuple[int, int, int, int]:
        h, w = img.shape[:2]
        return (int(GRID["x0"] * w), int(GRID["y0"] * h),
                int((GRID["x0"] + GRID["cols"] * GRID["cw"]) * w),
                int((GRID["y0"] + GRID["rows"] * GRID["ch"]) * h))

    def scan_cells(self, img: np.ndarray, min_std: float = 14.0) -> list[dict]:
        """返回非空 cell 列表；std>14 判非空（实测空槽 6~10）。"""
        h, w = img.shape[:2]
        out = []
        for r in range(GRID["rows"]):
            for c in range(GRID["cols"]):
                cx = (GRID["x0"] + (c + 0.5) * GRID["cw"])
                cy = (GRID["y0"] + (r + 0.5) * GRID["ch"])
                px, py = int(cx * w), int(cy * h)
                hw = int(GRID["cw"] * w * 0.42)
                hh = int(GRID["ch"] * h * 0.42)
                cell = img[py - hh:py + hh, px - hw:px + hw]
                if cell.size == 0:
                    continue
                std = float(cell.std())
                if std >= min_std:
                    out.append({"r": r, "c": c, "x": round(cx, 4), "y": round(cy, 4), "std": round(std, 1)})
        return out

    def match_icon(self, img: np.ndarray, tpl_path: str | Path,
                   threshold: float = 0.68,
                   scales: tuple[float, ...] = (0.40, 0.45, 0.50, 0.55, 0.95, 1.0)) -> list[dict]:
        """在网格区域内多尺度匹配图标模板，返回去重后的命中（归一化坐标）。"""
        from dfauto import perception as perception_mod

        tpl = cv2.imread(str(tpl_path))
        if tpl is None:
            return []
        x0, y0, x1, y1 = self.grid_roi(img)
        grid = img[y0:y1, x0:x1]
        h, w = img.shape[:2]
        hits = []
        raw = perception_mod.default().match_raw(grid, tpl, threshold=threshold,
                                                 scales=tuple(scales), max_hits=400)
        for item in raw:
            bx0, by0, bx1, by1 = item["box"]
            hits.append({"score": round(float(item["score"]), 3),
                         "x": round((x0 + (bx0 + bx1) / 2) / w, 4),
                         "y": round((y0 + (by0 + by1) / 2) / h, 4)})
        kept: list[dict] = []
        for h1 in hits:
            if all(abs(h1["x"] - k["x"]) > GRID["cw"] * 0.7 or abs(h1["y"] - k["y"]) > GRID["ch"] * 0.7
                   for k in kept):
                kept.append(h1)
        return kept

    def identify_cells(self, img: np.ndarray, tpl_path: str | Path,
                       threshold: float = 0.80, min_std: float = 14.0) -> list[dict]:
        """逐格识别：只对非空格做模板匹配，取每格最高分。

        比"全网格滑窗"稳得多：小模板（16~29px）在整网格上滑窗会产生大量伪命中；
        把搜索空间限制在 cell 内部后，分数判别清晰（出售页 TTV 实测 0.85~0.87）。
        """
        tpl = cv2.imread(str(tpl_path))
        if tpl is None:
            return []
        from dfauto import perception as perception_mod

        h, w = img.shape[:2]
        p = perception_mod.default()
        out = []
        for r in range(GRID["rows"]):
            for c in range(GRID["cols"]):
                cx = (GRID["x0"] + (c + 0.5) * GRID["cw"])
                cy = (GRID["y0"] + (r + 0.5) * GRID["ch"])
                px, py = int(cx * w), int(cy * h)
                hw = int(GRID["cw"] * w * 0.55)
                hh = int(GRID["ch"] * h * 0.55)
                cell = img[py - hh:py + hh, px - hw:px + hw]
                if cell.size == 0 or float(cell.std()) < min_std:
                    continue
                ch_, cw_ = cell.shape[:2]
                best = 0.0
                for s in (1.0, 1.1, 1.2, 0.9, 0.8):
                    t = cv2.resize(tpl, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
                    if t.shape[0] > ch_ or t.shape[1] > cw_:
                        continue
                    hits = p.match_raw(cell, t, threshold=threshold, scales=(1.0,))
                    if hits:
                        best = max(best, float(hits[0]["score"]))
                if best >= threshold:
                    out.append({"r": r, "c": c, "x": round(cx, 4), "y": round(cy, 4),
                                "score": round(best, 3)})
        out.sort(key=lambda d: -d["score"])
        return out

    # ---------------------------------------------------------------- 表单
    def form_open(self, img: np.ndarray) -> bool:
        txt = self.blob(self.perception.ocr_dicts(img, scale=2.0))
        return "上架物品" in txt

    def _read_qty_slots(self, img: np.ndarray) -> tuple[tuple[int, int] | None, tuple[int, int] | None]:
        """读「出售数量 n/m」与「使用售位 a/b」。

        同一行两组 n/m：左（x≈0.61）=出售数量，右（x≈0.777）=使用售位。
        小字单帧 OCR 不稳（"1/1" 可能读成 "21"），左右分开 ROI、多尺度投票取多数。
        """
        from collections import Counter

        def vote(roi: tuple[float, float, float, float]) -> tuple[int, int] | None:
            c: Counter = Counter()
            for sc in (2.5, 3.0, 3.5, 4.0):
                try:
                    lines = self.perception.ocr_dicts(img, roi=roi, scale=sc)
                except Exception:  # noqa: BLE001
                    continue
                txt = " ".join(z["text"] for z in lines)
                for m in re.finditer(r"(\d{1,3})\s*/\s*(\d{1,3})", txt):
                    a, b = int(m.group(1)), int(m.group(2))
                    if 0 < a <= b < 2000:
                        c[(a, b)] += 1
            return c.most_common(1)[0][0] if c else None

        qty = vote((0.53, 0.455, 0.672, 0.515))
        slots = vote((0.668, 0.455, 0.80, 0.515))
        return qty, slots

    def read_form(self, img: np.ndarray) -> FormFields | None:
        """按**锚点最近邻**解析表单字段（比 y 分带稳，实测 10/10 张探测截图全部正确）。

        分 4 个小 ROI 各 OCR 一次（ROI 越小、放大越多，数字越准）：
          ① 右面板 0.53–0.80 × 0.26–0.69 → 参考价格 / 价格输入框 / 预期收入（按锚点归类）
          ② 0.20–0.40 × 0.29–0.34 → 在售最低价
          ③ 0.53–0.80 × 0.46–0.51 → 出售数量 n/n + 使用售位 n/n
          ④ 0.54–0.77 × 0.28–0.32 → 物品名称
        """
        if not self.form_open(img):
            return None
        f = FormFields()

        # ① 金额三兄弟：按最近锚点归类
        panel = self.perception.ocr_dicts(img, roi=(0.53, 0.26, 0.80, 0.69), scale=3.2)
        anchors = {"ref_price": (0.6568, 0.5603), "price_input": (0.6830, 0.5960),
                   "expected_income": (0.6996, 0.6469)}
        for z in panel:
            v = _amount(z["text"])
            if not v:
                continue
            key = min(anchors, key=lambda k: (anchors[k][0] - z["x"]) ** 2 + (anchors[k][1] - z["y"]) ** 2)
            d = ((anchors[key][0] - z["x"]) ** 2 + (anchors[key][1] - z["y"]) ** 2) ** 0.5
            if d < 0.06 and getattr(f, key) is None:
                setattr(f, key, v)

        # ② 在售最低价
        low = self.perception.ocr_dicts(img, roi=(0.20, 0.29, 0.42, 0.34), scale=3.0)
        for z in low:
            v = _amount(z["text"])
            if v:
                f.lowest_price = v
                break

        # ③ 出售数量 / 使用售位：同一行两组 n/m，左侧=数量、右侧=售位（多尺度投票，抗单帧误读）
        q, slots = self._read_qty_slots(img)
        if q:
            f.qty, f.qty_max = q
        if slots:
            f.slots_used, f.slots_max = slots

        # ④ 物品名称
        nm = self.perception.ocr_dicts(img, roi=(0.54, 0.28, 0.77, 0.32), scale=2.6)
        for z in nm:
            t = z["text"].strip()
            if len(t) >= 3 and not any(k in t for k in ("最低价", "挂单")):
                f.item_name = t
                break

        f.raw = {"panel": [z["text"] for z in panel],
                 "low": [z["text"] for z in low],
                 "qty_slots": {"qty": q, "slots": slots}, "name": f.item_name}
        if f.price_input is None and f.expected_income is None and f.lowest_price is None:
            return None
        return f

    @staticmethod
    def _near(lines: list[dict], key: str) -> int | None:
        for i, z in enumerate(lines):
            if key in z["text"]:
                for nxt in lines[i:i + 3]:
                    nums = re.findall(r"\d[\d,\.\s]*", nxt["text"])
                    if nums:
                        v = parse_int(nums[0])
                        if v and v > 10:
                            return v
        return None

    def close_form(self, img: np.ndarray | None = None) -> bool:
        """仅当表单存在时按 ESC（无表单时 ESC 会退出交易行 → 改走 ensure_sell）。"""
        if img is None:
            img = self.io.shot()
        if self.form_open(img):
            self.io.key("esc", 1.2)
            return True
        self.ensure_sell()
        return False

    def open_cell(self, cell: dict, settle: float = 1.8) -> tuple[FormFields | None, np.ndarray]:
        self.io.click(cell["x"], cell["y"], settle)
        img = self.io.shot()
        if not self.form_open(img):
            return None, img
        return self.read_form(img), img

    # ---------------------------------------------------------------- 批量出售流程
    def batch_probe(self, cell: dict | None = None, max_qty_clicks: int = 3,
                    undercut: bool = True, settle: float = 1.8) -> dict:
        """批量出售演练（默认不提交）：开表单 → 全选 → 压价一档 → 读字段。

        用户实测流程（2026-11-15 12:51）：
          点物品格 → 数量滑条右端连点 2 次 → 核对左上「出售数量 n/n」全选 → 价格「−」1 次 → 上架
        本方法只做到「压价后读数」，提交由 submit_listing(confirm=True) 单独完成。

        Returns:
            {"ok": bool, "reason": str, "steps": [...], "form": dict, "price_after": int|None}
        """
        out: dict = {"ok": False, "steps": []}
        if cell is None:
            return {"ok": False, "reason": "no_cell"}
        self.io.click(cell["x"], cell["y"], settle)
        img = self.io.shot()
        if not self.form_open(img):
            out["reason"] = "form_not_open"
            return out
        f = self.read_form(img)
        out["steps"].append({"action": "open_form", "form": f.to_dict() if f else None,
                             "shot": self._save(img, "batch_open")})

        # 1) 全选：点滑块右端（用户红框②），直到 出售数量 = 上限
        clicks = 0
        while f and not f.selected_all and clicks < max_qty_clicks:
            self.io.click(*FORM_ANCHORS["数量滑块右端"], 0.7)
            clicks += 1
            img = self.io.shot()
            f = self.read_form(img)
            out["steps"].append({"action": f"slider_right#{clicks}",
                                 "qty": [f.qty, f.qty_max] if f else None,
                                 "shot": self._save(img, f"batch_qty{clicks}")})
        if not (f and f.selected_all):
            out["reason"] = f"not_all_selected({f.qty if f else '?'}/{(f.qty_max if f else '?')})"
            out["form"] = f.to_dict() if f else None
            return out

        # 2) 压价一档：点价格「−」（用户红框③）
        if undercut:
            self.io.click(*FORM_ANCHORS["价格减"], 0.8)
            img = self.io.shot()
            f2 = self.read_form(img)
            out["steps"].append({"action": "price_minus",
                                 "price": f2.price_input if f2 else None,
                                 "expected_income": f2.expected_income if f2 else None,
                                 "shot": self._save(img, "batch_price")})
            f = f2 or f

        out.update({"ok": True, "form": f.to_dict() if f else None,
                    "qty_clicks": clicks})
        return out

    def batch_sell(self, cell: dict, undercut: bool = True,
                   price_floor: int | None = None, confirm: bool = False) -> dict:
        """完整批量出售。confirm=False（默认）只演练到压价后读数，绝不点「上架」。"""
        plan = self.batch_probe(cell, undercut=undercut)
        if not plan.get("ok"):
            if plan.get("reason") != "form_not_open":
                self.close_form()
            return plan
        f = plan.get("form") or {}
        if price_floor is not None and f.get("expected_income") is not None:
            net = f["expected_income"] / (f.get("qty") or 1)
            plan["net_per_unit"] = round(net, 1)
            plan["gate_passed"] = net >= price_floor
            if not plan["gate_passed"]:
                self.close_form()
                plan["ok"] = False
                plan["reason"] = f"price_gate_failed(net={net:.0f} < {price_floor})"
                return plan
        if not confirm:
            self.close_form()
            plan["submitted"] = False
            plan["note"] = "dry-run：已全选并压价，未点「上架」；确认后才会提交"
            return plan
        # 提交前再次确认表单仍在
        img = self.io.shot()
        if not self.form_open(img):
            raise RuntimeError("上架前复核失败：表单不在")
        guard_legacy_submit("S08", "sell", "market_sell", dry_run=False)
        self.io.click(*LIST_BTN, 2.2)       # ← 唯一提交点
        plan["submitted"] = True
        return plan

    @staticmethod
    def _save(img: np.ndarray, tag: str) -> str:
        try:
            d = ROOT / "_shots" / "sell_batch"
            d.mkdir(parents=True, exist_ok=True)
            from datetime import datetime
            p = d / f"{tag}_{datetime.now().strftime('%H%M%S')}.png"
            cv2.imwrite(str(p), img)
            return str(p.relative_to(ROOT))
        except Exception:  # noqa: BLE001
            return ""

    # ---------------------------------------------------------------- 上架（默认禁止）
    def submit_listing(self, price: int | None = None, qty: int | None = None, confirm: bool = False) -> None:
        """提交上架。默认 dry-run 直接抛错；只有 confirm=True 才继续（仍需价格闸门）。"""
        if not confirm:
            raise PermissionError("dry-run：上架属于提交动作，必须显式 confirm=True 且人工确认价格")
        img = self.io.shot()
        if not self.form_open(img):
            raise RuntimeError("表单不在，拒绝点击上架按钮")
        guard_legacy_submit("S09", "sell", "market_sell", dry_run=False)
        self.io.click(*LIST_BTN, 2.2)      # ← 唯一的提交点
        return None


def _main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="自动售卖开发准备工具（默认 dry-run）")
    ap.add_argument("--scan", action="store_true", help="只扫描网格非空格")
    ap.add_argument("--probe", nargs=2, type=int, metavar=("ROW", "COL"), help="点开指定格读表单")
    ap.add_argument("--plan", metavar="ITEM", help="按图标模板 <ITEM>.png 找物品并读表单（不提交）")
    ap.add_argument("--batch-probe", nargs=2, type=int, metavar=("ROW", "COL"),
                    help="批量出售演练：点开该格 → 全选 → 压价一档 → 读数（不提交）")
    ap.add_argument("--batch-sell", nargs=2, type=int, metavar=("ROW", "COL"),
                    help="完整批量出售（默认 dry-run；需 --confirm 才真正点「上架」）")
    ap.add_argument("--confirm", action="store_true", help="允许提交上架（危险，需人工复核）")
    ap.add_argument("--price-floor", type=int, default=None, help="到手单价下限，低于则放弃")
    ap.add_argument("--tpl-dir", default=str(ROOT / "data" / "templates"))
    ap.add_argument("--json", action="store_true", help="以 JSON 输出")
    args = ap.parse_args(argv)

    flow = SellFlow()
    if not flow.ensure_sell():
        print("无法到达出售页")
        return 2
    img = flow.io.shot()
    result: dict = {}

    if args.scan or not (args.probe or args.plan):
        cells = flow.scan_cells(img)
        result["client_rect"] = flow.io.rect
        result["filled"] = len(cells)
        result["cells"] = cells
        if not args.json:
            print(f"非空 cell {len(cells)} 个")
            for c in cells[:20]:
                print(f"  r{c['r']}c{c['c']} std={c['std']} @({c['x']:.3f},{c['y']:.3f})")

    if args.probe:
        r, c = args.probe
        cell = {"r": r, "c": c,
                "x": GRID["x0"] + (c + 0.5) * GRID["cw"],
                "y": GRID["y0"] + (r + 0.5) * GRID["ch"]}
        form, fimg = flow.open_cell(cell)
        result["probe"] = {"cell": cell, "form": form.to_dict() if form else None}
        if form:
            flow.close_form(fimg)
        if not args.json:
            print("表单:", form.to_dict() if form else "未打开（空格/不可售/已上架）")

    if args.plan:
        tpl = Path(args.tpl_dir) / f"{args.plan}.png"
        tpl_sell = Path(args.tpl_dir) / f"{args.plan}_sell.png"
        if tpl_sell.exists():
            tpl = tpl_sell          # 已按出售页尺度预缩放的模板优先
        if tpl_sell.exists():
            hits = flow.identify_cells(img, tpl, threshold=0.80)
        else:
            hits = flow.match_icon(img, tpl)
        result["plan"] = {"template": str(tpl), "hits": hits[:10]}
        plans = []
        for h in hits[:5]:
            form, fimg = flow.open_cell({"x": h["x"], "y": h["y"]})
            if form:
                plans.append({"hit": h, "form": form.to_dict()})
                flow.close_form(fimg)
        result["plan"]["forms"] = plans
        if not args.json:
            print(f"模板命中 {len(hits)} 个: {hits[:5]}")
            for p in plans:
                print("  表单:", p["form"])

    if args.batch_probe or args.batch_sell:
        r, c = args.batch_probe or args.batch_sell
        cell = {"r": r, "c": c,
                "x": GRID["x0"] + (c + 0.5) * GRID["cw"],
                "y": GRID["y0"] + (r + 0.5) * GRID["ch"]}
        if args.batch_probe:
            res = flow.batch_probe(cell)
            flow.close_form()
            result["batch_probe"] = res
            if not args.json:
                print("批量演练:", json.dumps(res, ensure_ascii=False, indent=1)[:800])
        else:
            res = flow.batch_sell(cell, price_floor=args.price_floor, confirm=args.confirm)
            result["batch_sell"] = res
            if not args.json:
                print("批量出售:", json.dumps(res, ensure_ascii=False, indent=1)[:800])

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))

