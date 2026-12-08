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
_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")


def _hour_of(label: str) -> int | None:
    m = _HOUR_RE.search(str(label))
    if not m:
        return None
    h = int(m.group(1))
    return h if 0 <= h <= 23 else None


def _date_of(label: str) -> str:
    m = _DATE_RE.search(str(label))
    return m.group(1) if m else ""


def dynamic_price_cap(labels: list, values: list, *,
                      min_days: int = 2) -> tuple[int | None, dict]:
    """自定义决策层的动态买入价格上限（用户 2026-11-22 定义）.

    算法：
      1. 把 72h 逐小时序列按**日期**分组（labels 形如 ``2026-11-19 03时``）；
      2. 每天找价格最低的那个小时 T；
      3. 取 T-1 与 T+1 两个小时的价格 a、b，均值 ``c_i = (a+b)/2``
         （跨天边界取该天有效相邻点；若只有一侧则取该侧，仍不足则用 T 自身）；
      4. 价格上限 = 各天 ``c_i`` 的均值（3 天即 c1/c2/c3 平均）。

    与旧的"静态 material_price_caps"不同：这个上限随行情低谷自动移动，
    用于自定义决策层生成的买入任务闸门。低价格窗口判定逻辑不变
    （仍走 :func:`material_buy_windows` / planner.windows）。

    返回 ``(cap or None, detail)``；数据不足（有效天数 < min_days）返回
    ``(None, detail)``，调用方应回退到静态上限或拒绝买入（不猜测）。
    """
    import statistics
    detail: dict[str, Any] = {"days": {}, "cap": None, "note": ""}
    by_day: dict[str, list[tuple[int, float]]] = {}
    for lab, val in zip(labels or [], values or []):
        day = _date_of(str(lab))
        hour = _hour_of(str(lab))
        if not day or hour is None:
            continue
        try:
            price = float(val)
        except (TypeError, ValueError):
            continue
        if price <= 0:
            continue
        by_day.setdefault(day, []).append((hour, price))

    c_list: list[float] = []
    for day in sorted(by_day):
        pts = sorted(by_day[day])
        if not pts:
            continue
        # 同一天同一小时若重复，取均值压成一个点
        hour_price: dict[int, list[float]] = {}
        for h, p in pts:
            hour_price.setdefault(h, []).append(p)
        series = [(h, sum(v) / len(v)) for h, v in sorted(hour_price.items())]
        ti = min(range(len(series)), key=lambda i: series[i][1])
        t_hour, t_price = series[ti]
        # T-1 / T+1：优先按小时相邻（缺该小时则用序列相邻点）
        lo = series[ti - 1][1] if ti > 0 else t_price
        hi = series[ti + 1][1] if ti < len(series) - 1 else t_price
        # 严格"前后一小时"：若存在 T-1/T+1 整点则用之，否则退化为序列相邻
        hp = dict(series)
        a = hp.get(t_hour - 1, lo)
        b = hp.get(t_hour + 1, hi)
        c_i = (a + b) / 2
        c_list.append(c_i)
        detail["days"][day] = {"lowest_hour": t_hour, "lowest_price": round(t_price, 2),
                               "a": round(a, 2), "b": round(b, 2), "c": round(c_i, 2)}

    if len(c_list) < min_days:
        detail["note"] = f"有效天数 {len(c_list)} < {min_days}，不足以算动态上限"
        return None, detail
    cap = int(round(sum(c_list) / len(c_list)))
    detail["cap"] = cap
    # 价格带分布（2026-12-03）：给 custom_exec 的「自动放宽」用，避免再拉一次行情。
    # p90 = 90% 的成交时段都不高于它；配合 15% 封顶既放得开又拦得住尖峰
    # （高出力粉碎钳 72h 冲到 46,543（P50 34,888），按价格带顶定上限会长期买贵）。
    all_prices = [p for pts in by_day.values() for _h, p in pts]
    if all_prices:
        detail["low"] = round(min(all_prices), 2)
        detail["high"] = round(max(all_prices), 2)
        detail["p50"] = round(statistics.median(all_prices), 2)
        detail["p90"] = round(_percentile(all_prices, 0.90), 2)
    return cap, detail


def _percentile(values: list[float], q: float) -> float:
    """线性插值分位数（q∈[0,1]），不引 numpy."""
    vals = sorted(float(v) for v in values if v is not None)
    if not vals:
        return 0.0
    if len(vals) == 1:
        return vals[0]
    k = (len(vals) - 1) * max(0.0, min(1.0, float(q)))
    lo = int(k)
    hi = min(lo + 1, len(vals) - 1)
    return vals[lo] + (vals[hi] - vals[lo]) * (k - lo)


def dynamic_price_cap_for(name: str, client: zx.ZxfpsClient | None = None,
                          min_days: int = 2) -> tuple[int | None, dict]:
    """按物品名拉 72h 逐小时价并算动态上限；不可交易/数据不足返回 (None, detail)."""
    client = client or zx.get_client()
    try:
        item_id = int(client.find_item(name)["id"])
    except Exception as exc:  # noqa: BLE001
        return None, {"note": f"找不到物品 {name}: {type(exc).__name__}"}
    r = client.fetch_price_history(item_id, kind="72h")
    if not r.get("available"):
        return None, {"note": "无逐小时价格数据（可能不可交易）"}
    return dynamic_price_cap(r.get("labels") or [], r.get("values") or [],
                             min_days=min_days)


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


