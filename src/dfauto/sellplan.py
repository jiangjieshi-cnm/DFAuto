# -*- coding: utf-8 -*-
"""出售决策器：把「卖什么 / 什么时候卖 / 卖多少 / 挂多少钱」抽成可测的纯函数.

与 planner（制造与买材料）分开的原因：出售依赖**实时行情**与**库存**，
不适合在离线计划里一次算死。这里只做决策，不碰游戏、不发输入。

两类规则（config.sell_plan.targets）：

* ``daily_window``：每天最多卖一次，且只在 zxfps 72h 逐小时价的「高价时段」卖。
  每天到了窗口 → 全部卖出（``qty: 0``）。
* ``price_threshold``：每隔 ``check_interval_minutes`` 查一次价，
  现价 ≥ ``min_unit_price`` 才卖 ``qty`` 个。

状态文件 ``data/sell_state.json`` 记录「上次卖出日期 / 上次检查时间 / 上次结果」，
进程重启后不会重复卖。所有时间用**本地时间**（与玩家作息一致）。
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[2]
STATE_PATH = ROOT / "data" / "sell_state.json"


# ---------------------------------------------------------------- 模型
@dataclass
class SellTarget:
    """一条出售规则."""
    name: str
    mode: str = "daily_window"          # daily_window | price_threshold | manual
    qty: int = 0                        # 0 = 全部卖出
    min_unit_price: int = 0             # price_threshold 的触发价
    check_interval_minutes: int = 0     # 0 = 每天一次
    window_rank: int = 4                # daily_window：当前小时排进前 N 个贵价时段才卖
    undercut_pct: float = 0.0          # 已弃用（挂单价不得低于参考价），仅为配置兼容保留
    max_slots: int = 0                  # 0 = 不限制

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name, "mode": self.mode, "qty": self.qty,
            "min_unit_price": self.min_unit_price,
            "check_interval_minutes": self.check_interval_minutes,
            "window_rank": self.window_rank, "undercut_pct": self.undercut_pct,
        }


@dataclass
class SellDecision:
    """一条规则的执行结论."""
    name: str
    action: str                         # sell | wait | skip
    qty: int = 0                        # 0 = 全部
    unit_price: int = 0
    reason: str = ""
    data: dict[str, Any] = field(default_factory=dict)

    @property
    def should_sell(self) -> bool:
        return self.action == "sell"

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "action": self.action, "qty": self.qty,
                "unit_price": self.unit_price, "reason": self.reason,
                "data": dict(self.data)}


# ---------------------------------------------------------------- 配置
def load_targets(cfg: dict | None) -> list[SellTarget]:
    """从 ``cfg.sell_plan.targets`` 读取规则；缺省返回空表（等于不卖）。"""
    raw = ((cfg or {}).get("sell_plan") or {}).get("targets") or []
    out: list[SellTarget] = []
    for it in raw:
        if not isinstance(it, dict):
            continue
        name = str(it.get("name") or "").strip()
        if not name:
            continue
        out.append(SellTarget(
            name=name,
            mode=str(it.get("mode") or "daily_window").strip().lower(),
            qty=int(it.get("qty") or 0),
            min_unit_price=int(it.get("min_unit_price") or 0),
            check_interval_minutes=int(it.get("check_interval_minutes") or 0),
            window_rank=int(it.get("window_rank") or 4),
            undercut_pct=float(it.get("undercut_pct", 0.0) or 0.0),
            max_slots=int(it.get("max_slots") or 0),
        ))
    return out


def enabled(cfg: dict | None) -> bool:
    return bool(((cfg or {}).get("sell_plan") or {}).get("enabled"))


# ---------------------------------------------------------------- 状态
def load_state(path: Path | str | None = None) -> dict[str, Any]:
    p = Path(path) if path else STATE_PATH
    if not p.exists():
        return {"items": {}}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(d, dict):
            return {"items": {}}
        d.setdefault("items", {})
        return d
    except Exception:  # noqa: BLE001
        return {"items": {}}


def save_state(state: dict[str, Any], path: Path | str | None = None) -> Path:
    p = Path(path) if path else STATE_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def _item_state(state: dict[str, Any], name: str) -> dict[str, Any]:
    items = state.setdefault("items", {})
    return items.setdefault(name, {})


def mark_sold(state: dict[str, Any], name: str, *, qty: int, unit_price: int,
              now: float | None = None, ok: bool = True,
              note: str = "") -> dict[str, Any]:
    """记录一次出售结果（成功才计日期，失败只记错误，避免当天被吞掉）。"""
    st = _item_state(state, name)
    ts = float(now if now is not None else time.time())
    st["last_attempt_ts"] = ts
    st["last_attempt_date"] = date_str(ts)
    st["last_ok"] = bool(ok)
    st["last_note"] = note
    if ok:
        st["last_sold_ts"] = ts
        st["last_sold_date"] = date_str(ts)
        st["last_qty"] = int(qty)
        st["last_price"] = int(unit_price)
        st["sold_total"] = int(st.get("sold_total") or 0) + max(0, int(qty))
    return st


def mark_checked(state: dict[str, Any], name: str, *, now: float | None = None,
                 price: int | None = None, note: str = "") -> dict[str, Any]:
    st = _item_state(state, name)
    ts = float(now if now is not None else time.time())
    st["last_check_ts"] = ts
    st["last_check_price"] = int(price) if price is not None else st.get("last_check_price")
    if note:
        st["last_check_note"] = note
    return st


def mark_no_stock(state: dict[str, Any], name: str, *, now: float | None = None,
                  ttl_minutes: int = 30) -> dict[str, Any]:
    """记录「这次去卖但仓库里没有该物品」，冷却 TTL 分钟后再试.

    实机意义：仓库没货时 `market_sell` 只能返回 not_found，但那一趟已经把角色
    送进交易行、滚了一遍网格。防弹衣这类「确实没有」的标的每 10 分钟白跑一次
    既慢又容易点错，所以用负缓存压住（有货时 TTL 到期自然会重查）。
    """
    st = _item_state(state, name)
    ts = float(now if now is not None else time.time())
    ttl = max(0, int(ttl_minutes or 0)) * 60
    st["no_stock_ts"] = ts
    st["no_stock_until_ts"] = ts + ttl if ttl else ts
    return st


def clear_no_stock(state: dict[str, Any], name: str) -> dict[str, Any]:
    """上架成功后清掉负缓存（有货了就别再挡着）."""
    st = _item_state(state, name)
    st.pop("no_stock_until_ts", None)
    st.pop("no_stock_ts", None)
    return st


def date_str(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))


# ---------------------------------------------------------------- 窗口
def hourly_prices(hourly: Iterable[Any] | None) -> list[float | None]:
    """把 windows 分析里的逐小时序列规整成 24 长的价格表.

    兼容三种输入：
      * ``[{"hour": 0, "output_price": 399140}, ...]``（planner 的 window data.hours）
      * ``[399140, 398742, ...]``（裸价格序列，长度 24）
      * ``{"values": [...], "labels": [...]}``（zxfps 原始返回）
    """
    if not hourly:
        return [None] * 24
    if isinstance(hourly, dict):
        hourly = hourly.get("values") or []
    out: list[float | None] = [None] * 24
    for i, it in enumerate(list(hourly)[:24]):
        if isinstance(it, dict):
            h = it.get("hour")
            v = it.get("output_price", it.get("price"))
            if h is None:
                h = i
            try:
                h = int(h) % 24
                val = float(v) if v is not None else None
            except (TypeError, ValueError):
                continue
            out[h] = val
        else:
            try:
                out[i] = float(it) if it is not None else None
            except (TypeError, ValueError):
                pass
    return out


def best_hours(hours: list[float | None], top_n: int = 4) -> list[int]:
    """价格最高的 top_n 个小时（只保留有数据的）。"""
    pairs = [(h, v) for h, v in enumerate(hours) if v is not None]
    pairs.sort(key=lambda p: -p[1])
    return sorted(h for h, _ in pairs[:max(1, top_n)])


def _next_window_hour(hours: list[float | None], top_n: int, now_hour: int) -> int | None:
    want = best_hours(hours, top_n)
    if not want:
        return None
    for d in range(1, 25):
        h = (now_hour + d) % 24
        if h in want:
            return h
    return None


def suggest_price(ref_price: int, undercut_pct: float = 0.0) -> int:
    """建议挂单价 = **参考价**（规则：不低于参考价）.

    2026-11-18 调整：以前按 ``ref × (1 - undercut_pct)`` 下浮抢前排，实机证明
    低于参考价的挂单会被游戏打回「最低允许价」（184,000 → 8,406，以白菜价成交，
    少收 15 万）。现在一律按参考价挂，``undercut_pct`` 仅为配置兼容保留、不生效。
    真正的价格带（参考价 ~ +5%）在 ``flows.market_sell_prepare`` 里统一 clamp。
    """
    p = int(ref_price or 0)
    return p if p > 0 else 0


# ---------------------------------------------------------------- 决策
def decide_one(
    target: SellTarget,
    *,
    quote_price: int | None,
    hours: list[float | None] | None = None,
    state: dict[str, Any] | None = None,
    now: float | None = None,
    inventory_qty: int | None = None,
) -> SellDecision:
    """单条规则决策。只读，不改 state（调用方拿到结果后再 mark_*）。"""
    ts = float(now if now is not None else time.time())
    tm = time.localtime(ts)
    today = date_str(ts)
    st = ((state or {}).get("items") or {}).get(target.name) or {}
    price = int(quote_price or 0)

    base: dict[str, Any] = {"mode": target.mode, "now": time.strftime("%H:%M", tm),
                            "today": today, "quote_price": price}
    if inventory_qty is not None:
        base["inventory_qty"] = int(inventory_qty)

    # 库存不足：无论哪种规则都不卖
    if inventory_qty is not None and inventory_qty <= 0:
        return SellDecision(target.name, "skip", 0, 0, "仓库无该物品", base)

    # 负缓存：上次去卖时仓库里找不到，冷却期内不再白跑一趟交易行
    until = float(st.get("no_stock_until_ts") or 0)
    if until > ts:
        left = max(1, int((until - ts) / 60) + 1)
        base["no_stock_until"] = until
        return SellDecision(target.name, "skip", 0, 0,
                            f"仓库暂无该物品（上次上架未找到，约 {left} 分钟后重查）", base)

    if target.mode == "daily_window":
        if st.get("last_sold_date") == today:
            last_qty = st.get("last_qty")
            last_price = st.get("last_price")
            detail = (f"上次 {last_qty} 个 @ {int(last_price):,}"
                      if last_qty and last_price else "上次结果未记录")
            return SellDecision(target.name, "skip", 0, 0,
                                f"今日已卖过（{detail}）", base)
        hrs = hourly_prices(hours)
        want = best_hours(hrs, target.window_rank)
        base["best_hours"] = want
        if not want:
            # 拿不到逐小时数据时**不猜**：没有窗口依据就不挂单（宁可晚卖，不砸价）
            return SellDecision(target.name, "wait", 0, 0,
                                "无 72h 分时数据，暂不挂单（等窗口数据可用）", base)
        if tm.tm_hour not in want:
            nxt = _next_window_hour(hrs, target.window_rank, tm.tm_hour)
            return SellDecision(target.name, "wait", 0, 0,
                                f"当前 {tm.tm_hour:02d}:00 不在高价时段 {want}，"
                                f"等到 {nxt:02d}:00" if nxt is not None else
                                f"当前 {tm.tm_hour:02d}:00 不在高价时段 {want}",
                                base)
        if price <= 0:
            return SellDecision(target.name, "wait", 0, 0, "行情价不可读，暂不挂单", base)
        qty = target.qty if target.qty > 0 else 0
        return SellDecision(target.name, "sell", qty,
                            suggest_price(price, target.undercut_pct),
                            f"处于高价时段 {want}，当日一次全部卖出", base)

    if target.mode == "price_threshold":
        gap = int(target.check_interval_minutes or 0) * 60
        last = float(st.get("last_check_ts") or 0)
        base["last_check_ts"] = last
        if gap > 0 and last and (ts - last) < gap:
            left = int((gap - (ts - last)) / 60) + 1
            return SellDecision(target.name, "skip", 0, 0,
                                f"距上次检查不足 {gap // 60} 分钟（约 {left} 分钟后复查）", base)
        if price <= 0:
            return SellDecision(target.name, "wait", 0, 0, "行情价不可读，等待下次检查", base)
        need = int(target.min_unit_price or 0)
        base["min_unit_price"] = need
        if need and price < need:
            return SellDecision(target.name, "wait", 0, 0,
                                f"现价 {price:,} 未达触发价 {need:,}", base)
        qty = target.qty if target.qty > 0 else 0
        return SellDecision(target.name, "sell", qty,
                            suggest_price(price, target.undercut_pct),
                            f"现价 {price:,} ≥ 触发价 {need:,}，卖出 "
                            f"{'全部' if qty == 0 else qty} 个", base)

    return SellDecision(target.name, "skip", 0, 0,
                        f"未知模式 {target.mode!r}（只支持 daily_window / price_threshold）", base)


def plan_sells(
    cfg: dict | None,
    quotes: dict[str, Any] | None,
    *,
    hours_map: dict[str, Any] | None = None,
    state: dict[str, Any] | None = None,
    now: float | None = None,
    inventory: dict[str, int] | None = None,
) -> list[SellDecision]:
    """对所有规则做一次决策（顺序与配置一致）。"""
    targets = load_targets(cfg)
    if not targets:
        return []
    quotes = quotes or {}
    hours_map = hours_map or {}
    inventory = inventory or {}
    out: list[SellDecision] = []
    for t in targets:
        q = quotes.get(t.name)
        price = None
        if q is not None:
            price = getattr(q, "price", None)
            if price is None and isinstance(q, dict):
                price = q.get("price")
        out.append(decide_one(
            t, quote_price=int(price) if price is not None else None,
            hours=hours_map.get(t.name), state=state, now=now,
            inventory_qty=inventory.get(t.name),
        ))
    return out


def summary(decisions: Iterable[SellDecision]) -> str:
    """一行摘要，给日志/GUI 用。"""
    parts = []
    for d in decisions:
        tag = {"sell": "卖出", "wait": "等待", "skip": "跳过"}.get(d.action, d.action)
        qty = "全部" if d.qty == 0 else d.qty
        parts.append(f"{d.name}:{tag}"
                     + (f"×{qty}@{d.unit_price:,}" if d.action == "sell" else f"（{d.reason}）"))
    return " | ".join(parts)
