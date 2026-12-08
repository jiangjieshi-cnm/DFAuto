# -*- coding: utf-8 -*-
"""planner 单元测试（无网络依赖，假 quotes + 内存价格库）。

既可用 pytest 运行，也可直接 ``python tests/test_planner.py``（自带 assert 与 main）。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from dfauto.market import PriceStore  # noqa: E402
from dfauto.market.sources import norm_name  # noqa: E402
from dfauto.models import CraftOption, ItemQuote  # noqa: E402
from dfauto.planner import (  # noqa: E402
    _eval_recipe,
    build_plan,
    load_recipes,
)
from dfauto.planner import _clamp  # noqa: E402


def _q(name: str, price: int, **kw) -> ItemQuote:
    return ItemQuote(name=name, price=price, source="test", ts=time.time(), **kw)


def _quotes() -> dict[str, ItemQuote]:
    """构造一个可手算的小行情集。"""
    qs = [
        _q(".300 BLK TTV", 2000, change_7d=10.0, change_30d=20.0),
        _q("高级燃料", 0),                      # 禁止交易：无直接价，只能兑换
        _q("航天冷却剂", 100000, change_7d=-5.0, change_30d=-10.0),
        _q("盒装挂耳咖啡", 30000),
        _q("海盗弯刀", 10000),
        _q("A产物", 5000),
        _q("B产物", 20000),
        _q("C产物", 5000),
        _q("X材料", 1000),
        _q("Y材料", 2000),
        _q("Z材料", 500),
        _q("无价产物", 0),
    ]
    return {norm_name(q.name): q for q in qs}


def _recipes() -> list[dict]:
    return [
        {   # 材料成本 1000*2=2000；毛收入 5000*10=50000；手续费 6500；利润 41500
            "facility": "workbench", "output": "A产物", "output_qty": 10,
            "materials": [{"name": "X材料", "qty": 2, "unit_price": 900}],
            "craft_seconds": 3600, "required_level": 1, "confidence": 1.0,
        },
        {   # 材料成本 2000*3=6000；毛收入 20000*2=40000；手续费 5200；利润 28800
            "facility": "workbench", "output": "B产物", "output_qty": 2,
            "materials": [{"name": "Y材料", "qty": 3, "unit_price": 1800}],
            "craft_seconds": 3600, "required_level": 1, "confidence": 1.0,
        },
        {   # TTV：材料 高级燃料(兑换 40000/4=10000) + 航天冷却剂 100000 = 110000
            "facility": "workbench", "output": ".300 BLK TTV", "output_qty": 100,
            "materials": [{"name": "高级燃料", "qty": 1, "unit_price": 0},
                          {"name": "航天冷却剂", "qty": 1, "unit_price": 0}],
            "craft_seconds": 28800, "required_level": 3, "confidence": 1.0,
        },
        {   # 缺价兜底：Z材料 无行情，用配方快照 500
            "facility": "pharmacy", "output": "C产物", "output_qty": 1,
            "materials": [{"name": "Z材料", "qty": 2, "unit_price": 500}],
            "craft_seconds": 7200, "required_level": 1, "confidence": "high",
        },
        {   # 等级不足：应被过滤
            "facility": "armory", "output": "B产物", "output_qty": 1,
            "materials": [{"name": "X材料", "qty": 1, "unit_price": 1000}],
            "craft_seconds": 3600, "required_level": 9, "confidence": 1.0,
        },
        {   # 无售价：应被过滤
            "facility": "tech", "output": "无价产物", "output_qty": 1,
            "materials": [{"name": "X材料", "qty": 1, "unit_price": 1000}],
            "craft_seconds": 3600, "required_level": 1, "confidence": 1.0,
        },
    ]


def _exchange_map() -> dict[str, dict]:
    return {
        norm_name("高级燃料"): {
            "output": "高级燃料", "output_qty": 4,
            "materials": [{"name": "盒装挂耳咖啡", "qty": 1},
                          {"name": "海盗弯刀", "qty": 1}],
            "confidence": "medium", "source": "test",
        }
    }


def _cfg() -> dict:
    return {
        "market": {"sell_discount": 0.98, "fee_rate": 0.13},
        "planner": {
            "priority_items": [".300 BLK TTV"],
            "priority_boost": 1.35,
            "min_profit_per_hour": 0,
            "max_candidates": 60,
            "facility_slots": {"workbench": 3, "pharmacy": 2},
            "facility_levels": {"workbench": 3, "pharmacy": 3, "armory": 3, "tech": 3},
            "target_margin": 0.25,
        },
    }


def _find(plan, output: str) -> CraftOption | None:
    return next((o for o in plan.options if norm_name(o.output) == norm_name(output)), None)


# ---------------------------------------------------------------------------
# 成本 / 利润
# ---------------------------------------------------------------------------
def test_cost_and_profit_formula():
    plan = build_plan(_quotes(), store=None, cfg=_cfg(),
                      recipes=_recipes(), exchanges=_exchange_map())
    a = _find(plan, "A产物")
    assert a is not None, "A产物 应通过过滤"
    # 售价=5000*0.98=4900，毛收入=49000，手续费=6370，成本=2000，利润=40630
    assert a.sell_price == 4900
    assert a.gross == 49000
    assert a.material_cost == 2000
    assert a.profit == 40630
    assert abs(a.profit_per_hour - 40630) < 1e-6
    b = _find(plan, "B产物")
    assert b is not None
    assert b.material_cost == 6000
    assert b.profit == int(round(20000 * 2 * 0.98 - 20000 * 2 * 0.98 * 0.13 - 6000))
    assert b.profit == 28104


def test_exchange_takes_min_of_direct_and_exchange():
    quotes = _quotes()
    # 直接买价 12000 > 兑换成本 (30000+10000)/4=10000 → 应取 10000
    quotes[norm_name("高级燃料")] = _q("高级燃料", 12000)
    plan = build_plan(quotes, store=None, cfg=_cfg(),
                      recipes=_recipes(), exchanges=_exchange_map())
    ttv = _find(plan, ".300 BLK TTV")
    assert ttv is not None
    fuel = next(m for m in ttv.materials if m.name == "高级燃料")
    assert fuel.unit_price == 10000, f"应取兑换成本 10000，实际 {fuel.unit_price}"
    assert fuel.obtain == "exchange"
    # 直接买价更便宜时取直接买价
    quotes[norm_name("高级燃料")] = _q("高级燃料", 8000)
    plan2 = build_plan(quotes, store=None, cfg=_cfg(),
                       recipes=_recipes(), exchanges=_exchange_map())
    fuel2 = next(m for m in _find(plan2, ".300 BLK TTV").materials if m.name == "高级燃料")
    assert fuel2.unit_price == 8000 and fuel2.obtain == "market"


def test_missing_price_fallback_lowers_confidence():
    quotes = _quotes()
    quotes.pop(norm_name("Z材料"), None)              # Z材料无行情
    plan = build_plan(quotes, store=None, cfg=_cfg(),
                      recipes=_recipes(), exchanges=_exchange_map())
    pharmacy_a = next(o for o in plan.options if o.facility == "pharmacy")
    z = next(m for m in pharmacy_a.materials if m.name == "Z材料")
    assert z.unit_price == 500, "缺价材料应使用配方快照 unit_price 兜底"
    assert z.obtain == "estimate"
    assert pharmacy_a.confidence < 0.95, "缺价兜底必须降低 confidence"
    assert any("兜底" in n for n in pharmacy_a.notes)


def test_unknown_material_cost_excluded_from_slots():
    quotes = _quotes()
    quotes.pop(norm_name("Z材料"), None)
    recipes = _recipes()
    for r in recipes:
        if any(m["name"] == "Z材料" for m in r["materials"]):
            r["materials"][0]["unit_price"] = 0          # 彻底无价
    plan = build_plan(quotes, store=None, cfg=_cfg(), recipes=recipes,
                      exchanges=_exchange_map())
    slots = [o for opts in plan.slots.values() for o in opts]
    assert all(not any(m.name == "Z材料" for m in o.materials) for o in slots), \
        "价格完全缺失的配方不得分配生产槽"


# ---------------------------------------------------------------------------
# 排序 / priority / 过滤
# ---------------------------------------------------------------------------
def test_ranking_priority_and_filters():
    plan = build_plan(_quotes(), store=None, cfg=_cfg(),
                      recipes=_recipes(), exchanges=_exchange_map())
    outputs = [norm_name(o.output) for o in plan.options]
    assert norm_name("无价产物") not in outputs, "无售价配方应被过滤"
    # 等级不足的 armory/B产物 被过滤（armory 无其他候选）
    assert "armory" not in plan.slots or all(
        o.required_level <= 3 for o in plan.slots["armory"])
    # TTV 命中 priority → 强制置顶
    assert plan.options[0].output == ".300 BLK TTV", "priority 命中必须置顶"
    assert any("priority" in n for n in plan.options[0].notes)
    # 按小时利润 TTV 不是第一（B产物 28800/h > TTV 约 7209/h）
    pph = sorted(plan.options, key=lambda o: -o.profit_per_hour)
    assert pph[0].output == "A产物"
    assert plan.options[0] is not pph[0], "置顶不等于最赚（报告需说明）"


def test_slots_and_buy_list():
    plan = build_plan(_quotes(), store=None, cfg=_cfg(),
                      recipes=_recipes(), exchanges=_exchange_map())
    assert plan.slots, "应分配生产槽"
    for fac, opts in plan.slots.items():
        assert len(opts) <= _cfg()["planner"]["facility_slots"].get(fac, 0)
        assert all(o.facility == fac for o in opts)
    assert plan.buy_list, "生产槽有材料，应有采购清单"
    for need in plan.buy_list:
        assert need.qty > 0 and need.max_unit_price >= 0
        assert need.reason, "采购建议必须有可解释算法说明"
    # 兑换材料应标 exchange 并带兑换链
    exchange_needs = [n for n in plan.buy_list if n.obtain == "exchange"]
    assert exchange_needs, "高级燃料应走兑换"
    assert any("盒装挂耳咖啡" in n.reason for n in exchange_needs)


def test_report_contains_ttv_conclusion_and_no_fake_prices():
    plan = build_plan(_quotes(), store=None, cfg=_cfg(),
                      recipes=_recipes(), exchanges=_exchange_map())
    md = plan.report_md
    assert "# 三角洲行动" in md
    assert "数据源与时间" in md
    assert "Top15" in md
    assert ".300 BLK TTV 专项结论" in md
    assert "是否真的最赚" in md
    assert "建议采购清单" in md
    assert "风险提示" in md
    # 缺失价格不得编造：缺价项显示“缺失”
    assert "缺失" in md


# ---------------------------------------------------------------------------
# 趋势分（价格库历史）
# ---------------------------------------------------------------------------
def test_trend_score_with_store_history():
    quote_name = "A产物"
    store = PriceStore(":memory:")
    now = time.time()
    # 30 天历史：现价 5000 处于低位（近期下跌）
    for i in range(30):
        price = 9000 - i * 130
        store.record_quote(quote_name, max(price, 4000), ts=now - (29 - i) * 86400)
    quotes = _quotes()
    quotes[norm_name(quote_name)] = _q(quote_name, 5000)
    plan_hist = build_plan(quotes, store=store, cfg=_cfg(),
                           recipes=_recipes(), exchanges=_exchange_map())
    a_hist = _find(plan_hist, quote_name)
    # 价格接近 30 日低位 → 保值分偏高
    assert a_hist.trend_score > 0.55, f"低位时应高于中性，实际 {a_hist.trend_score}"
    store.close()


def test_trend_score_fallback_to_zxfps_changes():
    plan = build_plan(_quotes(), store=None, cfg=_cfg(),
                      recipes=_recipes(), exchanges=_exchange_map())
    ttv = _find(plan, ".300 BLK TTV")   # change_7d=10%, change_30d=20% → 高分位=低分
    assert ttv.trend_score < 0.5
    heat = _find(plan, "A产物")         # A产物无涨跌 → 中性 0.5
    assert abs(heat.trend_score - 0.5) < 1e-6


# ---------------------------------------------------------------------------
# 配方加载
# ---------------------------------------------------------------------------
def test_load_recipes_real_files():
    recipes, meta = load_recipes()
    assert len(recipes) >= 200, f"配方数量异常: {len(recipes)}"
    assert meta["origins"].get("oss", 0) >= 200
    ttv = next(r for r in recipes if r["output"] == ".300 BLK TTV")
    assert ttv["facility"] == "workbench"
    assert ttv["output_qty"] == 120
    assert ttv["craft_seconds"] == 28800
    mats = {norm_name(m["name"]): m["qty"] for m in ttv["materials"]}
    assert norm_name("高级燃料") in mats and norm_name("航天冷却剂") in mats


def test_norm_name_aliases():
    assert norm_name(".300BLK TTV") == ".300 BLK TTV"
    assert norm_name(".300 BLK TTV*") == ".300 BLK TTV"
    assert norm_name(" .300 BLK TTV ") == ".300 BLK TTV"
    assert norm_name("金.300BLK") == ".300 BLK TAC-TX"
    assert norm_name("高级燃料（军需处兑换）") == "高级燃料"
    # 安全策略：裸 ".300BLK" 名称不映射到任何弹种——
    # 5 级既有 TTV 又有 TAC-TX，zxfps 制造接口也把 TAC-TX/FMJ/V-Max 都写成 ".300BLK"，
    # 名称级映射会造成张冠李戴；只能用物品 id（ammo.py）区分。
    assert norm_name(".300BLK") == ".300BLK"
    assert norm_name(".300BLK (5级)") == ".300BLK"


def test_daily_window_slot_priority():
    """每日窗口标的（精英防弹背心）必须被置顶到防具台的第一个生产槽."""
    from dfauto.models import Plan
    from dfauto.planner import _apply_window_slots

    def _opt(fac, out, pph):
        return CraftOption(facility=fac, output=out, output_qty=1, materials=[],
                           craft_seconds=28800, sell_price=100000, fee_rate=0.13,
                           profit=int(pph * 8), profit_per_hour=pph)

    hmp = _opt("armory", "HMP特勤防弹衣", 4000)
    vest = _opt("armory", "精英防弹背心", 5000)
    plan = Plan(generated_at=0, quotes={}, options=[vest, hmp],
                slots={"armory": [hmp]}, buy_list=[], report_md="", warnings=[])
    plan.windows["精英防弹背心"] = {"data": {
        "available": True, "craft_hours": 8.0,
        "best_schedule": [{"craft_hour": 7, "sell_hour": 15, "output_price": 1,
                           "material_cost": 1, "profit": 1}],
    }}
    _apply_window_slots(plan, {}, [vest, hmp], {"armory": 2},
                        {"daily_window_targets": ["精英防弹背心"],
                         "daily_window_priority": True})
    assert plan.slots["armory"][0].output == "精英防弹背心"
    assert len(plan.slots["armory"]) <= 2, plan.slots
    assert plan.windows["精英防弹背心"].get("slot_note"), "应写入窗口排产说明"
    assert any("精英防弹背心" in w for w in plan.warnings)
    # 关掉开关时不应改动槽位
    plan2 = Plan(generated_at=0, quotes={}, options=[vest, hmp],
                 slots={"armory": [hmp]}, buy_list=[], report_md="", warnings=[])
    _apply_window_slots(plan2, {}, [vest, hmp], {"armory": 2},
                        {"daily_window_targets": ["精英防弹背心"],
                         "daily_window_priority": False})
    assert [o.output for o in plan2.slots["armory"]] == ["HMP特勤防弹衣"]


# ---------------------------------------------------------------------------
# 停用设施 / 设施锁 / 材料价格上限（2026-11-20 用户需求）
# ---------------------------------------------------------------------------
def _lock_quotes() -> dict[str, ItemQuote]:
    return {norm_name(q.name): q for q in (
        _q("产物甲", 100000), _q("产物乙", 120000),
        _q("材料甲", 9000), _q("材料乙", 5000),
        _q("技术产物", 200000), _q("技术材料", 40000),
    )}


def _lock_recipes() -> list[dict]:
    return [
        {   # 锁定标的：净收入 85,260 − 材料 18,000 = 67,260
            "facility": "pharmacy", "output": "产物甲", "output_qty": 1,
            "materials": [{"name": "材料甲", "qty": 2, "unit_price": 0}],
            "craft_seconds": 28800, "required_level": 1, "confidence": 1.0,
        },
        {   # 评分更高（利润 97,312），但被锁定排除
            "facility": "pharmacy", "output": "产物乙", "output_qty": 1,
            "materials": [{"name": "材料乙", "qty": 1, "unit_price": 0}],
            "craft_seconds": 28800, "required_level": 1, "confidence": 1.0,
        },
        {   # 技术中心：必须整台不排产，材料也不进采购清单
            "facility": "tech", "output": "技术产物", "output_qty": 1,
            "materials": [{"name": "技术材料", "qty": 3, "unit_price": 0}],
            "craft_seconds": 3600, "required_level": 1, "confidence": 1.0,
        },
    ]


def _lock_cfg() -> dict:
    return {
        "market": {"sell_discount": 0.98, "fee_rate": 0.13},
        "planner": {
            "priority_items": [], "min_profit_per_hour": 0, "max_candidates": 60,
            "facility_slots": {"pharmacy": 1, "tech": 1},
            "facility_levels": {"pharmacy": 3, "tech": 3},
            "disabled_facilities": ["tech"],
            "facility_locks": {"pharmacy": "产物甲"},
            "min_batch_profit": 1000,
            "material_price_caps": {"材料甲": 9500},
            "target_margin": 0.25,
        },
    }


def test_disabled_facility_lock_and_price_caps():
    plan = build_plan(_lock_quotes(), store=None, cfg=_lock_cfg(),
                      recipes=_lock_recipes(), exchanges={})
    # 1) 停用设施既不排产也不进候选
    assert "tech" not in plan.slots
    assert all(o.facility != "tech" for o in plan.options)
    # 2) 制药台锁定独占：只能出现锁定产物
    assert [o.output for o in plan.slots["pharmacy"]] == ["产物甲"]
    # 3) 采购清单只含「实际排产」的材料：技术材料消失、未排产的产物乙材料也消失
    names = {n.name for n in plan.buy_list}
    assert names == {"材料甲"}, plan.buy_list
    # 4) 手工价格上限覆盖按利润率推导值
    need = plan.buy_list[0]
    assert need.max_unit_price == 9500
    assert "手工设定" in need.reason
    assert any("已停用设施" in w for w in plan.warnings)
    assert any("设施锁定" in w for w in plan.warnings)


def test_lock_respects_min_batch_profit():
    cfg = _lock_cfg()
    cfg["planner"]["min_batch_profit"] = 100000          # 高于 67,260
    plan = build_plan(_lock_quotes(), store=None, cfg=cfg,
                      recipes=_lock_recipes(), exchanges={})
    assert "pharmacy" not in plan.slots, "利润低于底线时锁定标的应停工"
    assert not plan.buy_list
    assert any("低于底线" in w for w in plan.warnings)


def test_over_cap_material_not_purchased():
    """现价超过手工上限的材料：不生成采购任务（避免下单即被闸门拒、白跑交易行）."""
    quotes = _lock_quotes()
    quotes[norm_name("材料甲")] = _q("材料甲", 12000)      # 上限 9,500
    plan = build_plan(quotes, store=None, cfg=_lock_cfg(),
                      recipes=_lock_recipes(), exchanges={})
    assert not plan.buy_list, plan.buy_list
    assert any("本轮不生成采购任务" in w for w in plan.warnings)


def test_converter_skips_disabled_facility():
    from types import SimpleNamespace

    from dfauto.supervisor.converter import plan_to_tasks

    plan = SimpleNamespace(
        slots={"tech": [SimpleNamespace(facility="tech", output="技术产物",
                                       output_qty=1, materials=[])],
               "pharmacy": []},
        buy_list=[], sell_list=[])
    tasks = plan_to_tasks(plan, "run_lock_test", disabled_facilities=["技术中心"])
    assert tasks == [], "停用设施不应生成任何任务"


def test_saved_plan_keeps_craft_materials():
    """plan.json 的 slots 必须保留 materials/craft_seconds。

    2026-11-20 14:18 实跑：slots 只写 output/facility/score，执行侧从
    plan.json 重建任务后 materials=[]、craft_seconds=0，制造一律
    「提交后验证失败」。这条用例锁死该回归。
    """
    import json
    import tempfile

    from dfauto.models import CraftOption, Material, Plan
    from dfauto.planner import save_plan
    from dfauto.supervisor.converter import plan_to_tasks

    opt = CraftOption(
        facility="pharmacy", output="战地医疗箱", output_qty=1,
        materials=[Material(name="无菌敷料包", qty=2, unit_price=30000),
                   Material(name="听诊器", qty=1, unit_price=16000)],
        craft_seconds=28800, sell_price=178000, fee_rate=0.13,
        profit=60000, profit_per_hour=7500.0, score=0.8, confidence=0.9,
    )
    plan = Plan(generated_at=1.0, quotes={}, options=[opt],
                slots={"pharmacy": [opt]}, buy_list=[], report_md="", warnings=[])
    with tempfile.TemporaryDirectory() as td:
        pj = Path(td) / "plan.json"
        save_plan(plan, pj, Path(td) / "report.md")
        data = json.loads(pj.read_text(encoding="utf-8"))
        slot = data["slots"]["pharmacy"][0]
        assert slot["craft_seconds"] == 28800, slot
        assert len(slot["materials"]) == 2, slot
        tasks = plan_to_tasks(data, "run_reload_test")
        craft = [t for t in tasks if t.kind.value == "craft"]
        assert len(craft) == 1, tasks
        p = craft[0].payload
        assert p["craft_seconds"] == 28800, p
        assert len(p["materials"]) == 2, p


# ---------------------------------------------------------------------------
# 自带 runner（无 pytest 时直接用）
# ---------------------------------------------------------------------------
def _run_all() -> int:
    tests = [(name, fn) for name, fn in sorted(globals().items())
             if name.startswith("test_") and callable(fn)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"FAIL {name}: {type(exc).__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(_run_all())


