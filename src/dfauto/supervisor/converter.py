"""阶段 5A：Plan → Task 无损转换。

要求（用户 5A §5.1）：保留业务类型、数量、材料需求、预算、优先级、依赖、去重标识；
不得像旧 ``automation._task_queue`` 一样压缩成 ``(facility, item)`` 丢失信息。

实现方式：每个 Task 的 payload 同时保存结构化字段与完整 ``option`` 快照；
``plan_fingerprint`` 对计划内容做规范化哈希（不含时间戳），保证同一计划重复转换得到
稳定的 dedupe_key（重复入队可被队列拒绝）。
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import asdict, is_dataclass
from typing import Any, Iterable

from .models import (
    RiskLevel,
    SupervisorScopeError,
    Task,
    TaskKind,
    new_id,
)

__all__ = ["plan_fingerprint", "plan_to_tasks", "conversion_summary"]

#: 采购/兑换任务的排队优先级。
#:
#: 队列按 ``-priority`` 排序，而制造任务的优先级是 ``score*1000``（≤1000）。
#: 若采购仍用 0，**制造会先于采购执行**，于是每次都报「材料不足」——
#: 2026-11-20 00:18 实跑即 7 个制造任务全部因此 blocked。
#: 这里把采购/兑换抬到制造之上：先补材料，再开工。
_BUY_PRIORITY = 900_000

#: 兑换（以物换物）的排队优先级。
#:
#: **必须低于买入、高于制造**：兑换要用的兑换材料（挂耳咖啡、海盗弯刀、可编程
#: 处理器…）本身是买来的。2026-11-25 20:26 实跑踩坑——当时写成
#: ``_BUY_PRIORITY + 10``，队列按 ``-priority`` 降序，兑换反而排在买入**之前**：
#: 先跑兑换时料还没买 → 按钮显示「一键补齐」→ blocked；随后买入才成功，
#: 但兑换任务已经结束不会回头，于是整轮「买了、没换、开不了工」。
#:
#: 现在固定 买入(900000) > 兑换(899990) > 制造(score*1000 ≤ 1000000 但实际 100000)。
#: 不设 ``depends_on``：买入因价格上限 blocked 时，仓库里可能本来就有兑换料
#: （用户捡回来的），兑换仍应尝试一次。
_EXCHANGE_PRIORITY = _BUY_PRIORITY - 10


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _plain(obj: Any) -> Any:
    """把 dataclass/对象转成可 JSON 化的 dict（不丢字段）。"""
    if is_dataclass(obj):
        return asdict(obj)
    if isinstance(obj, dict):
        return {str(k): _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(v) for v in obj]
    return obj


def _canonical_option(opt: Any) -> dict:
    return {
        "facility": str(_get(opt, "facility", "") or ""),
        "output": str(_get(opt, "output", "") or ""),
        "output_qty": int(_get(opt, "output_qty", 1) or 1),
        "materials": _plain(list(_get(opt, "materials", []) or [])),
        "craft_seconds": int(_get(opt, "craft_seconds", 0) or 0),
        "sell_price": int(_get(opt, "sell_price", 0) or 0),
        "fee_rate": float(_get(opt, "fee_rate", 0.0) or 0.0),
        "profit": int(_get(opt, "profit", 0) or 0),
        "profit_per_hour": float(_get(opt, "profit_per_hour", 0.0) or 0.0),
        "trend_score": float(_get(opt, "trend_score", 0.0) or 0.0),
        "score": float(_get(opt, "score", 0.0) or 0.0),
        "confidence": float(_get(opt, "confidence", 0.0) or 0.0),
        "required_level": int(_get(opt, "required_level", 0) or 0),
        "notes": list(_get(opt, "notes", []) or []),
    }


def _canonical_need(need: Any) -> dict:
    return {
        "name": str(_get(need, "name", "") or ""),
        "qty": int(_get(need, "qty", 1) or 1),
        "max_unit_price": int(_get(need, "max_unit_price", 0) or 0),
        "obtain": str(_get(need, "obtain", "market") or "market"),
        "via": list(_get(need, "via", []) or []),
        # 兑换原料明细（诊断/证据用；实际买入已由 planner 展开为独立 buy 任务）
        "exchange_materials": [
            {"name": str(m.get("name") or ""),
             "qty": int(m.get("qty") or 1),
             "for_exchange": str(m.get("for_exchange") or "")}
            for m in (_get(need, "exchange_materials", []) or [])
            if isinstance(m, dict)
        ],
        "reason": str(_get(need, "reason", "") or ""),
    }


def _norm_item(value: Any) -> str:
    return "".join(str(value or "").split())


def _material_window(plan: Any, name: str) -> dict:
    """取某材料的「低价买入窗口」摘要（数据来自 planner.material_windows）。

    与每日窗口（``plan.windows``）同一套口径：zxfps 近 72h 逐小时均价。
    买入是即时的、没有制造耗时，所以这里不排 best_schedule，只给
    「现在是否处于低价时段 / 下一个低价时段还有几小时 / 相对中位能省多少」。
    仅作信息记录进任务 payload 与日志；硬闸门仍是 max_unit_price。
    """
    table = _get(plan, "material_windows", {}) or {}
    key = _norm_item(name)
    data: dict | None = None
    for k, v in table.items():
        if not isinstance(v, dict):
            continue
        nk = _norm_item(k)
        if nk == key or (key and key in nk) or (nk and nk in key):
            data = v
            break
    if not data:
        return {"available": False, "note": "无逐小时数据"}
    if not data.get("available"):
        return {"available": False, "note": str(data.get("note") or "无逐小时数据")}
    hours = sorted(int(h) for h in (data.get("cheapest_hours") or []))
    now_h = time.localtime().tm_hour
    in_window = now_h in hours
    next_in = None
    if hours and not in_window:
        next_in = min(((h - now_h) % 24) for h in hours)
    return {
        "available": True,
        "now_hour": now_h,
        "in_window": in_window,
        "cheapest_hours": hours,
        "next_window_in_hours": next_in,
        "median": int(round(float(data.get("median") or 0))),
        "min": int(round(float(data.get("min") or 0))),
        "save_pct": round(float(data.get("save_pct") or 0), 4),
        "advice": ("当前处于低价时段" if in_window else
                   f"低价时段 {'、'.join(f'{h:02d}:00' for h in hours)}，约 {next_in} 小时后"),
    }


def _canonical_sell(item: Any) -> dict:
    if isinstance(item, str):
        return {"name": item, "qty": 1, "unit_price": 0, "min_unit_price": 0}
    return {
        "name": str(_get(item, "name", "") or ""),
        "qty": int(_get(item, "qty", 1) or 1),
        "unit_price": int(_get(item, "unit_price", 0) or 0),
        "min_unit_price": int(_get(item, "min_unit_price", 0) or 0),
    }


def _canonical_plan(plan: Any) -> dict:
    slots_raw = _get(plan, "slots", {}) or {}
    slots = {str(fac): [_canonical_option(o) for o in (opts or [])]
             for fac, opts in slots_raw.items()}
    buy = [_canonical_need(n) for n in (_get(plan, "buy_list", []) or [])]
    sell = [_canonical_sell(s) for s in (_get(plan, "sell_list", []) or [])]
    if not slots:
        slots = {"": [_canonical_option(o) for o in (_get(plan, "options", []) or [])]}
    return {"slots": slots, "buy_list": buy, "sell_list": sell}


def plan_fingerprint(plan: Any) -> str:
    payload = json.dumps(_canonical_plan(plan), ensure_ascii=False, sort_keys=True,
                         default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _material_cost(opt: Any) -> int:
    total = 0
    for m in (_get(opt, "materials", []) or []):
        qty = int(_get(m, "qty", 0) or 0)
        price = int(_get(m, "unit_price", 0) or 0)
        total += qty * price
    return max(0, total)


_exchange_dept_cache: dict[str, str] | None = None

#: 设施别名归一（配置里写「技术中心」或 ``tech`` 都认）
_FAC_ALIAS = {
    "技术中心": "tech", "技术": "tech", "tech": "tech",
    "工作台": "workbench", "workbench": "workbench", "work": "workbench",
    "制药台": "pharmacy", "pharmacy": "pharmacy",
    "防具台": "armory", "装甲台": "armory", "armory": "armory",
}


def _norm_fac(value: Any) -> str:
    s = str(value or "").strip()
    return _FAC_ALIAS.get(s.lower(), _FAC_ALIAS.get(s, s.lower()))


def _configured_disabled() -> set[str]:
    """读配置里的 ``planner.disabled_facilities``（读不到就当没有）。"""
    try:
        from dfauto import config as config_mod  # noqa: PLC0415

        raw = (config_mod.load().get("planner") or {}).get("disabled_facilities") or []
    except Exception:  # noqa: BLE001
        return set()
    return {_norm_fac(x) for x in raw if str(x).strip()}


def _exchange_departments() -> dict[str, str]:
    """物品名 -> 兑换部门。读 ``data/exchanges.json``；读不到返回空表（不猜）。"""
    global _exchange_dept_cache
    if _exchange_dept_cache is not None:
        return _exchange_dept_cache
    table: dict[str, str] = {}
    try:
        from dfauto import config as config_mod  # noqa: PLC0415 - 避免模块级循环导入

        raw = json.loads((config_mod.DATA / "exchanges.json").read_text(encoding="utf-8"))
        for item in (raw.get("items") or []):
            output = str(item.get("output") or "").strip()
            dept = str(item.get("department") or "").strip()
            # 兑换表里有的条目把「非兑换：局内产出…」写在 department 字段，
            # 这种不能当部门名用（会把玩家带到错误的商店）。
            if not dept.endswith("部门") or len(dept) > 6:
                continue
            if output and dept:
                table[output] = dept
    except Exception:  # noqa: BLE001 - 兑换表缺失只降级为「无部门信息」
        table = {}
    _exchange_dept_cache = table
    return table


def plan_to_tasks(plan: Any, run_id: str, *, dry_run: bool = True,
                  task_id_factory=new_id,
                  disabled_facilities: Iterable[str] | None = None) -> list[Task]:
    """把 Plan 无损转换为 Task 列表。

    ``dry_run`` 仅作记录（任务本身不含提交权限）；真实/干跑由 runtime 与
    Service 层闸门决定，转换阶段不再拒绝非 dry-run。

    ``disabled_facilities`` 为空时读 ``planner.disabled_facilities``：停用设施
    的制造任务**不生成**（不是生成后再阻塞），避免占队列、占预算。
    """
    if not run_id:
        raise ValueError("run_id 不能为空")
    disabled = ({_norm_fac(x) for x in disabled_facilities}
                if disabled_facilities is not None else _configured_disabled())
    fp = plan_fingerprint(plan)
    tasks: list[Task] = []

    # 1) 采购/材料需求（保留完整字段）
    #
    # 2026-11-20 实跑暴露：``obtain == "exchange"`` 的材料（高级燃料/钛合金）
    # 仍被当成 BUY 去交易行搜，必然 not_found。兑换品只能走军需处以物换物，
    # 这里按 exchanges.json 里的部门信息改发 EXCHANGE 任务；查不到部门则
    # 发一个 department="" 的任务，由适配器判定为 blocked（不猜、不乱点）。
    for idx, need in enumerate(_get(plan, "buy_list", []) or []):
        c = _canonical_need(need)
        if not c["name"]:
            continue
        max_total = c["max_unit_price"] * max(1, c["qty"])
        window = _material_window(plan, c["name"])
        if c["obtain"] == "exchange":
            tasks.append(Task(
                task_id=task_id_factory("task"), run_id=run_id, kind=TaskKind.EXCHANGE,
                payload={**c, "department": _exchange_departments().get(c["name"], ""),
                         "window": window,
                         "max_total": max_total, "plan_fingerprint": fp},
                priority=_EXCHANGE_PRIORITY, depends_on=[], mutex_group="balance",
                risk_level=RiskLevel.SUBMIT,
                budget_cost=0,  # 以物换物，不占哈夫币预算
                dedupe_key=f"{fp}:exchange:{c['name']}:{idx}",
            ))
            continue
        tasks.append(Task(
            task_id=task_id_factory("task"), run_id=run_id, kind=TaskKind.BUY,
            payload={**c, "window": window, "plan_fingerprint": fp},
            priority=_BUY_PRIORITY, depends_on=[], mutex_group="balance",
            risk_level=RiskLevel.SUBMIT,
            budget_cost=max_total,
            dedupe_key=f"{fp}:buy:{c['name']}:{idx}",
        ))

    # 2) 制造任务（按 slots 顺序；保留数量/材料/耗时/收益/评分/完整 option 快照）
    occurrence: dict[tuple[str, str], int] = {}
    for fac, opts in (_get(plan, "slots", {}) or {}).items():
        for opt in (opts or []):
            c = _canonical_option(opt)
            if not c["output"]:
                continue
            facility = c["facility"] or str(fac)
            if _norm_fac(facility) in disabled:
                # 停用设施（技术中心）：任务根本不入队
                continue
            key = (str(fac), c["output"])
            occ = occurrence.get(key, 0)
            occurrence[key] = occ + 1
            materials = _plain(list(_get(opt, "materials", []) or []))
            tasks.append(Task(
                task_id=task_id_factory("task"), run_id=run_id, kind=TaskKind.CRAFT,
                payload={
                    "facility": c["facility"] or str(fac),
                    "item": c["output"],
                    "output_qty": c["output_qty"],
                    "materials": materials,
                    "craft_seconds": c["craft_seconds"],
                    "sell_price": c["sell_price"],
                    "fee_rate": c["fee_rate"],
                    "profit": c["profit"],
                    "profit_per_hour": c["profit_per_hour"],
                    "trend_score": c["trend_score"],
                    "score": c["score"],
                    "confidence": c["confidence"],
                    "required_level": c["required_level"],
                    "notes": c["notes"],
                    # 开工窗口判定（自定义决策层会带上；旧 plan 无此字段则为空）
                    "window": _plain(dict(_get(opt, "window", {}) or {})),
                    "option": _plain(opt),  # 完整快照，便于审计/无损校验
                    "plan_fingerprint": fp,
                },
                priority=int(round(c["score"] * 1000)),
                depends_on=[], mutex_group=f"facility:{c['facility'] or fac}",
                risk_level=RiskLevel.SUBMIT,
                budget_cost=_material_cost(opt),
                dedupe_key=f"{fp}:craft:{fac}:{c['output']}:{occ}",
            ))

    # 3) 可选出售清单（Plan 目前无 sell_list 字段；有则保留，不丢）
    for idx, item in enumerate(_get(plan, "sell_list", []) or []):
        c = _canonical_sell(item)
        if not c["name"]:
            continue
        tasks.append(Task(
            task_id=task_id_factory("task"), run_id=run_id, kind=TaskKind.SELL,
            payload={**c, "plan_fingerprint": fp},
            priority=0, mutex_group="market:listing", risk_level=RiskLevel.HIGH,
            budget_cost=0, dedupe_key=f"{fp}:sell:{c['name']}:{idx}",
        ))
    return tasks


def conversion_summary(plan: Any, tasks: Iterable[Task]) -> dict:
    """转换摘要（测试/验收用于核对数量与字段）。"""
    plan_counts = {
        "buy": len(_get(plan, "buy_list", []) or []),
        "craft": sum(len(opts or []) for opts in (_get(plan, "slots", {}) or {}).values()),
        "sell": len(_get(plan, "sell_list", []) or []),
    }
    task_counts: dict[str, int] = {}
    for t in tasks:
        task_counts[t.kind.value] = task_counts.get(t.kind.value, 0) + 1
    return {"plan": plan_counts, "tasks": task_counts,
            "fingerprint": plan_fingerprint(plan)}
