# -*- coding: utf-8 -*-
"""自定义决策层 → 执行层：把 custom_layer_plan.json 转成 Supervisor 任务.

设计（用户 2026-11-22 定）：自定义层是**决策层**，只产出 {buy, exchange, craft}
清单；本模块忠实把清单转成现有 Supervisor 任务，交给已验证的执行引擎跑。
不替用户做二次决策（清单写什么就执行什么）。

价格上限：``custom_craft.price_cap_overrides`` 的固定值优先（基础价极低的材料，
动态算法会把正常涨幅全挡掉）；否则用**动态上限**（windows.dynamic_price_cap_for，
按最低价时刻前后1小时均值、3天平均）；取不到动态上限才回退 config 的静态
material_price_caps，再取不到则该任务不设上限（由 SafetyLedger 预算兜底）。

低价格窗口判定不变：仍由 planner/converter 的 material_windows 逻辑处理。
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from . import config as config_mod
from . import windows

PLAN_NAME = "custom_layer_plan.json"


def _data() -> Path:
    return config_mod.DATA


def load_plan(path: Path | None = None) -> dict:
    p = path or (_data() / PLAN_NAME)
    return json.loads(p.read_text(encoding="utf-8"))


def _static_caps(cfg: dict) -> dict[str, int]:
    pc = (cfg.get("planner") or {}).get("material_price_caps") or {}
    return {str(k): int(v) for k, v in pc.items()}


def _cap_overrides(cfg: dict) -> dict[str, int]:
    """用户指定的固定上限（``custom_craft.price_cap_overrides``），优先于动态算法.

    场景（2026-11-22 用户口径）：原木木板基础价只有 4,000 上下，动态上限算出来
    4,083，正常波动就被挡在门外；这类材料按固定上限买更合理（5,000 以内全天随便买）。
    """
    raw = (cfg.get("custom_craft") or {}).get("price_cap_overrides") or {}
    out: dict[str, int] = {}
    for k, v in raw.items():
        try:
            iv = int(v)
        except (TypeError, ValueError):
            continue
        if iv > 0:
            out[str(k)] = iv
    return out


def _widen_cfg(cfg: dict) -> dict:
    """自动放宽的参数（``custom_craft.price_cap_widen``）.

    2026-12-03 用户口径：「低价格材料都做更高上限，免得被几百块的差价卡死」。
    余量不是固定金额也不是固定百分比，而是**买到近期 90 分位价为止**，
    再夹在两个护栏之间：至少多 ``min_margin``（管小件，角磨机 3,912 → 5,000），
    最多多 ``max_pct``%（管尖峰，高出力粉碎钳 72h 冲到 46,543 也只放到 36,500）。
    """
    node = (cfg.get("custom_craft") or {}).get("price_cap_widen") or {}
    def num(key: str, default: float) -> float:
        try:
            return float(node.get(key, default))
        except (TypeError, ValueError):
            return float(default)
    return {
        # 默认关：只有 config.yaml 明确写了 enabled: true 才放宽，
        # 这样传空 cfg 的调用方/单测仍是「动态上限原样」。
        "enabled": bool(node.get("enabled", False)),
        "min_margin": int(num("min_margin", 1000)),
        "min_pct": num("min_pct", 6.0),
        "max_pct": num("max_pct", 15.0),
    }


def _round_up(value: float) -> int:
    """向上取整到「看着像人定的」档位：≥10 万取整千，≥1 万取整五百，其余取整百."""
    v = max(1.0, float(value))
    step = 1000 if v >= 100_000 else (500 if v >= 10_000 else 100)
    return int(((v + step - 1) // step) * step)


def widen_cap(cap: int, detail: dict, cfg: dict) -> tuple[int, str]:
    """在动态上限之上留一段「正常波动」余量，返回 ``(新上限, 说明)``.

    目标 = ``max(上限 + min_margin, min(P90, 天花板))``，天花板 = ``max(上限 + min_margin,
    上限 × (1+max_pct%))``；最后向上取整到档位。没有 P90（行情取不到/静态回退）
    时只用「上限 + min_margin」。人工钉死的 ``price_cap_overrides`` 不走这里。
    """
    w = _widen_cfg(cfg)
    if not w["enabled"] or cap <= 0:
        return cap, ""
    floor = max(cap + w["min_margin"], int(round(cap * (1 + w["min_pct"] / 100.0))))
    ceiling = max(floor, int(round(cap * (1 + w["max_pct"] / 100.0))))
    p90 = 0.0
    try:
        p90 = float((detail or {}).get("p90") or 0)
    except (TypeError, ValueError):
        p90 = 0.0
    target = max(floor, min(p90, ceiling)) if p90 > 0 else floor
    target = min(target, ceiling)
    wide = _round_up(target)
    if p90 > 0:
        note = f"P90 {int(p90):,} → 上限 {cap:,} → {wide:,}"
    else:
        note = f"无 P90，直接加 {w['min_margin']:,} → {wide:,}"
    return wide, note


def resolve_price_caps(buy_names: list[str], cfg: dict,
                       *, log=None, relax_pct: int = 0) -> dict[str, int]:
    """给每个买入材料算上限：固定覆盖 > 动态 > 静态，全无则 0（不设）.

    算出来的上限（动态/静态回退）会再过一遍 :func:`widen_cap` 留波动余量；
    人工钉死的 ``price_cap_overrides`` 原样生效，不再放宽——那是用户明确口径。

    ``relax_pct`` > 0 时把算出来的上限一次性放大这个百分比（整批全被价格拦时
    的出路，只影响本次调用，不写回 config）。

    返回 ``{name: cap}``；cap=0 表示不设单价上限（仍受总预算约束）。
    """
    def emit(msg: str) -> None:
        if log:
            log(msg)

    static = _static_caps(cfg)
    overrides = _cap_overrides(cfg)
    out: dict[str, int] = {}
    for name in buy_names:
        if name in overrides:
            out[name] = overrides[name]
            emit(f"固定上限 {name}={overrides[name]}（config 指定，跳过动态计算）")
            continue
        cap, detail = None, {}
        try:
            cap, detail = windows.dynamic_price_cap_for(name)
        except Exception as exc:  # noqa: BLE001
            detail = {"note": f"{type(exc).__name__}: {exc}"}
        if cap and cap > 0:
            wide, note = widen_cap(cap, detail, cfg)
            out[name] = wide
            tail = f"；{note}" if note else ""
            emit(f"动态上限 {name}={cap}（{len(detail.get('days', {}))}天，"
                 f"最低价邻域均值）{tail}")
        elif name in static and static[name] > 0:
            base = static[name]
            wide, note = widen_cap(base, {}, cfg)
            out[name] = wide
            tail = f"；{note}" if note else ""
            emit(f"动态上限不可用，回退静态 {name}={base}"
                 f"（{detail.get('note', '')}）{tail}")
        else:
            out[name] = 0
            emit(f"警告：{name} 无价格上限（动态/静态均无），仅受总预算约束")
    if int(relax_pct or 0) > 0:
        for name, cap in list(out.items()):
            if cap and cap > 0:
                wide = int(round(cap * (1 + int(relax_pct) / 100.0)))
                emit(f"放宽 {int(relax_pct)}%：{name} 上限 {cap} → {wide}（仅本次）")
                out[name] = wide
    return out


def build_supervisor_plan(plan: dict, cfg: dict, *,
                          candidates: dict | None = None,
                          log=None, relax_pct: int | None = None) -> dict:
    """把 custom_layer_plan 转成 converter 可消费的伪 plan dict.

    ``relax_pct`` 不给时读 ``plan["relax_pct"]``：整批差额全被价格拦时，调用方
    （常驻循环）会把放宽比例放进来，只放大本次的上限，不动 config。

    输出结构兼容 :func:`dfauto.supervisor.converter.plan_to_tasks`：
      * ``buy_list``：每项含 name/qty/max_unit_price/obtain=market
      * ``slots``：{facility: [option,...]}，option 含 output/materials/craft_seconds
      * ``material_windows``：由调用方后续 attach（这里留空，converter 容忍）
    """
    def emit(msg: str) -> None:
        if log:
            log(msg)

    if candidates is None:
        from .custom_layer import load_candidates
        candidates = load_candidates()

    # 建立 (设施中文, output) -> 配方材料 索引
    mat_index: dict[tuple[str, str], list[dict]] = {}
    for fac_cn, rows in candidates.items():
        for c in rows:
            mat_index[(fac_cn, c.output)] = [
                {"name": m["name"], "qty": m["qty"], "obtain": "market"}
                for m in c.materials
            ]

    # 延迟导入：loop_plan 会反向用到本模块的常量，顶层 import 会成环。
    try:
        from .loop_plan import NEVER_BUY as _NEVER_BUY
    except Exception:  # noqa: BLE001
        _NEVER_BUY = ("机械工蜂模型", "海盗金币", "高级咖啡豆")
    never = set(_NEVER_BUY)

    raw_buy = plan.get("buy") or []
    buy = []
    for b in raw_buy:
        name = str(b.get("name", "") or "").strip()
        # 2026-12-04：执行口再拦一遍。计划层已剔过一次，但计划可能是旧版本
        # 落的盘（或手改过），只要名字在黑名单里就绝不生成市场买单。
        if name and name in never:
            emit(f"拒绝下买单：{name} 属于不可买入清单（兑换专用料/兑换品），跳过")
            continue
        buy.append(b)
    if relax_pct is None:
        relax_pct = int(plan.get("relax_pct") or 0)
    # 2026-12-04：价格上限要在剔除黑名单**之后**再算——否则会为买不到的东西
    # 白跑一次动态价窗口查询（单测里就是 50 秒的等待）。
    caps = resolve_price_caps([str(b.get("name", "")) for b in buy if b.get("name")],
                              cfg, log=log, relax_pct=int(relax_pct or 0))
    buy_list = []
    for b in buy:
        name = str(b.get("name", "") or "").strip()
        if not name:
            continue
        qty = max(1, int(b.get("qty", 1) or 1))
        buy_list.append({
            "name": name,
            "qty": qty,
            "max_unit_price": int(caps.get(name, 0)),
            "obtain": "market",
            "reason": "自定义决策层买入清单",
        })

    # 兑换任务（2026-11-25 接上执行链：用户口径"买后面绑定的兑换默认为执行"）。
    # 兑换以物换物、不占哈夫币预算（converter 里 budget_cost=0），优先级
    # = 买入 − 10，时间轴上才是「买料 → 兑换 → 开工」。
    # （20:26 实跑踩坑：曾经写成 买入+10，队列降序反而兑换先跑，料没到就 blocked，
    #   买入后续才成功但兑换不会回头。见 converter._EXCHANGE_PRIORITY 注释。）
    # 一次确认框只能换 1 组，想要 N 组就发 N 条任务（上限 20 组/次，游戏侧限制）。
    ex_tasks = 0
    for e in plan.get("exchange") or []:
        item = str(e.get("item") or "").strip()
        try:
            groups = int(e.get("groups") or 0)
        except (TypeError, ValueError):
            groups = 0
        if not item or groups <= 0:
            continue
        for _ in range(min(groups, 20)):
            buy_list.append({
                "name": item,
                "qty": 1,
                "max_unit_price": 0,          # 以物换物不花钱，不需要价格上限
                "obtain": "exchange",
                "reason": "兑换（附属买入步骤）",
            })
            ex_tasks += 1

    slots: dict[str, list[dict]] = {}
    for c in plan.get("craft") or []:
        fac_cn = str(c.get("facility_cn") or c.get("facility") or "")
        output = str(c.get("output") or "").strip()
        if not output:
            continue
        mats = mat_index.get((fac_cn, output), [])
        craft_sec = int(c.get("craft_seconds", 0) or 0)
        # 开工窗口：与 planner 每日窗口同口径（近 72h 逐小时均价）。
        # 只作判定信息进任务 payload；是否真的延后由 config
        # custom_craft.respect_windows（advise/enforce）在执行层决定。
        win: dict = {}
        try:
            win = windows.daily_craft_window(output, craft_sec / 3600.0)
        except Exception as exc:  # noqa: BLE001
            win = {"available": False, "note": f"{type(exc).__name__}: {exc}"}
        if win.get("available"):
            starts = "、".join(f"{h:02d}:00" for h in win.get("best_start_hours") or [])
            sells = "、".join(f"{h:02d}:00" for h in win.get("best_sell_hours") or [])
            if win.get("in_window"):
                emit(f"开工窗口 {output}：当前 {win['cur_hour']:02d}:00 处于最佳开工窗口 "
                     f"[{starts}]（完工上架约 [{sells}]）")
            else:
                emit(f"开工窗口 {output}：当前 {win['cur_hour']:02d}:00 不在最佳开工窗口 "
                     f"[{starts}]，最近窗口约 {win['next_start_in_hours']} 小时后"
                     f"（完工上架约 [{sells}]）")
        else:
            emit(f"开工窗口 {output}：无法判定（{win.get('note', '')}），按不限制处理")
        opt = {
            "facility": fac_cn,
            "output": output,
            "output_qty": int(c.get("output_qty", 1) or 1),
            "materials": mats,
            "craft_seconds": craft_sec,
            "window": win,
            # priority=score*1000；采购是 900000，制造必须低于它，否则材料没到
            # 就开工→全部 blocked（2026-11-20 实机踩过）。100→100000 安全。
            "score": 100,
            "confidence": 1.0,
            "notes": "自定义决策层制造目标",
        }
        slots.setdefault(fac_cn, []).append(opt)

    emit(f"自定义计划转换：买入 {len(buy_list) - ex_tasks} 项，制造 "
         f"{sum(len(v) for v in slots.values())} 项，兑换 {ex_tasks} 组"
         + ("（兑换产物已在决策层展开为买入材料）" if ex_tasks else ""))
    return {
        "buy_list": buy_list,
        "slots": slots,
        "material_windows": {},
        "windows": {},
        "plan_fingerprint_source": "custom_layer_plan",
        "generated_at": plan.get("generated_at", time.time()),
    }


def to_tasks(plan: dict, cfg: dict, run_id: str, *,
             candidates: dict | None = None, log=None) -> list:
    """转换并调用现有 converter 生成 Task 列表，完全复用已验证的转换逻辑."""
    from .supervisor.converter import plan_to_tasks

    sp = build_supervisor_plan(plan, cfg, candidates=candidates, log=log)
    tasks = plan_to_tasks(sp, run_id, dry_run=False)
    return tasks