def material_buy_windows(client: "zx.ZxfpsClient", names: list[str],
                         top_n: int = 4) -> dict[str, dict[str, Any]]:
    """分析材料「低价买入窗口」：近 72h 逐小时均价的便宜时段.

    返回 ``{材料名: {available, item_id, samples, median, min, max,
    cheapest_hours, save_pct, hours}}``。``cheapest_hours`` 是按时钟小时
    （0-23）给出的最便宜 top_n 个时段，用于报告择时；不做硬拦截。
    """
    out: dict[str, dict[str, Any]] = {}
    for name in names:
        item_id: int | None = None
        try:
            item_id = int(client.find_item(name)["id"])
        except Exception:  # noqa: BLE001
            item_id = None
        prof, samples = hourly_profile(client, item_id)
        vals = [(h, float(v)) for h, v in enumerate(prof) if v is not None]
        if not vals:
            out[name] = {"available": False, "item_id": item_id, "samples": samples,
                         "note": "无逐小时价格数据"}
            continue
        prices = sorted(v for _, v in vals)
        median = prices[len(prices) // 2]
        cheapest = sorted(vals, key=lambda hv: hv[1])[:max(1, top_n)]
        out[name] = {
            "available": True,
            "item_id": item_id,
            "samples": samples,
            "median": median,
            "min": prices[0],
            "max": prices[-1],
            "cheapest_hours": [h for h, _ in cheapest],
            "save_pct": ((median - prices[0]) / median) if median else 0.0,
            "hours": {str(h): round(v, 2) for h, v in vals},
        }
    return out


def daily_craft_window(name: str, craft_hours: float, *,
                       client: "zx.ZxfpsClient | None" = None,
                       fee_rate: float = 0.13, top_n: int = 3) -> dict[str, Any]:
    """成品的「最佳开工窗口」：若现在开工，成品将在 (now+dur)%24 时完工上架.

    与 planner 的每日窗口同一口径（近 72h 逐小时均价）：只按成品售价排序，
    不扣材料成本——自定义层里材料多为已持有，窗口只决定"何时开工最划算"。

    返回 ``{available, target, craft_hours, best_start_hours, best_sell_hours,
    in_window, next_start_in_hours, cur_hour, note}``。``in_window`` 供执行层
    决定是否延后（advise 只记录 / enforce 真延后）。
    """
    import datetime as _dt

    client = client or zx.get_client()
    out: dict[str, Any] = {"available": False, "target": name,
                           "craft_hours": craft_hours, "best_start_hours": [],
                           "best_sell_hours": [], "in_window": True,
                           "next_start_in_hours": 0, "cur_hour": None, "note": ""}
    item_id: int | None = None
    # 行情库里的品名不带「（全新）」等状态后缀，逐个变体尝试解析
    variants = [name]
    for suf in ("（全新）", "(全新)", "（二手）", "(二手)"):
        if suf in name:
            variants.append(name.replace(suf, ""))
    last_err = ""
    for cand in variants:
        try:
            item_id = int(client.find_item(cand)["id"])
            break
        except Exception as exc:  # noqa: BLE001
            last_err = f"找不到物品 {cand}: {type(exc).__name__}"
    if item_id is None:
        out["note"] = last_err or f"找不到物品 {name}"
        return out
    prof, samples = hourly_profile(client, item_id)
    if all(v is None for v in prof):
        out["note"] = "无逐小时价格数据（可能不可交易）"
        return out

    dur = int(round(float(craft_hours) / 3600)) if craft_hours > 100 else int(round(craft_hours))
    dur = max(0, dur)
    scored: list[tuple[int, int, float]] = []
    for c in range(24):
        if prof[c] is None:
            continue
        sell_h = (c + dur) % 24
        out_price = prof[sell_h]
        if out_price is None:
            continue
        scored.append((c, sell_h, float(out_price) * (1 - fee_rate)))
    if not scored:
        out["note"] = "成品曲线无有效整点"
        return out
    scored.sort(key=lambda t: -t[2])
    top = scored[:max(1, top_n)]
    best_starts = sorted(t[0] for t in top)
    best_sells = sorted(t[1] for t in top)
    cur_hour = _dt.datetime.now().hour
    in_window = cur_hour in best_starts
    if in_window:
        nxt = 0
    else:
        nxt = min((h - cur_hour) % 24 for h in best_starts) if best_starts else 0
    out.update({"available": True, "item_id": item_id, "samples": samples,
                "best_start_hours": best_starts, "best_sell_hours": best_sells,
                "in_window": in_window, "next_start_in_hours": nxt,
                "cur_hour": cur_hour,
                "hours": {str(h): round(v, 2) for h, v in enumerate(prof) if v is not None},
                "note": "基于近 72h 逐小时均价；开工→(开工+耗时)完工上架"})
    return out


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
