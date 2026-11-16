"""每日价格窗口分析：找"材料最便宜 / 成品最贵"的时段，排制造-上架时间表.

数据来源：zxfps `/api/sjz/hour?id=` —— 近 72 小时逐小时成交/挂单价（北京时间）。
方法：
  1. 把 72 小时序列按"小时(0-23)"聚合（每小时约 3 个样本）得到日内曲线；
  2. 成品曲线 × (1 - 手续费) − 材料成本曲线 = 该小时利润；
  3. 因为制造要 N 小时，真正最优是"开工时材料便宜 + 完工时成品贵"，
     对每个开工小时 c 计算：sell_hour = (c + craft_hours) % 24，
     profit(c) = output[sell_hour]*(1-fee) − material_cost[c]；
  4. 输出"最佳开工时段 / 最佳上架时段 / 逐小时明细"。

对不可交易材料（如 钛合金、高级燃料）无法取行情：用当前配方/兑换估值作为常量，
并把 `fixed` 标记写进报告（这部分不随小时波动）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .market import zxfps_client as zx

_HOUR_RE = re.compile(r"(\d{1,2})\s*时")


def _hour_of(label: str) -> int | None:
    m = _HOUR_RE.search(str(label))
    if not m:
        return None
    h = int(m.group(1))
    return h if 0 <= h <= 23 else None


def hourly_profile(client: "zx.ZxfpsClient", item_id: int | None) -> tuple[list[float | None], int]:
    """返回 (24 长度的小时均值数组, 样本数). 无数据时全 None."""
    prof: list[list[float]] = [[] for _ in range(24)]
    if not item_id:
        return [None] * 24, 0
    try:
        series = client.fetch_price_history(int(item_id), kind="72h")
    except Exception:  # noqa: BLE001
        return [None] * 24, 0
    values = series.get("values") or []
    labels = series.get("labels") or []
    for lab, val in zip(labels, values):
        h = _hour_of(lab)
        if h is None:
            continue
        try:
            v = float(val)
        except (TypeError, ValueError):
            continue
        if v > 0:
            prof[h].append(v)
    out: list[float | None] = [None] * 24
    samples = 0
    for h in range(24):
        if prof[h]:
            out[h] = sum(prof[h]) / len(prof[h])
            samples += len(prof[h])
    return out, samples


@dataclass
class WindowAnalysis:
    target: str
    item_id: int | None
    craft_hours: float
    fee_rate: float
    samples: int
    materials: list[dict[str, Any]] = field(default_factory=list)
    hours: list[dict[str, Any]] = field(default_factory=list)
    best_craft_hours: list[int] = field(default_factory=list)   # 材料最便宜
    best_sell_hours: list[int] = field(default_factory=list)    # 成品最贵
    best_schedule: list[dict[str, Any]] = field(default_factory=list)  # 考虑制造时长后的最优开工
    available: bool = False
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "target": self.target, "item_id": self.item_id,
            "craft_hours": self.craft_hours, "fee_rate": self.fee_rate,
            "samples": self.samples, "available": self.available, "note": self.note,
            "materials": self.materials, "hours": self.hours,
            "best_craft_hours": self.best_craft_hours,
            "best_sell_hours": self.best_sell_hours,
            "best_schedule": self.best_schedule,
        }

    def to_markdown(self) -> str:
        lines: list[str] = []
        lines.append(f"### 每日窗口：{self.target}")
        if not self.available:
            lines.append(f"- 无法分析：{self.note or '缺少逐小时价格数据'}")
            return "\n".join(lines)
        fmt_hours = lambda hs: "、".join(f"{h:02d}:00" for h in hs) or "无"
        lines.append(f"- 数据：近 72 小时逐小时价格，样本 {self.samples} 个；制造耗时 {self.craft_hours:g} 小时；"
                     f"手续费/保证金按 {self.fee_rate:.0%} 计")
        lines.append(f"- **材料最便宜时段**：{fmt_hours(self.best_craft_hours)}")
        lines.append(f"- **成品最贵时段**：{fmt_hours(self.best_sell_hours)}")
        if self.best_schedule:
            lines.append("")
            lines.append("| 开工时间 | 完工/上架时间 | 预计单价 | 材料成本 | 单件利润 |")
            lines.append("|---|---|---|---|---|")
            for s in self.best_schedule[:5]:
                lines.append(f"| {s['craft_hour']:02d}:00 | {s['sell_hour']:02d}:00 | "
                             f"{s['output_price']:,.0f} | {s['material_cost']:,.0f} | {s['profit']:,.0f} |")
            best = self.best_schedule[0]
            lines.append("")
            lines.append(f"> 结论：**{best['craft_hour']:02d}:00 前后开工，{best['sell_hour']:02d}:00 前后上架** "
                         f"预期单件利润最高（约 {best['profit']:,.0f}）")
        fixed = [m["name"] for m in self.materials if m.get("fixed")]
        if fixed:
            lines.append(f"- 注：{('、'.join(fixed))} 为不可交易材料，按当前估值固定计入，不随小时波动")
        return "\n".join(lines)


def analyze_target(
    client: "zx.ZxfpsClient",
    target_name: str,
    target_item_id: int | None,
    materials: list[dict[str, Any]],
    craft_hours: float,
    fee_rate: float = 0.13,
    top_n: int = 3,
) -> WindowAnalysis:
    """materials: [{"name","qty","item_id"|None,"fixed_unit_price"}...]"""
    out_prof, out_samples = hourly_profile(client, target_item_id)
    mat_profs: list[tuple[dict[str, Any], list[float | None]]] = []
    samples = out_samples
    for m in materials:
        prof, n = hourly_profile(client, m.get("item_id"))
        mat_profs.append((m, prof))
        samples += n

    res = WindowAnalysis(target=target_name, item_id=target_item_id,
                         craft_hours=craft_hours, fee_rate=fee_rate, samples=samples,
                         materials=materials)
    if all(v is None for v in out_prof):
        res.available = False
        res.note = "成品缺少 72h 逐小时价格（可能禁止交易或数据不足）"
        return res

    # 材料逐小时成本（缺失用固定/当前值兜底）
    mat_cost: list[float] = [0.0] * 24
    for m, prof in mat_profs:
        qty = float(m.get("qty") or 1)
        last_good = None
        for h in range(24):
            v = prof[h]
            if v is None:
                v = m.get("fixed_unit_price") or 0
            else:
                last_good = v
            mat_cost[h] += qty * float(v or 0)

    hours: list[dict[str, Any]] = []
    for h in range(24):
        if out_prof[h] is None:
            continue
        out_price = float(out_prof[h])
        net = out_price * (1 - fee_rate)
        hours.append({"hour": h, "output_price": round(out_price), "material_cost": round(mat_cost[h]),
                      "profit": round(net - mat_cost[h])})
    if not hours:
        res.available = False
        res.note = "成品 24 小时曲线为空"
        return res
    res.hours = hours
    res.available = True

    # 材料最便宜 / 成品最贵（只看有数据的整点）
    valid_hours = [r["hour"] for r in hours]
    mat_sorted = sorted(valid_hours, key=lambda h: mat_cost[h])[:top_n]
    out_sorted = sorted(valid_hours, key=lambda h: -(out_prof[h] or 0))[:top_n]
    res.best_craft_hours = sorted(mat_sorted)
    res.best_sell_hours = sorted(out_sorted)

    # 考虑制造时长的排程（开工 c -> 完工 (c+dur)%24 上架）
    dur = int(round(craft_hours))
    schedule: list[dict[str, Any]] = []
    for c in valid_hours:
        sell_h = int((c + dur) % 24)
        out_val = out_prof[sell_h]
        if out_val is None:
            continue
        net = float(out_val) * (1 - fee_rate)
        profit = net - mat_cost[c]
        schedule.append({"craft_hour": c, "sell_hour": sell_h,
                         "output_price": round(float(out_val)),
                         "material_cost": round(mat_cost[c]),
                         "profit": round(profit)})
    schedule.sort(key=lambda s: -s["profit"])
    res.best_schedule = schedule[:top_n]
    res.note = "基于近 72h 逐小时价格的日内规律；样本少时仅供参考"
    return res


def analyze_from_recipe(
    target_name: str,
    recipe: dict[str, Any],
    quotes: dict[str, Any],
    fee_rate: float = 0.13,
    catalog: dict[str, int] | None = None,
) -> WindowAnalysis:
    """用本地配方 + 行情快照做窗口分析（自动找 item_id / 不可交易材料用快照价兜底）."""
    client = zx.get_client()
    catalog = catalog or {}

    def _item_id(name: str) -> int | None:
        if name in catalog:
            return catalog[name]
        try:
            return int(client.find_item(name)["id"])
        except Exception:  # noqa: BLE001
            return None

    try:
        target_id = _item_id(target_name)
    except Exception:  # noqa: BLE001
        target_id = None
    mats: list[dict[str, Any]] = []
    for m in recipe.get("materials") or []:
        name = str(m.get("name") or "")
        q = quotes.get(name)
        unit = getattr(q, "price", 0) if q is not None else (m.get("unit_price_estimate") or 0)
        iid = _item_id(name)
        tradable = bool(iid) and bool(unit)
        mats.append({"name": name, "qty": m.get("qty") or 1, "item_id": iid if tradable else None,
                     "fixed_unit_price": int(unit or 0), "fixed": not tradable})
    craft_hours = float(recipe.get("craft_seconds") or 0) / 3600.0
    return analyze_target(client, target_name, target_id, mats, craft_hours or 1.0, fee_rate)
