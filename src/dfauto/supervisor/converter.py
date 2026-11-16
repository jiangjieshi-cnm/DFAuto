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
        "reason": str(_get(need, "reason", "") or ""),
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


def plan_to_tasks(plan: Any, run_id: str, *, dry_run: bool = True,
                  task_id_factory=new_id) -> list[Task]:
    """把 Plan 无损转换为 Task 列表；5A 仅允许 dry_run=True。"""
    if not dry_run:
        raise SupervisorScopeError("5A/5B 离线实现不接受 dry_run=False 的 Plan 转换")
    if not run_id:
        raise ValueError("run_id 不能为空")
    fp = plan_fingerprint(plan)
    tasks: list[Task] = []

    # 1) 采购/材料需求（保留完整字段）
    for idx, need in enumerate(_get(plan, "buy_list", []) or []):
        c = _canonical_need(need)
        if not c["name"]:
            continue
        tasks.append(Task(
            task_id=task_id_factory("task"), run_id=run_id, kind=TaskKind.BUY,
            payload={**c, "plan_fingerprint": fp},
            priority=0, depends_on=[], mutex_group="balance",
            risk_level=RiskLevel.SUBMIT,
            budget_cost=c["max_unit_price"] * max(1, c["qty"]),
            dedupe_key=f"{fp}:buy:{c['name']}:{idx}",
        ))

    # 2) 制造任务（按 slots 顺序；保留数量/材料/耗时/收益/评分/完整 option 快照）
    occurrence: dict[tuple[str, str], int] = {}
    for fac, opts in (_get(plan, "slots", {}) or {}).items():
        for opt in (opts or []):
            c = _canonical_option(opt)
            if not c["output"]:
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
