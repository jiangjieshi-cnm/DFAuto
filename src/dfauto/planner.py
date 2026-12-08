# -*- coding: utf-8 -*-
"""特勤处制造经济模型与生产计划器.

核心公式（与 docs/ARCH.md 一致）::

    material_cost = Σ(qty × 单价)          # 材料可兑换时取 min(直接买价, 兑换成本)
    兑换成本/个    = Σ(兑换材料单价 × 数量) / 兑换产出数量
    售价(单价)     = 输出行情单价 × sell_discount
    毛收入         = 售价 × output_qty
    手续费         = 毛收入 × fee_rate
    利润           = 毛收入 − 手续费 − 材料成本
    小时利润       = 利润 / (craft_seconds / 3600)

    trend_score ∈ [0,1]  有历史：0.55×(1−30日分位) + 0.30×7日斜率分 + 0.15×(1−波动惩罚)
                          无历史：用 zxfps change_7d/30d 折算；再缺则中性 0.5
    score = 0.55×norm(小时利润) + 0.35×trend_score + 0.10×confidence
    priority_items 命中者 score ×= priority_boost，并强制置顶（报告中说明它是否真的最赚）

对外接口::

    build_plan(quotes, store=None, cfg=None, recipes=None, exchanges=None) -> Plan
    generate_plan(cfg=None, quotes=None, store=None, save=False) -> Plan   # 自动拉行情
    save_plan(plan) -> (data/plan.json, data/plan_report.md)
    python -m dfauto.planner          # 拉行情 → 存库 → 生成计划 → 打印摘要

安全：本模块只做只读行情计算，不操作游戏进程、不发送键鼠。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from . import config as dfconfig
from .market import PriceStore, Trend
from .market.sources import (
    MarketUnavailable,
    load_quotes_json,
    lookup_item_ex,
    make_index,
    norm_name,
)
from .market import zxfps_client as zx
from .models import CraftOption, ItemQuote, Material, MaterialNeed, Plan

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
FACILITIES = ["workbench", "pharmacy", "armory", "tech"]
FACILITY_CN = {"workbench": "工作台", "pharmacy": "制药台", "armory": "防具台", "tech": "技术中心"}
FACILITY_ALIASES = {
    "工作台": "workbench", "workbench": "workbench",
    "制药台": "pharmacy", "pharmacy": "pharmacy",
    "防具台": "armory", "装甲台": "armory", "armory": "armory",
    "技术中心": "tech", "tech": "tech",
}
CONFIDENCE_SCORE = {"high": 1.0, "medium": 0.72, "low": 0.45}

# 兑换表缺失时的最小内置表（source="builtin"）。实际优先用 data/exchanges.json。
BUILTIN_EXCHANGES: list[dict[str, Any]] = [
    {
        "output": "高级燃料", "output_qty": 2,
        "materials": [{"name": "盒装挂耳咖啡", "qty": 1}, {"name": "海盗弯刀", "qty": 1}],
        "department": "军需处（内置兜底表）", "limit": "未确认",
        "source": "builtin", "confidence": "low",
        "usage": "工作台 5 级弹关键材料（.300 BLK TTV 等）",
    },
    {
        "output": "中级子弹生产零件", "output_qty": 2,
        "materials": [{"name": "E型滤毒罐", "qty": 1}, {"name": "机械破障锤", "qty": 1}],
        "department": "军需处（内置兜底表）", "limit": "未确认",
        "source": "builtin", "confidence": "low",
        "usage": "工作台 4 级弹材料",
    },
]

PRIORITY_OUTPUT = ".300 BLK TTV"          # 报告里必须有明确结论的标的


# ---------------------------------------------------------------------------
# 配置 / 配方 / 兑换表加载
# ---------------------------------------------------------------------------
def _load_cfg(cfg: dict | None) -> dict:
    return cfg if cfg is not None else dfconfig.load()


def _cfg_planner(cfg: dict | None) -> dict[str, Any]:
    cfg = cfg or {}
    p = dict((cfg.get("planner") or {}))
    defaults = {
        "priority_items": [".300 BLK TTV", ".300BLK TTV", ".300 BLK"],
        "priority_boost": 1.35,
        "min_profit_per_hour": 3000,
        "max_candidates": 60,
        # 实测结论（2026-11-20）：工作台/制药台/防具台都只有 **1 个**生产槽，
        # 旧配置里的「第二生产槽」在游戏里不存在（每次第二轮都被判
        # 「设施正在制造中」）。这里默认全部 1 槽，不再保留第二槽概念。
        "facility_slots": {"workbench": 1, "pharmacy": 1, "armory": 1, "tech": 1},
        "facility_levels": {"workbench": 3, "pharmacy": 3, "armory": 3, "tech": 3},
        "target_margin": 0.25,
        # 永久停用的设施（技术中心：配方未解锁，整夜空转 + 白买材料）
        "disabled_facilities": [],
        # 设施锁：{pharmacy: 战地医疗箱, armory: 精英防弹背心} = 该设施只做这一种，
        # 不做其它候选。精英防弹背心为实测最稳定防具，默认制造。
        "facility_locks": {"pharmacy": "战地医疗箱", "armory": "精英防弹背心"},
        # 锁定标的单批利润底线（低于此值宁可不排产，避免亏钱开工）
        "min_batch_profit": 0,
        # 手工设定的材料可接受最高单价（覆盖按目标利润率推导的上限）
        "material_price_caps": {},
        # 需要分析「低价买入窗口」的材料（用 zxfps 近 72h 逐小时价，仅提示不拦单）
        "material_window_targets": [],
    }
    for k, v in defaults.items():
        if k not in p:
            p[k] = v
    return p


def _cfg_market(cfg: dict | None) -> dict[str, Any]:
    cfg = cfg or {}
    m = dict((cfg.get("market") or {}))
    m.setdefault("sell_discount", 0.98)
    m.setdefault("fee_rate", 0.13)
    return m


def _norm_facility(value: Any) -> str:
    s = str(value or "").strip()
    return FACILITY_ALIASES.get(s.lower(), FACILITY_ALIASES.get(s, s.lower()))


def _cfg_disabled(pcfg: dict[str, Any]) -> set[str]:
    """停用设施集合（``["tech"]`` 或 ``["技术中心"]`` 都认）。"""
    return {_norm_facility(x) for x in (pcfg.get("disabled_facilities") or [])
            if str(x).strip()}


def _cfg_locks(pcfg: dict[str, Any]) -> dict[str, str]:
    """设施锁 → ``{设施 key: 规范产物名}``；值为空/设施非法时忽略。"""
    out: dict[str, str] = {}
    for fac, output in (pcfg.get("facility_locks") or {}).items():
        f = _norm_facility(fac)
        name = norm_name(str(output or ""))
        if f and name:
            out[f] = name
    return out


def _cfg_price_caps(pcfg: dict[str, Any]) -> dict[str, int]:
    """材料手工价格上限 → ``{规范材料名: 最高单价}``；非正数忽略。"""
    out: dict[str, int] = {}
    for name, cap in (pcfg.get("material_price_caps") or {}).items():
        try:
            value = int(cap)
        except (TypeError, ValueError):
            continue
        key = norm_name(str(name))
        if key and value > 0:
            out[key] = value
    return out


# ---- 超价暂缓冷却（data/price_cap_cooldown.json）----
# 材料因超上限被拒后记时间戳；冷却期内即使回落也不买，避免临界抖动反复下单。
_CAP_COOLDOWN_FILE = "price_cap_cooldown.json"


def _load_cap_cooldown() -> dict[str, float]:
    p = dfconfig.DATA / _CAP_COOLDOWN_FILE
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        return {str(k): float(v) for k, v in (raw or {}).items()
                if isinstance(v, (int, float))}
    except Exception:
        return {}


def _save_cap_cooldown(state: dict[str, float]) -> None:
    try:
        p = dfconfig.DATA / _CAP_COOLDOWN_FILE
        p.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass  # 冷却状态是优化项，写失败不影响主流程


def _cooldown_remaining(key: str, state: dict[str, float], minutes: float,
                        now: float | None = None) -> float:
    """返回该材料冷却剩余分钟（≤0 表示不在冷却）。"""
    if minutes <= 0:
        return 0.0
    ts = state.get(key)
    if ts is None:
        return 0.0
    now = time.time() if now is None else now
    return max(0.0, minutes - (now - ts) / 60.0)


def _conf(recipe: dict[str, Any]) -> float:
    c = recipe.get("confidence")
    if isinstance(c, (int, float)):
        return float(c)
    return CONFIDENCE_SCORE.get(str(c or "").strip().lower(), 0.7)


def _norm_recipe(raw: dict[str, Any], origin: str) -> dict[str, Any]:
    """把 recipes.json / recipes_oss.json 两种字段统一成内部结构。"""
    mats: list[dict[str, Any]] = []
    for m in raw.get("materials") or []:
        if not isinstance(m, dict):
            continue
        price = m.get("unit_price")
        if price is None:
            price = m.get("unit_price_estimate")
        mats.append({
            "name": str(m.get("name") or "").strip(),
            "qty": int(m.get("qty") or m.get("required_count") or 1),
            "unit_price": int(price or 0),
            "exchange_only": bool(m.get("exchange_only") or False),
        })
    craft_seconds = raw.get("craft_seconds")
    if not craft_seconds:
        hours = raw.get("period_hours") or 0
        craft_seconds = int(float(hours) * 3600) if hours else 0
    sell_hint = raw.get("sell_price_hint") or 0
    notes = raw.get("notes")
    return {
        "facility": _norm_facility(raw.get("facility")),
        "output": norm_name(raw.get("output") or raw.get("output_name") or ""),
        "output_qty": int(raw.get("output_qty") or raw.get("per_count") or 1),
        "materials": mats,
        "craft_seconds": int(craft_seconds or 0),
        "required_level": int(raw.get("required_level") or raw.get("level")
                              or raw.get("facility_level") or 0),
        "sell_price_hint": int(sell_hint or 0),
        "confidence": _conf(raw),
        "notes": notes if isinstance(notes, str) else "",
        "origin": origin,
    }


def _mat_signature(recipe: dict[str, Any]) -> tuple:
    return tuple(sorted((norm_name(m["name"]), m["qty"]) for m in recipe.get("materials") or []))


def load_recipes(path: str | Path | None = None,
                 oss_path: str | Path | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """读取配方并归一化。

    规则：``data/recipes_oss.json``（moligod 游戏快照，232 条）为底；
    ``data/recipes.json``（人工整理 63 条）用于补充快照里没有的配方；
    两者对同一 (设施, 产物) 冲突时以游戏快照为准，并在 meta["conflicts"] 中记录。
    """
    data_dir = dfconfig.DATA
    p_cur = Path(path) if path else data_dir / "recipes.json"
    p_oss = Path(oss_path) if oss_path else data_dir / "recipes_oss.json"
    meta: dict[str, Any] = {"origins": {}, "conflicts": [], "supplemented": 0,
                            "files": [str(p_cur), str(p_oss)]}
    recipes: dict[tuple[str, str], dict[str, Any]] = {}

    def _feed(p: Path, origin: str, *, prefer: bool) -> None:
        if not p.exists():
            return
        try:
            payload = json.loads(p.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"配方文件解析失败 {p}: {exc!r}") from exc
        rows = payload.get("recipes") if isinstance(payload, dict) else payload
        total = 0
        added = 0
        for raw in rows or []:
            if not isinstance(raw, dict):
                continue
            r = _norm_recipe(raw, origin)
            if not r["output"] or not r["facility"] or not r["materials"]:
                continue
            total += 1
            key = (r["facility"], norm_name(r["output"]))
            if key not in recipes:
                recipes[key] = r
                added += 1
                continue
            base = recipes[key]
            if _mat_signature(base) != _mat_signature(r):
                meta["conflicts"].append({
                    "facility": base["facility"],
                    "output": base["output"],
                    "oss_materials": [(m["name"], m["qty"]) for m in base["materials"]],
                    "curated_materials": [(m["name"], m["qty"]) for m in r["materials"]],
                })
                if prefer:
                    recipes[key] = r
        meta["origins"][origin] = total

    # recipes_oss（moligod 游戏快照，含 formula_id）为底；recipes.json 只补充快照没有的配方。
    # 同 (设施, 产物) 冲突时保留游戏快照（见 meta["conflicts"]，报告里会列出）。
    _feed(p_oss, "oss", prefer=False)
    _feed(p_cur, "curated", prefer=False)
    if not meta["origins"].get("oss") and not meta["origins"].get("curated"):
        raise RuntimeError(f"配方数据缺失: {p_cur} / {p_oss} 都不存在或为空")
    meta["supplemented"] = len(recipes) - meta["origins"].get("oss", 0)
    ordered = sorted(recipes.values(),
                     key=lambda r: (FACILITIES.index(r["facility"])
                                    if r["facility"] in FACILITIES else 99, r["output"]))
    return ordered, meta


def load_exchanges(path: str | Path | None = None) -> tuple[dict[str, dict[str, Any]], str]:
    """读取兑换表 → ``{规范产物名: 兑换定义}``；文件缺失时用内置最小表。"""
    p = Path(path) if path else dfconfig.DATA / "exchanges.json"
    raw_rows: list[dict[str, Any]] = []
    source = "builtin"
    if p.exists():
        try:
            payload = json.loads(p.read_text(encoding="utf-8"))
            rows = payload.get("items") if isinstance(payload, dict) else payload
            if not rows and isinstance(payload, dict):
                rows = payload.get("exchanges")
            raw_rows = [r for r in (rows or []) if isinstance(r, dict)]
            source = str(p)
        except Exception:  # noqa: BLE001
            raw_rows = []
    if not raw_rows:
        raw_rows = BUILTIN_EXCHANGES
        source = "builtin"

    out: dict[str, dict[str, Any]] = {}
    for row in raw_rows:
        output = str(row.get("output") or "").strip()
        if not output:
            continue
        mats = []
        for m in row.get("materials") or []:
            if not isinstance(m, dict) or not m.get("name"):
                continue
            mats.append({
                "name": str(m["name"]).strip(),
                "qty": int(m.get("qty") or m.get("count") or 1),
                "market_price": int(m.get("market_price") or m.get("unit_price") or 0),
            })
        out[norm_name(output)] = {
            "output": output,
            "output_qty": int(row.get("output_qty") or row.get("per_count") or 1),
            "materials": mats,
            "department": row.get("department") or "",
            "limit": row.get("limit") or "",
            "confidence": row.get("confidence") or "medium",
            "source": row.get("source") or source,
            "usage": row.get("usage") or "",
            "derived_unit_cost": int(row.get("derived_unit_cost") or 0),
        }
    return out, source


# ---------------------------------------------------------------------------
# 单条配方测算
# ---------------------------------------------------------------------------
def _clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, v))


def _trend_score(output: str, quote: ItemQuote | None, store: PriceStore | None) -> tuple[float, str]:
    """保值/低吸分 + 中文解释。有历史用 30 日分位 + 7 日斜率 + 波动惩罚；否则用涨跌兜底。"""
    trend: Trend | None = None
    if store is not None:
        try:
            trend = store.trend(output)
        except Exception:  # noqa: BLE001
            trend = None
    if trend is not None and trend.samples >= 8 and trend.pct_rank_30d is not None:
        span_hours = ((trend.last_ts or 0) - (trend.first_ts or 0)) / 3600.0
        if span_hours >= 12:  # 历史跨度太短时斜率/分位没有统计意义，退回涨跌口径
            rank = trend.pct_rank_30d
            slope = trend.slope_7d or 0.0
            vol = trend.volatility or 0.0
            slope_score = _clamp(0.5 - slope / 12.0)          # 越跌(负斜率)分越高：当前价更便宜
            vol_penalty = _clamp(vol / 25.0)                  # 波动越大越扣分
            score = 0.55 * (1.0 - rank) + 0.30 * slope_score + 0.15 * (1.0 - vol_penalty)
            detail = (f"历史{trend.samples}点/{span_hours:.0f}h：30日分位{rank:.0%}、"
                      f"7日斜率{slope:+.2f}%/天、波动率{vol:.1f}%")
            return _clamp(score), detail
    c7 = quote.change_7d if quote else None
    c30 = quote.change_30d if quote else None
    if c7 is None and c30 is None:
        return 0.5, "无历史/无涨跌数据（中性 0.50）"
    score = 0.5 - (c7 or 0.0) / 80.0 - (c30 or 0.0) / 200.0
    detail = f"无历史，按涨跌折算：7日{c7 if c7 is not None else '缺失'}%、" \
             f"30日{c30 if c30 is not None else '缺失'}%"
    return _clamp(score), detail


def _resolve_material(
    mat: dict[str, Any],
    quotes: dict[str, ItemQuote],
    index: dict[str, ItemQuote],
    exchange_map: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """解析一个材料的实际采用单价：min(直接买价, 兑换成本)，并给出兜底/降级信息。"""
    name = mat["name"]
    qty = int(mat["qty"] or 1)
    quote, how = lookup_item_ex(quotes, name, index)
    direct = quote.price if quote is not None and quote.price > 0 else None
    exch = exchange_map.get(norm_name(name))
    exch_cost: float | None = None
    exch_via: list[str] = []
    exch_live = True
    exch_batches = 0
    if exch and exch.get("materials") and exch.get("output_qty", 0) > 0:
        total = 0
        for ing in exch["materials"]:
            if norm_name(ing["name"]) == norm_name("哈夫币"):
                # 军需处哈夫币直购：1 哈夫币 = 1，属于“确定成本”，不需要行情
                total += int(ing["qty"])
                exch_via.append(f"哈夫币×{ing['qty']:,}")
                continue
            iq, _ihow = lookup_item_ex(quotes, ing["name"], index)
            ip = iq.price if iq is not None and iq.price > 0 else None
            if ip is None:
                ip = ing.get("market_price") or 0
                exch_live = exch_live and False
            if ip <= 0:
                exch_live = False
                continue
            total += int(ip) * int(ing["qty"])
            exch_via.append(f"{ing['name']}×{ing['qty']}")
        if total > 0:
            exch_cost = total / exch["output_qty"]
            exch_batches = int(math.ceil(qty / exch["output_qty"]))
    elif exch and exch.get("derived_unit_cost", 0) > 0:
        # 只有官方参考价/推导成本（如高级子弹生产零件：禁止交易、无兑换材料）
        exch_cost = float(exch["derived_unit_cost"])
        exch_live = False
        exch_via = ["官方参考价（禁止交易，无实时行情）"]
        exch_batches = int(math.ceil(qty / max(1, int(exch.get("output_qty") or 1))))

    candidates: list[tuple[float, str]] = []
    if direct is not None:
        candidates.append((float(direct), "market"))
    if exch_cost is not None:
        candidates.append((float(exch_cost), "exchange"))
    if candidates:
        # 直接买价与兑换成本接近时优先标成兑换（可解释、且兑换材料更可操作）
        candidates.sort(key=lambda x: (round(x[0], 0), 0 if x[1] == "exchange" else 1))
        unit, obtain = candidates[0]
        unit = int(round(unit))
        notes: list[str] = []
        if obtain == "exchange":
            notes.append(f"{name} 走军需处兑换：{' + '.join(exch_via)} → ×{exch['output_qty']}"
                         f"（折合 {unit}/个，需兑 {max(1, exch_batches)} 份）")
            if not exch_live:
                notes.append(f"{name} 兑换材料价格用了兑换表快照兜底（非实时）")
        elif how == "fuzzy":
            notes.append(f"{name} 行情名为「{quote.name}」（模糊匹配）")
        return {
            "name": name, "qty": qty, "unit_price": unit, "obtain": obtain,
            "direct": direct, "exchange_cost": exch_cost, "via": exch_via,
            "live": exch_live, "batches": exch_batches, "notes": notes,
            "matched": how, "quote_source": quote.source if quote else "",
            "missing": False, "exchange": exch,
        }

    # 无任何实时价 → 配方快照 unit_price 兜底
    fallback = int(mat.get("unit_price") or 0)
    if fallback > 0:
        return {
            "name": name, "qty": qty, "unit_price": fallback, "obtain": "estimate",
            "direct": None, "exchange_cost": exch_cost, "via": exch_via,
            "live": False, "batches": exch_batches, "missing": False,
            "notes": [f"{name} 无实时行情，用配方快照价 {fallback} 兜底（置信度降低）"],
            "matched": "estimate", "quote_source": "recipe_snapshot", "exchange": exch,
        }
    return {
        "name": name, "qty": qty, "unit_price": 0, "obtain": "missing",
        "direct": None, "exchange_cost": exch_cost, "via": exch_via,
        "live": False, "batches": exch_batches, "missing": True,
        "notes": [f"{name} 价格缺失（行情与配方均无价）"],
        "matched": "missing", "quote_source": "missing", "exchange": exch,
    }


def _eval_recipe(
    recipe: dict[str, Any],
    quotes: dict[str, ItemQuote],
    index: dict[str, ItemQuote],
    exchange_map: dict[str, dict[str, Any]],
    store: PriceStore | None,
    sell_discount: float,
    fee_rate: float,
    facility_level: int,
    priority_hits: list[str],
    priority_boost: float,
) -> tuple[dict[str, Any] | None, str | None]:
    """测算单条配方；返回 (结果 dict, 过滤原因)。"""
    facility = recipe["facility"]
    output = recipe["output"]
    if recipe["required_level"] > facility_level:
        return None, "等级不足"
    out_qty = int(recipe["output_qty"] or 0)
    craft_seconds = int(recipe["craft_seconds"] or 0)
    if craft_seconds <= 0:
        return None, "耗时缺失"
    if out_qty <= 0:
        return None, "产出数量异常"

    out_quote, how = lookup_item_ex(quotes, output, index)
    market_price = out_quote.price if out_quote is not None and out_quote.price > 0 else 0
    sell_source = out_quote.source if market_price else ""
    sell_note = ""
    if market_price <= 0:
        market_price = int(recipe.get("sell_price_hint") or 0)
        if market_price <= 0:
            return None, "无产物售价"
        sell_source = "recipe_snapshot"
        sell_note = f"产物无实时报价，用配方快照价 {market_price} 兜底"
    sell_price = int(round(market_price * sell_discount))

    confidence = float(recipe.get("confidence") or 0.7)
    notes: list[str] = []
    mat_objs: list[Material] = []
    mat_details: list[dict[str, Any]] = []
    missing_count = 0
    unknown_cost = 0
    total_cost = 0
    for mat in recipe["materials"]:
        d = _resolve_material(mat, quotes, index, exchange_map)
        mat_details.append(d)
        mat_objs.append(Material(name=d["name"], qty=d["qty"],
                                 unit_price=int(d["unit_price"]), obtain=d["obtain"]))
        total_cost += d["qty"] * int(d["unit_price"])
        notes.extend(d["notes"])
        if d["missing"]:
            missing_count += 1
            unknown_cost += d["qty"]
        elif d["obtain"] == "estimate":
            confidence -= 0.15
        elif d["obtain"] == "exchange" and not d["live"]:
            confidence -= 0.08
        elif d["obtain"] == "exchange":
            confidence -= 0.03
        if d["matched"] == "fuzzy":
            confidence -= 0.02
    if sell_source == "recipe_snapshot":
        confidence -= 0.10
        notes.append(sell_note)
    if missing_count:
        confidence -= 0.35
    confidence = _clamp(confidence, 0.05, 1.0)

    gross = int(sell_price) * out_qty
    fee = int(round(gross * fee_rate))
    net = gross - fee
    profit = int(round(net - total_cost))
    profit_per_hour = profit / (craft_seconds / 3600.0)
    if profit <= 0:
        return None, "利润≤0"
    if unknown_cost:
        notes.append("含价格缺失材料，成本被低估，禁止分配生产槽")
    if how == "fuzzy":
        notes.append(f"产物行情名为「{out_quote.name}」（模糊匹配）")

    prio = None
    out_key = norm_name(output).casefold()
    for p in priority_hits:
        if out_key == p or (len(p) >= 6 and out_key.startswith(p)):
            prio = p
            break

    trend_score, trend_detail = _trend_score(output, out_quote, store)
    result = {
        "recipe": recipe,
        "option": CraftOption(
            facility=facility,
            output=output,
            output_qty=out_qty,
            materials=mat_objs,
            craft_seconds=craft_seconds,
            sell_price=sell_price,
            fee_rate=fee_rate,
            profit=profit,
            profit_per_hour=profit_per_hour,
            trend_score=round(trend_score, 4),
            score=0.0,
            confidence=round(confidence, 3),
            notes=notes,
            required_level=int(recipe["required_level"] or 0),
        ),
        "market_price": market_price,
        "sell_price": sell_price,
        "sell_source": sell_source,
        "gross": gross,
        "fee": fee,
        "net": net,
        "profit": profit,
        "profit_per_hour": profit_per_hour,
        "material_cost": int(total_cost),
        "materials": mat_details,
        "missing_count": missing_count,
        "unknown_cost": unknown_cost,
        "trend_detail": trend_detail,
        "priority": prio,
        "craft_hours": round(craft_seconds / 3600.0, 2),
    }
    return result, None


# ---------------------------------------------------------------------------
# 计划构建
# ---------------------------------------------------------------------------
def _fmt(n: float | int | None) -> str:
    if n is None:
        return "缺失"
    return f"{int(round(n)):,}"


def _material_table_row(d: dict[str, Any]) -> str:
    obtain_cn = {"market": "交易行", "exchange": "军需处兑换",
                 "estimate": "快照估算", "missing": "缺失"}.get(d["obtain"], d["obtain"])
    via = ("；".join(d["via"])) if d["via"] else ""
    return f"{d['name']}×{d['qty']}|{_fmt(d['unit_price'])}|{obtain_cn}|{via}"


def _build_buy_list(
    slots: dict[str, list[CraftOption]],
    details: dict[int, dict[str, Any]],
    target_margin: float,
    price_caps: dict[str, int] | None = None,
    skipped_out: list[dict[str, Any]] | None = None,
    cooldown_minutes: float = 0.0,
    cooldown_state: dict[str, float] | None = None,
    cooldown_log: list[str] | None = None,
) -> list[MaterialNeed]:
    """汇总生产槽材料 → 采购清单（含可接受最高单价的可解释算法）。

    ``price_caps``（config ``planner.material_price_caps``）用于手工钉死某些材料的
    可接受最高单价：按目标利润率推导出的上限在薄利标的上会低于现价（实跑证据：
    战地医疗箱按 25% 利润率算出的敷料包上限 47,900 < 现价 48,885，闸门直接拒买），
    因此这类材料改用手工上限，宁可等到降价也不追高。
    """
    caps = price_caps or {}
    skipped: list[dict[str, Any]] = []
    # 齐套检查：某个产物的**交易行买入材料**任一超上限 → 该产物的 market 材料都不买。
    # 只买半批（例如买了听诊器/纯净水却等不到敷料包）等于把钱包住又开不了工。
    # 2026-11-21 用户明确：**兑换品（exchange）不参与齐套**——即使背心因粉碎钳超价
    # 暂缓，只要兑换原料够，钛合金/高级燃料的兑换照常执行，不受牵连。
    blocked: set[int] = set()
    for opts in slots.values():
        for opt in opts:
            det = details.get(id(opt)) or {}
            for d in det.get("materials") or []:
                if d.get("obtain") == "exchange":
                    continue  # 兑换品不触发产物齐套暂缓
                cap = caps.get(norm_name(d["name"]))
                if cap and int(d.get("unit_price") or 0) > cap:
                    # 记录超价时间，启动冷却
                    if cooldown_minutes > 0 and cooldown_state is not None:
                        cooldown_state[norm_name(d["name"])] = time.time()
                    blocked.add(id(opt))
                    skipped.append({"name": d["name"], "price": int(d["unit_price"]),
                                    "cap": int(cap), "output": opt.output})
                    break
    agg: dict[str, dict[str, Any]] = {}
    for opts in slots.values():
        for opt in opts:
            det = details.get(id(opt))
            if not det:
                continue
            is_blocked = id(opt) in blocked
            total_cost = det["material_cost"]
            net = det["net"]
            for d in det["materials"]:
                if d["qty"] <= 0:
                    continue
                # 产物被齐套暂缓时：跳过 market 材料，但保留 exchange 兑换品。
                if is_blocked and d.get("obtain") != "exchange":
                    continue
                key = norm_name(d["name"])
                share = (d["unit_price"] * d["qty"] / total_cost) if total_cost > 0 else 0.0
                alloc = net * share
                a = agg.setdefault(key, {
                    "name": d["name"], "qty": 0, "alloc": 0.0,
                    "obtain": "market", "via": [], "exchange": d.get("exchange"),
                    "missing": False, "rows": 0,
                })
                a["qty"] += int(d["qty"])
                a["alloc"] += alloc
                a["rows"] += 1
                a["unit"] = max(int(a.get("unit") or 0), int(d["unit_price"]))
                if d["obtain"] == "exchange":
                    a["obtain"] = "exchange"
                    a["via"] = d["via"]
                elif d["obtain"] == "market" and a["obtain"] != "exchange":
                    a["obtain"] = "market"
                if d["obtain"] == "missing":
                    a["missing"] = True
    needs: list[MaterialNeed] = []
    for a in agg.values():
        qty = int(a["qty"])
        if qty <= 0:
            continue
        derived = int(round(a["alloc"] / qty * (1.0 - target_margin))) if a["qty"] else 0
        cap = caps.get(norm_name(a["name"]))
        key = norm_name(a["name"])
        exch = a.get("exchange") or {}
        unit_now = int(a.get("unit") or 0)
        if cap and unit_now > cap:
            # 现价已超手工上限：不生成采购任务（下单也会被闸门拒，白跑交易行），
            # 记录超价时间启动冷却。
            if cooldown_minutes > 0 and cooldown_state is not None:
                cooldown_state[key] = time.time()
            skipped.append({"name": a["name"], "price": unit_now, "cap": int(cap)})
            continue
        # 冷却期：之前超价被拒，30 分钟内即便价格回落到上限内也不买，
        # 避免价格在临界反复横跳导致反复下单。到期自动解除。
        if cap and cooldown_state is not None:
            rem = _cooldown_remaining(key, cooldown_state, cooldown_minutes)
            if rem > 0:
                if cooldown_log is not None:
                    cooldown_log.append(
                        f"「{a['name']}」超价冷却中，剩余 {rem:.0f} 分钟"
                        f"（现价 {_fmt(unit_now)} 已回落到上限 {_fmt(int(cap))} 内，暂不买入）")
                continue
            # 冷却期满，清掉状态
            cooldown_state.pop(key, None)
        if cap:
            max_unit = int(cap)
            reason = (f"手工设定的可接受最高单价 {_fmt(max_unit)}（超过则不买，等价格回落）；"
                      f"按目标利润率 {target_margin:.0%} 推导值 {_fmt(derived)}")
        else:
            max_unit = derived
            reason = (f"计划内分摊净收入 {_fmt(a['alloc'])} ÷ 需求 {qty} × (1−目标利润率 "
                      f"{target_margin:.0%}) = 可接受最高单价 {_fmt(max_unit)}")
        exch_materials: list[dict[str, Any]] = []
        if a["obtain"] == "exchange" and exch:
            per_batch = int(exch.get("output_qty") or 1)
            batches = int(math.ceil(qty / per_batch)) if per_batch else 0
            reason += (f"；兑换：{' + '.join(a['via'])} → ×{per_batch}/份，"
                       f"共需 {batches} 份（限购未确认）")
            if a["missing"]:
                reason += "；含缺失价格，结果不可靠"
            # 展开兑换原料（×批数），供下游生成交易行买入任务。
            # 哈夫币直购是「花钱」不是「买材料」，跳过（它本身是货币）。
            for ing in (exch.get("materials") or []):
                ing_name = str(ing.get("name") or "").strip()
                if not ing_name or norm_name(ing_name) == norm_name("哈夫币"):
                    continue
                if not ing.get("tradeable", True):
                    continue
                exch_materials.append({
                    "name": ing_name,
                    "qty": int(ing.get("qty") or 1) * max(1, batches),
                    "for_exchange": a["name"],
                })
        needs.append(MaterialNeed(
            name=a["name"], qty=qty, max_unit_price=max_unit,
            obtain=a["obtain"], via=list(a["via"]), reason=reason,
            exchange_materials=exch_materials,
        ))
    needs.sort(key=lambda n: (-(n.qty * n.max_unit_price), n.name))
    if skipped_out is not None:
        skipped_out.extend(skipped)
    return needs


def _finalize_buy_list(
    needs: list[MaterialNeed],
    quotes: dict[str, ItemQuote],
    pcfg: dict[str, Any],
    warnings: list[str],
) -> list[MaterialNeed]:
    """固定买入范围 + 展开兑换原料。

    1) ``planner.buy_whitelist``（非空时）过滤：只保留白名单内的材料，防止未来
       配方/窗口变化把「不做的道具」的材料带进采购（用户 2026-11-21 要求固定）。
    2) 对 ``obtain=exchange`` 的材料，把它的兑换原料（如换高级燃料要的咖啡+弯刀）
       展开成交易行买入任务，否则开了兑换开关也会因仓库缺原料而换不出来。
       兑换原料的单价上限取 ``material_price_caps``，没有则用现价留 10% 余量。
    """
    caps = _cfg_price_caps(pcfg)
    whitelist = {norm_name(str(x)) for x in (pcfg.get("buy_whitelist") or []) if str(x).strip()}

    kept: list[MaterialNeed] = []
    for n in needs:
        if whitelist and norm_name(n.name) not in whitelist:
            warnings.append(f"买入白名单过滤：「{n.name}」不在固定清单，跳过")
            continue
        kept.append(n)

    # 收集已经作为独立 need 出现的名字（避免重复生成兑换原料）
    existing = {norm_name(n.name) for n in kept}
    extras: list[MaterialNeed] = []
    for n in kept:
        if n.obtain != "exchange" or not n.exchange_materials:
            continue
        for ing in n.exchange_materials:
            key = norm_name(ing["name"])
            if key in existing:
                continue
            existing.add(key)
            q = quotes.get(ing["name"])
            unit_now = int(getattr(q, "price", 0) or 0)
            cap = caps.get(key)
            if cap:
                max_unit = int(cap)
                reason = (f"兑换「{n.name}」的原料（手工上限 {_fmt(max_unit)}）")
            elif unit_now > 0:
                max_unit = int(round(unit_now * 1.10))
                reason = (f"兑换「{n.name}」的原料（现价 {_fmt(unit_now)} 留 10% 余量）")
            else:
                # 无现价也无上限：不猜价，交给价格闸门判定（max_unit=0 会拦下）
                max_unit = 0
                reason = f"兑换「{n.name}」的原料（无现价/上限，不猜价）"
            extras.append(MaterialNeed(
                name=ing["name"], qty=int(ing["qty"]), max_unit_price=max_unit,
                obtain="market", via=[], reason=reason,
            ))

    out = kept + extras
    out.sort(key=lambda n: (n.obtain != "exchange", -(n.qty * n.max_unit_price), n.name))
    return out


def _assign_slots(
    options: list[CraftOption],
    details: dict[int, dict[str, Any]],
    facility_slots: dict[str, int],
    min_profit_per_hour: float,
    locks: dict[str, str] | None = None,
    min_batch_profit: float = 0.0,
) -> tuple[dict[str, list[CraftOption]], list[str]]:
    """分配生产槽。

    ``locks`` = ``{设施: 产物}``：该设施**只做这一种**，不参评其它候选
    （用户指定：制药台锁定战地医疗箱）。锁定标的不可用/亏钱时整台停工并写警告，
    不允许悄悄回落到别的产物。
    """
    slots: dict[str, list[CraftOption]] = {}
    warnings: list[str] = []
    locks = locks or {}
    for fac, count in facility_slots.items():
        try:
            n = int(count)
        except (TypeError, ValueError):
            continue
        if n <= 0:
            continue
        cands = [o for o in options if o.facility == fac]
        locked = locks.get(fac)
        if locked:
            opt = next((o for o in cands if norm_name(o.output) == locked), None)
            cn = FACILITY_CN.get(fac, fac)
            if opt is None:
                warnings.append(f"{cn} 锁定的「{locked}」不在候选（利润≤0/无售价/缺价/等级不足），"
                                f"本设施本次不排产")
                continue
            det = details.get(id(opt), {})
            if det.get("unknown_cost"):
                warnings.append(f"{cn} 锁定的「{locked}」含价格缺失材料，成本不可靠，本设施本次不排产")
                continue
            profit = float(det.get("profit") or opt.profit or 0)
            if min_batch_profit and profit < float(min_batch_profit):
                warnings.append(f"{cn} 锁定的「{locked}」单批利润 {_fmt(profit)} 低于底线 "
                                f"{_fmt(min_batch_profit)}，本设施本次不排产")
                continue
            slots[fac] = [opt]
            continue
        # 优先分配给置信度足够（不含未知成本）且达到最低小时利润的候选
        good = [o for o in cands
                if o.confidence >= 0.35
                and not details.get(id(o), {}).get("unknown_cost")
                and o.profit_per_hour >= min_profit_per_hour]
        if not good:
            good = [o for o in cands
                    if not details.get(id(o), {}).get("unknown_cost")]
            if good:
                warnings.append(f"{FACILITY_CN.get(fac, fac)} 无候选达到最低小时利润 "
                                f"{_fmt(min_profit_per_hour)}，退化为按综合分分配")
        picked = good[:n]
        if picked:
            slots[fac] = picked
        elif cands and not any(
                details.get(id(o), {}).get("unknown_cost") for o in cands):
            slots[fac] = cands[:n]
            warnings.append(f"{FACILITY_CN.get(fac, fac)} 候选均未达最低小时利润，按综合分分配")
        elif cands:
            warnings.append(f"{FACILITY_CN.get(fac, fac)} 候选均含价格缺失材料，不分配生产槽")
    return slots, warnings


def build_plan(
    quotes: dict[str, ItemQuote],
    store: PriceStore | None = None,
    cfg: dict | None = None,
    recipes: list[dict[str, Any]] | None = None,
    exchanges: dict[str, dict[str, Any]] | None = None,
    window_client: Any | None = None,
) -> Plan:
    """根据行情快照生成生产计划（纯计算，不联网）。

    ``window_client`` 可注入 zxfps 客户端，供每日窗口分析使用；不传且配置了
    ``daily_window_targets`` 时才默认取客户端（否则完全不触网）。
    """
    cfg = _load_cfg(cfg)
    pcfg = _cfg_planner(cfg)
    mcfg = _cfg_market(cfg)
    sell_discount = float(mcfg.get("sell_discount") or 0.98)
    fee_rate = float(mcfg.get("fee_rate") or 0.13)
    priority_items = pcfg.get("priority_items") or []
    priority_hits = [norm_name(p).casefold() for p in priority_items if str(p).strip()]
    priority_boost = float(pcfg.get("priority_boost") or 1.35)
    facility_levels = {_norm_facility(k): int(v)
                       for k, v in (pcfg.get("facility_levels") or {}).items()}
    facility_slots = {_norm_facility(k): int(v)
                      for k, v in (pcfg.get("facility_slots") or {}).items()}
    min_pph = float(pcfg.get("min_profit_per_hour") or 0)
    max_candidates = int(pcfg.get("max_candidates") or 60)
    target_margin = float(pcfg.get("target_margin") or 0.25)
    disabled = _cfg_disabled(pcfg)
    locks = _cfg_locks(pcfg)
    price_caps = _cfg_price_caps(pcfg)
    min_batch_profit = float(pcfg.get("min_batch_profit") or 0)

    warnings: list[str] = []
    if recipes is None:
        recipes, recipe_meta = load_recipes()
        warnings.append(f"配方来源：recipes_oss {recipe_meta['origins'].get('oss', 0)} 条"
                        f" + recipes.json 补充 {recipe_meta['supplemented']} 条"
                        f"（共 {len(recipes)} 条）")
        if recipe_meta["conflicts"]:
            for c in recipe_meta["conflicts"][:5]:
                warnings.append(
                    f"配方冲突：{FACILITY_CN.get(c['facility'], c['facility'])} {c['output']} "
                    f"recipes.json 与游戏快照材料不同，已按游戏快照计算")
    else:
        recipes = [_norm_recipe(r, "custom") if "origin" not in r else r for r in recipes]
        recipe_meta = {"origins": {"custom": len(recipes)}, "supplemented": 0, "conflicts": []}
    if exchanges is None:
        exchanges, exchange_source = load_exchanges()
        if exchange_source == "builtin":
            warnings.append("兑换表使用内置兜底（source=builtin），兑换比例未确认")
        else:
            warnings.append(f"兑换表来源：{exchange_source}")
    else:
        exchange_source = "custom"

    if not quotes:
        raise RuntimeError("行情为空，无法生成计划")
    index = make_index(quotes)
    details: dict[int, dict[str, Any]] = {}
    options: list[CraftOption] = []
    skip_reasons: dict[str, int] = {}
    for recipe in recipes:
        fac = recipe["facility"]
        if fac in disabled:
            # 停用设施：连候选都不进（技术中心配方未解锁，进了也是白买材料）
            skip_reasons["设施停用"] = skip_reasons.get("设施停用", 0) + 1
            continue
        ev, reason = _eval_recipe(
            recipe, quotes, index, exchanges, store, sell_discount, fee_rate,
            int(facility_levels.get(fac, 0)), priority_hits, priority_boost,
        )
        if ev is None:
            skip_reasons[reason or "未知"] = skip_reasons.get(reason or "未知", 0) + 1
            continue
        opt = ev["option"]
        details[id(opt)] = ev
        options.append(opt)
    if disabled:
        warnings.append("已停用设施：" + "、".join(FACILITY_CN.get(f, f) for f in sorted(disabled))
                        + "（不排产、不买相关材料）")
    if locks:
        warnings.append("设施锁定：" + "；".join(
            f"{FACILITY_CN.get(f, f)} 只做 `{o}`" for f, o in locks.items()))

    if not options:
        warnings.append("没有任何候选配方通过过滤（利润>0/有售价/耗时>0/等级满足）")
        plan = Plan(generated_at=time.time(), quotes=quotes, options=[], slots={},
                    buy_list=[], report_md="", warnings=warnings)
        _attach_daily_windows(plan, recipes, quotes, pcfg, mcfg, client=window_client)
        plan.report_md = render_report(plan, details, info=None, recipe_meta=recipe_meta,
                                       exchange_source=exchange_source, skip_reasons=skip_reasons,
                                       pcfg=pcfg, mcfg=mcfg)
        return plan

    # 归一化小时利润 + 综合评分
    max_pph = max(o.profit_per_hour for o in options) or 1.0
    for opt in options:
        pph_norm = _clamp(opt.profit_per_hour / max_pph)
        base = 0.55 * pph_norm + 0.35 * opt.trend_score + 0.10 * opt.confidence
        det = details[id(opt)]
        if det["priority"] is not None:
            opt.score = base * priority_boost
            opt.notes.append(f"priority_items 命中（{det['priority']}）→ 评分 ×{priority_boost}")
        else:
            opt.score = base
    options.sort(key=lambda o: (-o.score, -o.profit_per_hour))

    # priority 强制置顶（报告中会说明它是否真的最赚）
    for i, opt in enumerate(options):
        if details[id(opt)]["priority"] is not None:
            if i != 0:
                options.insert(0, options.pop(i))
            break
    if options and details[id(options[0])]["priority"] is not None:
        options[0].notes.append("priority 强制置顶（仅供关注，不代表收益第一）")

    # 截断保护：锁定标的 / 每日窗口标的即使评分排在 max_candidates 之外也必须保留，
    # 否则「制药台锁定医疗箱」会被 60 条截断悄悄丢掉（医疗箱小时利润很低）。
    keep_outputs = set(locks.values()) | {
        norm_name(str(t)) for t in (pcfg.get("daily_window_targets") or []) if str(t).strip()}
    if keep_outputs:
        head = options[:max(1, max_candidates)]
        head_ids = {id(o) for o in head}
        pinned = [o for o in options if norm_name(o.output) in keep_outputs
                  and id(o) not in head_ids]
        options = head + pinned
    else:
        options = options[:max(1, max_candidates)]
    slots, slot_warnings = _assign_slots(options, details, facility_slots, min_pph,
                                         locks=locks, min_batch_profit=min_batch_profit)
    warnings.extend(slot_warnings)

    plan = Plan(generated_at=time.time(), quotes=quotes, options=options,
                slots=slots, buy_list=[], report_md="", warnings=warnings)
    _attach_daily_windows(plan, recipes, quotes, pcfg, mcfg, client=window_client)
    # 顺序很重要：窗口置顶会改写 slots（单槽设施是「替换」），
    # 采购清单必须按**最终** slots 汇总，否则被挤掉的产物材料仍会下单，
    # 变成「买了不做的道具的材料」（2026-11-20 用户明确要求删掉这类采购）。
    _apply_window_slots(plan, details, options, facility_slots, pcfg)
    over_cap: list[dict[str, Any]] = []
    # 超价冷却：读上次状态，本轮超价会更新它，冷却期内回落到上限内也不买。
    cap_cooldown_min = float(pcfg.get("cap_cooldown_minutes") or 0)
    cd_state = _load_cap_cooldown() if cap_cooldown_min > 0 else {}
    cd_log: list[str] = []
    raw_buy = _build_buy_list(plan.slots, details, target_margin,
                              price_caps=price_caps, skipped_out=over_cap,
                              cooldown_minutes=cap_cooldown_min,
                              cooldown_state=cd_state, cooldown_log=cd_log)
    if cap_cooldown_min > 0:
        _save_cap_cooldown(cd_state)
        warnings.extend(cd_log)
    # 固定买入范围 + 展开兑换原料：白名单过滤必须早于窗口分析，
    # 这样材料窗口只分析最终要买的材料（含兑换原料）。
    plan.buy_list = _finalize_buy_list(raw_buy, quotes, pcfg, warnings)
    # 材料低价窗口必须在 buy_list 之后：它会自动把「计划内所有交易行买入项」
    # 一并纳入分析（不用为每个新材料改配置）。
    _attach_material_windows(plan, quotes, pcfg, client=window_client)
    for skip in over_cap:
        warnings.append(
            f"「{skip['name']}」现价 {_fmt(skip['price'])} 高于上限 {_fmt(skip['cap'])}，"
            f"本轮不生成采购任务（{skip.get('output') or '相关产物'}整批材料暂缓，等回落）；"
            f"若仓库无料，相关制造会报材料不足")
    plan.report_md = render_report(plan, details, info=None, recipe_meta=recipe_meta,
                                   exchange_source=exchange_source,
                                   skip_reasons=skip_reasons, pcfg=pcfg, mcfg=mcfg)
    return plan


# ---------------------------------------------------------------------------
# Markdown 报告
# ---------------------------------------------------------------------------
def _source_time(quotes: dict[str, ItemQuote]) -> tuple[dict[str, int], float]:
    counts: dict[str, int] = {}
    latest = 0.0
    for q in quotes.values():
        counts[q.source] = counts.get(q.source, 0) + 1
        latest = max(latest, float(q.ts or 0))
    return counts, latest


def _source_latest(quotes: dict[str, ItemQuote]) -> dict[str, float]:
    out: dict[str, float] = {}
    for q in quotes.values():
        src = q.source or "unknown"
        out[src] = max(out.get(src, 0.0), float(q.ts or 0))
    return out



# ---------------------------------------------------------------------------
# 弹药口径对照 / 每日买卖窗口（辅助渲染 + 联网分析）
# ---------------------------------------------------------------------------
_AMMO_FAMILY_PREFIX = ".300"


def _ammo_family_section(plan: Plan, fee_rate: float) -> list[str]:
    """同口径子弹对照表：把 TTV / TAC-TX / TIV / FMJ / V-Max 分开列清楚，防止混淆."""
    from . import ammo as ammo_mod
    rows = [o for o in plan.options
            if ammo_mod.is_ammo_name(o.output) and ammo_mod.by_canonical(o.output) is not None]
    if not rows:
        return []
    lines = ["## 弹药口径对照（防混淆）", "",
             "| 产物 | zxfps id | 品级 | 配方材料 | 材料成本 | 单价 | 单批利润 | 小时利润 |",
             "|---|---|---|---|---|---|---|---|"]
    for o in sorted(rows, key=lambda x: (x.output.upper(), -x.profit_per_hour)):
        v = ammo_mod.by_canonical(o.output)
        mats = " + ".join(f"{m.name}×{m.qty}" for m in o.materials)
        lines.append(
            f"| {o.output} | {v.item_id if v else '?'} | {v.grade if v else '?'} | {mats} | "
            f"{int(o.material_cost):,} | {int(o.sell_price):,} | {int(o.profit):,} | {o.profit_per_hour:,.0f} |")
    lines += ["",
              "> 同口径不同弹种（`.300 BLK TTV` / `TAC-TX` / `TIV` / `FMJ` / `V-Max`）的**配方与价格完全不同**；",
              "> 游戏内选配方时对弹药使用「口径 + 弹种后缀」严格匹配，不会按字符串相似度误选。",
              ""]
    # 一致性校验：不同弹种若材料签名完全相同，提示可能别名/配方映射有误
    sig: dict[tuple, str] = {}
    for o in rows:
        key = tuple(sorted((m.name, m.qty) for m in o.materials))
        if key in sig and sig[key] != o.output:
            lines.append(f"> ⚠️ 注意：`{sig[key]}` 与 `{o.output}` 配方材料相同，请核对是否别名映射错误。")
        sig.setdefault(key, o.output)
    return lines


def _match_manufacture_row(client, recipe: dict, target_name: str) -> dict | None:
    """在 zxfps 制造利润接口里找该产物的行（按 id，其次按名称）."""
    from . import ammo as ammo_mod
    # zxfps 制造接口用 1-4 或中文台名，planner 内部是 workbench/armory/...
    _FAC_T = {"tech": 1, "workbench": 2, "pharmacy": 3, "armory": 4}
    fac = str(recipe.get("facility") or "")
    fac_arg = _FAC_T.get(fac, fac)
    try:
        rows = client.fetch_craft_profit(fac_arg)
    except Exception:  # noqa: BLE001
        return None
    v = ammo_mod.by_canonical(target_name)
    if v and v.item_id is not None:
        for r in rows:
            try:
                if int(r.get("id")) == int(v.item_id):
                    return r
            except (TypeError, ValueError):
                continue
    key = norm_name(target_name)
    for r in rows:
        if norm_name(str(r.get("name") or "")) == key:
            return r
    return None


def _implied_material_total(client, recipe: dict, quotes: dict[str, ItemQuote], fee_rate: float) -> float:
    """用 zxfps 制造利润反推"整批材料成本"（用于推断不可交易材料单价）."""
    target = str(recipe.get("output") or "")
    row = _match_manufacture_row(client, recipe, target)
    if not row:
        return 0.0
    q = quotes.get(target)
    price = float(getattr(q, "price", 0) or 0)
    if price <= 0:
        return 0.0
    qty = float(recipe.get("output_qty") or 1)
    profit = float(row.get("price") or 0)
    return max(0.0, price * (1 - fee_rate) * qty - profit)


def _attach_daily_windows(plan: Plan, recipes: list[dict], quotes: dict[str, ItemQuote],
                          pcfg: dict, mcfg: dict, client: Any | None = None) -> None:
    """为 pcfg.daily_window_targets 里的产物做"每日最佳买卖窗口"分析（默认联网）。

    ``client`` 可注入，避免测试/离线运行触网；未配置 targets 时直接返回。
    """
    targets = [str(t) for t in (pcfg.get("daily_window_targets") or []) if str(t).strip()]
    if not targets:
        return
    from . import windows as win_mod
    fee = float(mcfg.get("fee_rate") or 0.13)
    by_out: dict[str, list[dict]] = {}
    for r in recipes:
        by_out.setdefault(norm_name(str(r.get("output") or "")), []).append(r)
    for target in targets:
        key = norm_name(target)
        cands = by_out.get(key)
        if not cands:
            cands = [r for k, v in by_out.items() if key and key in k for r in v]
        if not cands:
            plan.warnings.append(f"每日窗口：未找到 `{target}` 的配方")
            continue
        recipe = sorted(cands, key=lambda r: float(r.get("craft_seconds") or 0), reverse=True)[0]
        try:
            client = client or zx.get_client()
            mats: list[dict] = []
            tradable_sum = 0.0
            untrad_qty = 0
            for m in recipe.get("materials") or []:
                name = str(m.get("name") or "")
                qty = int(m.get("qty") or 1)
                q = quotes.get(name)
                unit = float(getattr(q, "price", 0) or 0) if q is not None else 0.0
                iid = None
                if unit > 0:
                    try:
                        iid = int(client.find_item(name)["id"])
                    except Exception:  # noqa: BLE001
                        iid = None
                if unit > 0:
                    tradable_sum += unit * qty
                else:
                    untrad_qty += qty
                mats.append({"name": name, "qty": qty,
                             "item_id": iid if unit > 0 else None,
                             "fixed_unit_price": int(round(unit)) if unit > 0 else 0,
                             "fixed": unit <= 0})
            if untrad_qty > 0:
                implied = _implied_material_total(client, recipe, quotes, fee)
                implied_unit = 0
                if implied > tradable_sum:
                    implied_unit = int(round((implied - tradable_sum) / untrad_qty))
                for mm in mats:
                    if mm["fixed"] and not mm["fixed_unit_price"]:
                        mm["fixed_unit_price"] = implied_unit
            target_id = None
            try:
                target_id = int(client.find_item(target)["id"])
            except Exception:  # noqa: BLE001
                target_id = None
            wa = win_mod.analyze_target(
                client, target, target_id, mats,
                float(recipe.get("craft_seconds") or 0) / 3600.0, fee)
            plan.windows[target] = {"markdown": wa.to_markdown(), "data": wa.to_dict()}
        except Exception as exc:  # noqa: BLE001
            plan.warnings.append(f"每日窗口分析失败（{target}）：{type(exc).__name__}: {exc}")


def _attach_material_windows(plan: Plan, quotes: dict[str, ItemQuote],
                             pcfg: dict, client: Any | None = None) -> None:
    """为 ``planner.material_window_targets`` 分析「材料低价买入窗口」（默认联网）。

    只做提示（advise）：真正的买入闸门是 ``material_price_caps`` 里的硬上限，
    时段仅用于报告与人工择时，不会因为不在时段就拒单（避免停工一天）。
    """
    targets = [str(t) for t in (pcfg.get("material_window_targets") or []) if str(t).strip()]
    # 计划内所有「交易行买入」材料也自动纳入同一套窗口分析：
    # 用户要的是「每个要买的材料都知道低价时段」，不想每加一个材料就改配置。
    # 兑换品（obtain=exchange）没有币价，跳过；总量封顶避免逐小时查询拖慢计划生成。
    for need in (getattr(plan, "buy_list", []) or []):
        name = str(getattr(need, "name", "") or "").strip()
        obtain = str(getattr(need, "obtain", "market") or "market")
        if name and obtain == "market" and name not in targets:
            targets.append(name)
    # 被价格上限拦掉的材料**也必须**有窗口：正因为这轮不买，
    # 才更需要知道它什么时候回落到上限以内（否则永远等不到依据）。
    for opts in (getattr(plan, "slots", {}) or {}).values():
        for opt in (opts or []):
            for m in (getattr(opt, "materials", []) or []):
                name = str(getattr(m, "name", "") or "").strip()
                obtain = str(getattr(m, "obtain", "market") or "market")
                if name and obtain == "market" and name not in targets:
                    targets.append(name)
    targets = targets[:10]
    if not targets:
        return
    from . import windows as win_mod
    try:
        client = client or zx.get_client()
        data = win_mod.material_buy_windows(client, targets)
    except Exception as exc:  # noqa: BLE001
        plan.warnings.append(f"材料低价窗口分析失败：{type(exc).__name__}: {exc}")
        return
    plan.material_windows = data  # type: ignore[attr-defined]
    for name, d in (data or {}).items():
        if not d.get("available"):
            plan.warnings.append(f"材料低价窗口：`{name}` 逐小时数据不足，按现价+价格上限判定")
            continue
        q = quotes.get(norm_name(name))
        cur = int(round(float(getattr(q, "price", 0) or 0)))
        d["current_price"] = cur
        median = float(d.get("median") or 0)
        hours = "、".join(f"{h:02d}:00" for h in (d.get("cheapest_hours") or []))
        if cur > 0 and median > 0 and cur > median * 1.02:
            plan.warnings.append(
                f"「{name}」现价 {cur:,} 高于 72h 中位 {int(median):,}，"
                f"建议等到 {hours or '低价时段'} 再买")
        elif hours:
            plan.warnings.append(f"「{name}」现价 {cur:,}，低价时段 {hours}")


def _apply_window_slots(plan: Plan, details: dict[int, dict[str, Any]],                        options: list[CraftOption], facility_slots: dict[str, int],
                        pcfg: dict) -> None:
    """把「每日窗口标的」排到对应设施的第一个生产槽（用户指定：防具台按窗口做精英防弹背心）.

    小时利润排名未必靠前（材料最便宜的时段才有差价），所以这里直接按用户指定
    置顶；真正的开工时刻由 automation.respect_daily_windows=enforce 在运行时
    用 plan.windows 里的 best_schedule 判定，不在窗口就先延后、到点再提交。
    """
    if not bool(pcfg.get("daily_window_priority", True)):
        return
    targets = [norm_name(str(t)) for t in (pcfg.get("daily_window_targets") or []) if str(t).strip()]
    if not targets:
        return
    by_out = {norm_name(o.output): o for o in options}
    for tgt in targets:
        opt = by_out.get(tgt)
        if opt is None:
            plan.warnings.append(f"每日窗口：`{tgt}` 没有可用成本/售价，无法置顶排产")
            continue
        fac = opt.facility
        cur = [o for o in plan.slots.get(fac, []) if norm_name(o.output) != tgt]
        try:
            limit = int(facility_slots.get(fac) or 0)
        except (TypeError, ValueError):
            limit = 0
        limit = limit or max(1, len(cur) + 1)
        plan.slots[fac] = ([opt] + cur)[:limit]
        win = (getattr(plan, "windows", {}) or {}).get(tgt) or {}
        data = win.get("data") or {}
        if data.get("available") and data.get("best_schedule"):
            sched = data["best_schedule"]
            starts = sorted({int(s["craft_hour"]) for s in sched})
            sells = sorted({int(s["sell_hour"]) for s in sched})
            note = (f"每日窗口排产：最佳开工 {starts} 时、上架约 {sells[:3]} 时"
                    f"（耗时 {float(data.get('craft_hours') or 0):g}h）")
            win["slot_note"] = note
            plan.warnings.append(
                f"{FACILITY_CN.get(fac, fac)} 生产槽1 固定给 `{tgt}`（{note}）；"
                f"非窗口时段该任务会自动延后，不会在错误时段开工")
        else:
            plan.warnings.append(f"每日窗口：`{tgt}` 逐小时数据不足，已按常规评分排产（未置顶）")


def render_report(
    plan: Plan,
    details: dict[int, dict[str, Any]] | None = None,
    info: dict[str, Any] | None = None,
    recipe_meta: dict[str, Any] | None = None,
    exchange_source: str = "",
    skip_reasons: dict[str, int] | None = None,
    pcfg: dict[str, Any] | None = None,
    mcfg: dict[str, Any] | None = None,
) -> str:
    """生成中文 markdown 报告（plan.report_md）。"""
    details = details or {}
    pcfg = pcfg or {}
    mcfg = mcfg or {}
    ts = plan.generated_at or time.time()
    ts_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
    fee_rate = float(mcfg.get("fee_rate") or 0.13)
    sell_discount = float(mcfg.get("sell_discount") or 0.98)
    counts, latest = _source_time(plan.quotes)
    latest_by_src = _source_latest(plan.quotes)
    lines: list[str] = []
    add = lines.append

    add("# 三角洲行动 · 特勤处制造计划报告")
    add("")
    add(f"- 生成时间：**{ts_str}**（UTC+8）")
    add(f"- 价格单位：**哈夫币（Havoc Coin）**；行情快照最新时间："
        f"**{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(latest)) if latest else '缺失'}**")
    add(f"- 手续费率 **{fee_rate:.0%}**、成交折扣 **{sell_discount:.0%}**、"
        f"输出候选 **{len(plan.options)}** 条（已按 max_candidates 截断，按综合评分排序）")
    if skip_reasons:
        add(f"- 过滤统计：" + "；".join(f"{k} {v} 条" for k, v in skip_reasons.items()))
    add("- 数据说明：价格来自公开行情接口，仅用于决策参考；实际成交价以游戏内交易行为准。")
    add("")

    # 数据源
    add("## 1. 数据源与时间")
    add("")
    add("| 数据源 | 报价条数 | 最后更新时间 | 说明 |")
    add("|---|---:|---|---|")
    src_note = {
        "zxfps": "tool.zxfps.com，全量物品价+24h/7d/30d 涨跌（首选）",
        "moligod": "moligod.com 加密快照，配方产物/材料价（含兑换折算）",
        "kkrb": "kkrb.net，四设施 Top1 配方 + 少量价格",
        "dfapi": "dfapi.eleven.icu，kkrb 镜像兜底",
        "provided": "调用方直接传入的行情快照",
        "recipe_snapshot": "配方文件里的快照价",
    }
    for src, cnt in sorted(counts.items(), key=lambda kv: -kv[1]):
        src_ts = latest_by_src.get(src) or latest
        add(f"| `{src}` | {cnt} | {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(src_ts))} | "
            f"{src_note.get(src, '')} |")
    if info:
        add("")
        add(f"主源：**{info.get('source', 'provided')}**，补源：{info.get('filled') or '无'}；"
            f"失败源：{info.get('errors') or '无'}")
        if info.get("errors"):
            for err_src, err in info["errors"].items():
                add(f"- `{err_src}` 失败原因：{err}")
    add("")
    add(f"配方来源：recipes_oss **{((recipe_meta or {}).get('origins') or {}).get('oss', 0)}** 条"
        f" + recipes.json 补充 **{(recipe_meta or {}).get('supplemented', 0)}** 条；"
        f"兑换表来源：`{exchange_source or 'unknown'}`。")
    if recipe_meta and recipe_meta.get("conflicts"):
        add("")
        add(f"> ⚠️ 有 **{len(recipe_meta['conflicts'])}** 条配方在 recipes.json 与游戏快照之间冲突，"
            "已按游戏快照（moligod，含 formula_id）计算。例如：")
        for c in recipe_meta["conflicts"][:3]:
            add(f"> - {c['output']}：游戏快照 {c['oss_materials']} vs "
                f"recipes.json {c['curated_materials']}")
    add("")

    # 摘要
    pph_sorted = sorted(plan.options, key=lambda o: -o.profit_per_hour)
    ttv_opt = next((o for o in plan.options if norm_name(o.output) == norm_name(PRIORITY_OUTPUT)), None)
    add("## 2. 结论摘要")
    add("")
    if plan.options:
        top_pph = pph_sorted[0]
        add(f"- **按小时利润第一**：{FACILITY_CN.get(top_pph.facility, top_pph.facility)} "
            f"**{top_pph.output}**，{_fmt(top_pph.profit_per_hour)}/小时"
            f"（单批 {_fmt(top_pph.profit)}，{top_pph.craft_seconds / 3600:.1f}h）")
        add(f"- 计划分配生产槽："
            + "；".join(f"{FACILITY_CN.get(f, f)} {len(v)} 条"
                       for f, v in plan.slots.items()) if plan.slots else "- 未分配生产槽")
        if ttv_opt is not None:
            ttv_rank = pph_sorted.index(ttv_opt) + 1
            add(f"- **.300 BLK TTV**：{_fmt(ttv_opt.profit_per_hour)}/小时（单批 "
                f"{_fmt(ttv_opt.profit)}），按小时利润排名 **第 {ttv_rank}/{len(plan.options)}**；"
                f"详细结论见第 4 节。")
        else:
            add("- **.300 BLK TTV**：本次未进入候选（原因见第 4 节），不建议优先。")
    else:
        add("- 本次没有任何利润为正的候选配方，**不建议开始制造**。")
    add("")

    # Top15
    add("## 3. Top15 制造候选（按综合评分排序）")
    add("")
    add("| # | 设施 | 产物 | 产出 | 耗时(h) | 材料成本 | 售价(折扣后) | 毛收入 | 手续费 | "
        "利润 | 小时利润 | 保值分 | 趋势 | 置信度 | 利润排名 |")
    add("|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|")
    pph_rank = {id(o): i + 1 for i, o in enumerate(pph_sorted)}
    for i, opt in enumerate(plan.options[:15], 1):
        det = details.get(id(opt), {})
        fee = det.get("fee")
        fee_s = _fmt(fee) if fee is not None else _fmt(opt.gross * opt.fee_rate)
        trend_s = (det.get("trend_detail") or "").replace("|", "/")
        if len(trend_s) > 26:
            trend_s = trend_s[:26] + "…"
        add(f"| {i} | {FACILITY_CN.get(opt.facility, opt.facility)} | {opt.output} | "
            f"{opt.output_qty} | {opt.craft_seconds / 3600:.1f} | {_fmt(opt.material_cost)} | "
            f"{_fmt(opt.sell_price)} | {_fmt(opt.gross)} | {fee_s} | {_fmt(opt.profit)} | "
            f"{_fmt(opt.profit_per_hour)} | {opt.trend_score:.2f} | {trend_s} | "
            f"{opt.confidence:.2f} | {pph_rank.get(id(opt), '?')} |")
    add("")

    # TTV 专节
    add("## 4. .300 BLK TTV 专项结论")
    add("")
    det = details.get(id(ttv_opt)) if ttv_opt is not None else None
    if ttv_opt is None or det is None:
        add("**.300 BLK TTV 未进入候选**，不建议优先制造。可能原因：")
        add("- 产物无有效行情价（交易行无挂单/数据源缺失）；")
        add("- 材料价格缺失导致成本无法可靠计算；")
        add("- 利润≤0 或配方等级不满足。")
        add("")
        add("建议：确认交易行是否可正常挂单，或在 GUI 行情面板核价后重试。")
    else:
        rank = pph_rank.get(id(ttv_opt), 0)
        best = pph_sorted[0]
        add(f"**是否值得优先：{'值得' if ttv_opt.profit > 0 else '不值得'}**"
            f"（利润 {_fmt(ttv_opt.profit)}/批 > 0，小时利润 {_fmt(ttv_opt.profit_per_hour)}）。")
        add("")
        add(f"- 行情单价：**{_fmt(det['market_price'])}**（来源 `{det['sell_source']}`）；"
            f"折扣后售价 {_fmt(det['sell_price'])}/个")
        add(f"- 配方：{FACILITY_CN.get(ttv_opt.facility, ttv_opt.facility)}，产出 "
            f"{ttv_opt.output_qty} 个 / 单批，耗时 {det['craft_hours']} 小时，"
            f"需求设施等级 {ttv_opt.required_level}")
        add("")
        add("**材料成本构成**")
        add("")
        add("| 材料 | 数量 | 采用单价 | 小计 | 获取方式 | 兑换链 | 行情来源 |")
        add("|---|---:|---:|---:|---|---|---|")
        for d in det["materials"]:
            obtain_cn = {"market": "交易行", "exchange": "军需处兑换",
                         "estimate": "快照估算", "missing": "缺失"}.get(d["obtain"], d["obtain"])
            add(f"| {d['name']} | {d['qty']} | {_fmt(d['unit_price'])} | "
                f"{_fmt(d['unit_price'] * d['qty'])} | {obtain_cn} | "
                f"{' + '.join(d['via']) or '—'} | `{d['quote_source'] or '缺失'}` |")
        add(f"| **合计** | | | **{_fmt(det['material_cost'])}** | | | |")
        add("")
        mat_ratio = (det["material_cost"] / det["gross"] * 100.0) if det["gross"] > 0 else 0.0
        breakeven_unit = 0.0
        denom = ttv_opt.output_qty * sell_discount * (1.0 - fee_rate)
        if denom > 0:
            breakeven_unit = det["material_cost"] / denom
        add(f"- 材料成本占毛收入：**{mat_ratio:.1f}%**；单批利润 {_fmt(ttv_opt.profit)}，"
            f"小时利润 {_fmt(det['profit_per_hour'])}")
        add(f"- **保本售价（单发）≈ {_fmt(breakeven_unit)}**：TTV 成交价低于该值即亏损")
        if rank == 1:
            add("- **是否真的最赚：是** —— 按小时利润排名第 1，置顶与收益一致。")
        else:
            gap_pct = ((best.profit_per_hour / ttv_opt.profit_per_hour - 1) * 100
                       if ttv_opt.profit_per_hour else 0.0)
            add(f"- **是否真的最赚：不是** —— 按小时利润仅排第 {rank}/{len(plan.options)}，"
                f"第一名是 {best.output}（{_fmt(best.profit_per_hour)}/小时，高出 "
                f"{gap_pct:.1f}%）。"
                f"置顶仅因 priority_items 配置，**不要把它当成收益第一**。")
        add(f"- 保值/趋势：{det['trend_detail']}（保值分 {ttv_opt.trend_score:.2f}）")
        add("")
        add("**什么时候该停造 TTV：**")
        add(f"1. TTV 成交单价跌到 **{_fmt(breakeven_unit)} 以下**（单批利润转负）；")
        add(f"2. 高级燃料兑换成本持续上涨，导致材料成本占毛收入超过 "
            f"**{max(60.0, mat_ratio):.0f}%** 时利润太薄，建议减仓/停造；")
        add("3. 30 日价格分位 > 0.85（历史高位、回落风险大）且产出需要长时间排队时；")
        add("4. 版本更新导致配方/材料数量变化时（本报告配方来自 moligod 游戏快照，"
            "recipes.json 与快照冲突的配方已按快照计算）；")
        add("5. 兑换材料（盒装挂耳咖啡/海盗弯刀）本身涨到比直接买成品更贵时，"
            "改用交易行直接买成品或改产其它子弹。")
        for n in ttv_opt.notes:
            if "priority" in n or "冲突" in n or "缺" in n:
                add(f"- 备注：{n}")
    add("")

    # buy list
    add("## 5. 建议采购清单（按计划生产槽汇总）")
    add("")
    if not plan.buy_list:
        add("（无，生产槽未分配材料）")
    else:
        add("> 最高可接受单价 = 该材料在计划中分摊到的净收入 ÷ 需求数量 × (1 − 目标利润率)。"
            "进货价高于此值就会侵蚀目标利润。")
        add("")
        add("| 材料 | 数量 | 可接受最高单价 | 获取方式 | 兑换链/备注 |")
        add("|---|---:|---:|---|---|")
        for need in plan.buy_list:
            obtain_cn = {"market": "交易行", "exchange": "军需处兑换",
                         "estimate": "快照估算", "missing": "缺失"}.get(need.obtain, need.obtain)
            add(f"| {need.name} | {need.qty} | {_fmt(need.max_unit_price)} | {obtain_cn} | "
                f"{need.reason} |")
    add("")
    # 材料低价买入窗口（只提示，不拦单）
    mw = getattr(plan, "material_windows", None) or {}
    if mw:
        add("## 5.1 材料低价买入窗口（近 72h 逐小时价）")
        add("")
        add("| 材料 | 现价 | 72h 中位 | 72h 最低 | 建议买入时段 | 最低相对中位可省 |")
        add("|---|---:|---:|---:|---|---:|")
        for name, d in mw.items():
            if not d.get("available"):
                add(f"| {name} | {_fmt(d.get('current_price'))} | — | — | 逐小时数据不足 | — |")
                continue
            hours = "、".join(f"{h:02d}:00" for h in (d.get("cheapest_hours") or [])) or "—"
            add(f"| {name} | {_fmt(d.get('current_price'))} | {_fmt(d.get('median'))} | "
                f"{_fmt(d.get('min'))} | {hours} | {float(d.get('save_pct') or 0):.1%} |")
        add("")
        add("> 时段仅作择时提示（advise）；真正的硬闸门是 `planner.material_price_caps` 里的单价上限，"
            "现价超过上限就不买、等回落。")
        add("")

    # risk
    add("## 6. 风险提示")
    add("")
    add(f"1. **数据时效**：行情由第三方站点聚合（刷新粒度 1–10 分钟），本报告快照时间 "
        f"{time.strftime('%H:%M:%S', time.localtime(latest)) if latest else '缺失'}；"
        "交易行价格随时变化，下单前请以游戏内为准。")
    add("2. **手续费/折扣假设**：手续费按 " + f"{fee_rate:.0%}（10% 手续费 + 3% 保证金）、"
        f"成交折扣 {sell_discount:.0%} 计算；偏离官方推荐价出售时手续费可能更高。")
    add("3. **禁止交易材料**：高级燃料、中级/高级子弹生产零件、燃油等无法上架交易行，"
        "成本按军需处兑换链或配方快照折算，兑换比例/限购次数未在官方文档逐字确认。")
    add("4. **配方冲突**：recipes.json（人工整理）与 moligod 游戏快照存在个别配方差异，"
        "本报告以游戏快照为准；赛季更新后配方可能再次变化。")
    add("5. **价格源差异**：不同源（zxfps/moligod/kkrb）刷新时点不同，同一物品可能相差几分钟的价格；"
        "报告按主源价格计算，补源只补缺失项。")
    add("6. **自动化合规**：自动化操作违反游戏用户协议，存在封号风险；本工具仅做只读行情计算，"
        "不操作游戏进程、不发送键鼠。")
    add("")

    # 弹药口径对照
    ammo_lines = _ammo_family_section(plan, fee_rate)
    if ammo_lines:
        add("")
        for ln in ammo_lines:
            add(ln)

    # 每日买卖窗口
    if getattr(plan, "windows", None):
        add("")
        add("## 每日最佳买卖窗口（材料最低价 → 成品最高价）")
        add("")
        for name, wd in plan.windows.items():
            md = wd.get("markdown") if isinstance(wd, dict) else None
            if md:
                add(md)
                add("")

    # data gaps
    add("## 7. 数据缺失与降级说明")
    add("")
    gaps: list[str] = []
    for opt in plan.options:
        det_o = details.get(id(opt), {})
        for d in det_o.get("materials", []):
            if d["obtain"] == "estimate":
                gaps.append(f"- `{d['name']}`：无实时行情，采用配方快照价 {_fmt(d['unit_price'])}")
            elif d["obtain"] == "missing":
                gaps.append(f"- `{d['name']}`：**价格缺失**（行情与配方均无价），相关候选成本不可靠")
            elif d["obtain"] == "exchange" and not d["live"]:
                gaps.append(f"- `{d['name']}`：兑换材料价格使用兑换表快照，非实时")
    seen: set[str] = set()
    uniq = [g for g in gaps if not (g in seen or seen.add(g))]
    if uniq:
        add("\n".join(uniq[:40]))
        if len(uniq) > 40:
            add(f"- …… 其余 {len(uniq) - 40} 条略（见 data/plan.json）")
    else:
        add("（无，所有进入计划的材料都有实时行情或兑换成本）")
    if plan.warnings:
        add("")
        add("**系统提示：**")
        for w in plan.warnings:
            add(f"- {w}")
    add("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 落盘
# ---------------------------------------------------------------------------
def save_plan(
    plan: Plan,
    json_path: str | Path | None = None,
    md_path: str | Path | None = None,
) -> tuple[Path, Path]:
    """写 ``data/plan.json`` + ``data/plan_report.md``。"""
    pj = Path(json_path) if json_path else dfconfig.DATA / "plan.json"
    pm = Path(md_path) if md_path else dfconfig.DATA / "plan_report.md"
    pj.parent.mkdir(parents=True, exist_ok=True)
    pm.parent.mkdir(parents=True, exist_ok=True)

    payload = {
        "generated_at": plan.generated_at,
        "generated_at_str": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(plan.generated_at)),
        "quotes_count": len(plan.quotes),
        "warnings": plan.warnings,
        "options": [o.to_dict() for o in plan.options],
        "slots": {
            # 必须写完整 option（materials / craft_seconds / sell_price …）：
            # 执行侧（Supervisor 的 plan_to_tasks）是从 plan.json 重建任务的，
            # 早先只写 output/facility/score，导致制造任务 materials=[]、
            # craft_seconds=0，提交后无法核对材料也判不出工时 → 一律
            # 「提交后验证失败」（2026-11-20 14:18 实跑 2 个制造任务即如此）。
            fac: [o.to_dict() for o in opts]
            for fac, opts in plan.slots.items()
        },
        "buy_list": [
            {"name": n.name, "qty": n.qty, "max_unit_price": n.max_unit_price,
             "obtain": n.obtain, "via": n.via, "reason": n.reason,
             "exchange_materials": getattr(n, "exchange_materials", []) or []}
            for n in plan.buy_list
        ],
        "quotes": {k: q.to_dict() for k, q in plan.quotes.items()},
        "windows": getattr(plan, "windows", {}) or {},
        # 材料低价买入窗口（与 products 的 windows 同源：zxfps 近 72h 逐小时均价）。
        # 必须落盘：GUI/控制器/采购任务都从这里读择时信息，否则只剩报告里有。
        "material_windows": getattr(plan, "material_windows", {}) or {},
    }
    pj.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    pm.write_text(plan.report_md or "", encoding="utf-8")
    return pj, pm


# ---------------------------------------------------------------------------
# 高层入口
# ---------------------------------------------------------------------------
def generate_plan(
    cfg: dict | None = None,
    quotes: dict[str, ItemQuote] | None = None,
    store: PriceStore | None = None,
    save: bool = False,
    *,
    force: bool = False,
    fast: bool = False,
    recipes: list[dict[str, Any]] | None = None,
    exchanges: dict[str, dict[str, Any]] | None = None,
    market_loader: Callable | None = None,
    window_client: Any | None = None,
) -> Plan:
    """拉行情（可选）→ 存库 → 生成计划；``save=True`` 时写盘。

    ``market_loader`` 可注入 ``economy.market.fetch_market`` 兼容的加载器，
    用于固定 quotes fixture/离线验收；不传时走统一 economy 入口（默认仍联网）。
    """
    cfg = _load_cfg(cfg)
    own_store = False
    if store is None:
        try:
            store = PriceStore()
            own_store = True
        except Exception as exc:  # noqa: BLE001 - 无数据库也能出计划
            store = None
            if quotes is None:
                raise RuntimeError(f"价格库初始化失败且未提供行情: {exc!r}") from exc
    info: dict[str, Any] | None = None
    if quotes is None:
        from .economy.market import fetch_market

        loader = market_loader or fetch_market
        snap = loader(cfg, fast=fast, force=force)
        quotes = snap.quotes
        info = snap.info
    if store is not None:
        try:
            store.record(quotes)
        except Exception:  # noqa: BLE001
            pass
    plan = build_plan(quotes, store=store, cfg=cfg, recipes=recipes, exchanges=exchanges,
                      window_client=window_client)
    if own_store and store is not None:
        store.close()
    plan.info = info  # type: ignore[attr-defined]  # 供 CLI/报告外部使用
    if save:
        save_plan(plan)
    return plan


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _print_summary(plan: Plan) -> None:
    print("=" * 78)
    print(f"计划生成时间: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(plan.generated_at))}")
    counts, latest = _source_time(plan.quotes)
    print(f"行情: {len(plan.quotes)} 条, 来源 {counts}, 最新 {time.strftime('%H:%M:%S', time.localtime(latest)) if latest else '缺失'}")
    print(f"候选: {len(plan.options)} 条, 生产槽: { {FACILITY_CN.get(k, k): len(v) for k, v in plan.slots.items()} }")
    print("-" * 78)
    print("按小时利润 Top5:")
    for i, opt in enumerate(sorted(plan.options, key=lambda o: -o.profit_per_hour)[:5], 1):
        print(f"  {i}. [{FACILITY_CN.get(opt.facility, opt.facility)}] {opt.output}  "
              f"产出 {opt.output_qty} / {opt.craft_seconds / 3600:.1f}h  "
              f"成本 {int(opt.material_cost):,}  利润 {int(opt.profit):,}  "
              f"小时利润 {int(opt.profit_per_hour):,}")
    ttv = next((o for o in plan.options if norm_name(o.output) == norm_name(PRIORITY_OUTPUT)), None)
    print("-" * 78)
    if ttv is None:
        print(".300 BLK TTV: 未进入候选（缺少售价/利润≤0/材料缺价）")
    else:
        pph_sorted = sorted(plan.options, key=lambda o: -o.profit_per_hour)
        rank = pph_sorted.index(ttv) + 1
        best = pph_sorted[0]
        print(f".300 BLK TTV: 单价约 {int(round(ttv.sell_price / 0.98)):,}/个, "
              f"单批利润 {int(ttv.profit):,}, 小时利润 {int(ttv.profit_per_hour):,}, "
              f"按小时利润排名 {rank}/{len(plan.options)}")
        if rank == 1:
            print("  → 结论: 值得优先制造，且确实是最赚的候选之一（小时利润第一）")
        else:
            print(f"  → 结论: 可以优先（priority 置顶），但并非最赚；第一名 {best.output} "
                  f"{int(best.profit_per_hour):,}/h 更高")
    print("-" * 78)
    if getattr(plan, "windows", None):
        for name, wd in plan.windows.items():
            data = (wd or {}).get("data") if isinstance(wd, dict) else None
            if not data or not data.get("available"):
                print(f"每日窗口 {name}: 数据不足（{data.get('note') if data else '无数据'}）")
                continue
            sched = data.get("best_schedule") or []
            if sched:
                b = sched[0]
                print(f"每日窗口 {name}: 建议 {b['craft_hour']:02d}:00 开工 → {b['sell_hour']:02d}:00 上架"
                      f"（预期单件利润 {b['profit']:,}；材料最低价时段 "
                      + "、".join(f"{h:02d}" for h in data.get('best_craft_hours') or [])
                      + " 点）")
    if plan.buy_list:
        print("建议采购:")
        for n in plan.buy_list[:8]:
            print(f"  {n.name} ×{n.qty}  可接受最高单价 {n.max_unit_price:,}  ({n.obtain})")
    if plan.warnings:
        print("-" * 78)
        print(f"提示 {len(plan.warnings)} 条（详见报告）:")
        for w in plan.warnings[:6]:
            print(f"  - {w}")
    print("=" * 78)


def main(argv: Iterable[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass
    parser = argparse.ArgumentParser(description="DFAuto 生产计划器（只读行情计算）")
    parser.add_argument("--fast", action="store_true", help="只用快速源(moligod+kkrb)")
    parser.add_argument("--force", action="store_true", help="忽略行情缓存强制刷新")
    parser.add_argument("--no-save", action="store_true", help="不写 data/plan.json / plan_report.md")
    parser.add_argument("--quotes-json", default=None, help="离线行情快照(JSON)路径")
    parser.add_argument("--db", default=None, help="价格库路径（默认 data/prices.db）")
    parser.add_argument("--no-store", action="store_true", help="不读写价格库（无历史趋势）")
    args = parser.parse_args(list(argv) if argv is not None else None)

    cfg = _load_cfg(None)
    store: PriceStore | None = None
    if not args.no_store:
        try:
            store = PriceStore(args.db)
        except Exception as exc:  # noqa: BLE001
            print(f"[警告] 价格库不可用（{exc}），本次不做历史趋势", file=sys.stderr)
            store = None
    quotes = None
    if args.quotes_json:
        quotes = load_quotes_json(args.quotes_json)
        print(f"离线行情: {len(quotes)} 条 <- {args.quotes_json}")
    try:
        plan = generate_plan(cfg, quotes=quotes, store=store, save=not args.no_save,
                             force=args.force, fast=args.fast)
    except MarketUnavailable as exc:
        print(f"[失败] 行情不可用：{exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"[失败] 生成计划出错: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise
    _print_summary(plan)
    if args.no_save:
        print("(未写盘：--no-save)")
    else:
        print(f"已写入: {dfconfig.DATA / 'plan.json'}")
        print(f"已写入: {dfconfig.DATA / 'plan_report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
