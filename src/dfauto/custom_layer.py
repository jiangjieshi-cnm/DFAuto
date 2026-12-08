"""自定义制造层：用户自选物品 + 填写持有量 → 买 / 换 / 造 计划.

这一层独立于经济计划层与固定制造层，不替换它们的数据。
- 候选：data/recipes_oss.json 中工作台/制药台/防具台配方（技术中心停用）
- 置顶：data/profit_leaders.json 记录的长期收益榜（15 个历史快照累计上榜次数）
- 材料：以 recipes_oss.json 为主表，recipes.json 补 8 条独有配方
- 兑换：钛合金 / 高级燃料按 data/exchanges.json；缺口先由持有量抵扣，再按组展开
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"

FACILITIES = ("workbench", "armory", "pharmacy")
FAC_CN = {"workbench": "工作台", "armory": "防具台", "pharmacy": "制药台"}
CN_FAC = {v: k for k, v in FAC_CN.items()}

EXCHANGE_ITEMS = ("钛合金", "高级燃料", "机械工蜂模型")

# ---------------------------------------------------------------- 备料口径
# 2026-11-25 用户口径（第二版）：
#   * 不按「刚好够造一次」买，按「3 倍单次需求」备料：需要 n → 目标库存 3n，
#     已有 m → 买 3n − m（≤0 就不买）；
#   * 兑换品单独一条线：持有 m ≤ 4 时至少换 1 组（把库存抬到 m+4），
#     超过触发线且 3n 已够就不换；
#   * 兑换需要的材料（挂耳咖啡/海盗弯刀/可编程处理器/能量凝胶）由用户填持有，
#     差多少买多少——这就是「清单出来就会安排买用户所没有的」。
RESERVE_MULT = 3              # 目标库存 = 3 × 单批需求
EXCHANGE_TRIGGER_HOLD = 4     # 兑换品持有 ≤ 4 → 至少换 1 组
EXCHANGE_MAX_GROUPS = 20      # 已不生效（2026-11-25 傍晚用户口径「兑换上限不管」）；保留给旧配置读


def _load(name: str, default: Any = None) -> Any:
    p = DATA / name
    if not p.exists():
        return default
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def _norm(s: str) -> str:
    import re
    import unicodedata
    t = unicodedata.normalize("NFKC", str(s or ""))
    t = t.replace("(全新)", "").replace("全新", "")
    return re.sub(r"[\s\-_/\\.·()（）]", "", t).lower()


@dataclass
class Candidate:
    facility: str
    output: str
    output_qty: int
    craft_seconds: int
    materials: list[dict]
    leader_hits: int = 0
    source: str = "oss"

    @property
    def facility_cn(self) -> str:
        return FAC_CN.get(self.facility, self.facility)

    def to_dict(self) -> dict:
        return {
            "facility": self.facility,
            "facility_cn": self.facility_cn,
            "output": self.output,
            "output_qty": self.output_qty,
            "craft_seconds": self.craft_seconds,
            "materials": [{"name": m.get("name"), "qty": m.get("qty", 1)} for m in self.materials],
            "leader_hits": self.leader_hits,
            "source": self.source,
        }


@dataclass
class LayerInput:
    """用户在界面上填的内容."""
    targets: list[dict] = field(default_factory=list)
    # [{"facility":"workbench","output":"9x39mm BP","qty":1,
    #   "holdings":{"初级子弹生产零件":0,"低级燃料":1,...}}]
    exchange: dict = field(default_factory=dict)
    # {"钛合金":{"hold":2,"max_groups":1,"materials":{"可编程处理器":0,...}},
    #  "高级燃料":{...}}
    buy_overrides: dict[str, int] = field(default_factory=dict)
    # {"材料名": 用户希望本次买入数量}；>=0 时覆盖系统按缺口算出的买入量
    reserve_mult: int = RESERVE_MULT
    # 目标库存 = reserve_mult × 单批需求（默认 3 倍）

    def to_dict(self) -> dict:
        return {"targets": self.targets, "exchange": self.exchange,
                "buy_overrides": self.buy_overrides,
                "reserve_mult": int(self.reserve_mult or RESERVE_MULT)}


def load_candidates() -> dict[str, list[Candidate]]:
    """返回 {设施中文名: [Candidate,...]}，收益榜前列置顶."""
    oss = _load("recipes_oss.json", {}) or {}
    rx = _load("recipes.json", {}) or {}
    leaders = _load("profit_leaders.json", {}) or {}
    hits: dict[str, int] = {}
    for _fac, rows in (leaders.get("facilities") or {}).items():
        for row in rows:
            hits[_norm(row.get("output", ""))] = int(row.get("hits") or 0)

    def make(recipes: list, source: str) -> list[Candidate]:
        out: list[Candidate] = []
        for r in recipes or []:
            fac = r.get("facility")
            if fac not in FACILITIES:
                continue
            out.append(Candidate(
                facility=fac,
                output=r.get("output", ""),
                output_qty=int(r.get("output_qty") or 1),
                craft_seconds=int(r.get("craft_seconds") or 0),
                materials=[{"name": m.get("name"), "qty": int(m.get("qty") or 0)}
                           for m in (r.get("materials") or []) if m.get("name")],
                leader_hits=hits.get(_norm(r.get("output", "")), 0),
                source=source,
            ))
        return out

    by_fac: dict[str, list[Candidate]] = {}
    oss_list = make(oss.get("recipes"), "oss")
    rx_list = make(rx.get("recipes"), "recipes")
    seen = {(c.facility, _norm(c.output)) for c in oss_list}
    merged = list(oss_list)
    for c in rx_list:
        if (c.facility, _norm(c.output)) not in seen:
            merged.append(c)
    for fac in FACILITIES:
        rows = [c for c in merged if c.facility == fac]
        rows.sort(key=lambda c: (-c.leader_hits, c.output))
        by_fac[FAC_CN[fac]] = rows
    return by_fac


def exchange_table() -> dict[str, dict]:
    """返回兑换品 → {materials:[(name,qty)], output_qty}."""
    cfg = _load("exchanges.json", {}) or {}
    items = cfg.get("items") or {}
    table: dict[str, dict] = {}
    if isinstance(items, dict):
        iterable = items.items()
    else:
        iterable = [(x.get("output") or x.get("name"), x) for x in items]
    for name, spec in iterable:
        if name not in EXCHANGE_ITEMS:
            continue
        mats = []
        raw = spec.get("materials") or spec.get("inputs") or []
        if isinstance(raw, dict):
            raw = [{"name": k, "qty": v} for k, v in raw.items()]
        for m in raw:
            mn = m.get("name") if isinstance(m, dict) else str(m)
            mq = m.get("qty", 1) if isinstance(m, dict) else 1
            if mn:
                # buyable：兑换料能不能在交易行买（2026-12-02）
                # 机械工蜂模型的兑换料是「海盗金币 / 高级咖啡豆」，两者都不能交易
                # （高级咖啡豆 tradeable=false、海盗金币无市场价），旧代码会把它们
                # 塞进买入清单 → 交易行搜不到 → not_found 噪声。这里带上标记，
                # 让计划层只对可交易的兑换料下单。
                if isinstance(m, dict):
                    tr = m.get("tradeable")
                    mp = m.get("market_price")
                    buyable = (tr is not False) and (mp is not None)
                else:
                    buyable = True
                mats.append({"name": mn, "qty": int(mq or 1), "buyable": buyable})
        table[name] = {
            "materials": mats,
            "output_qty": int(spec.get("output_qty") or spec.get("qty") or 4),
        }
    # 兜底：程序实机已验证的两条
    table.setdefault("钛合金", {"materials": [
        {"name": "可编程处理器", "qty": 1, "buyable": True},
        {"name": "清新橘味能量凝胶", "qty": 1, "buyable": True}], "output_qty": 4})
    table.setdefault("高级燃料", {"materials": [
        {"name": "盒装挂耳咖啡", "qty": 1, "buyable": True},
        {"name": "海盗弯刀", "qty": 1, "buyable": True}], "output_qty": 4})
    # 机械工蜂模型：医疗部门「收集品」兑换（海盗金币 ×1 + 高级咖啡豆 ×1），
    # 两种料都不可交易、也不能在交易行买 —— 只点「兑换」，绝不下买入单。
    # 每组产出 4（2026-12-04 实机：确认弹窗写「兑换机械工蜂模型x4」，提交后
    # 海盗金币 4→3、高级咖啡豆 2→1、限购 20→19，即一次兑换得 4 个）。原来记 1
    # 会把组数算成 4 倍。
    table.setdefault("机械工蜂模型", {"materials": [
        {"name": "海盗金币", "qty": 1, "buyable": False},
        {"name": "高级咖啡豆", "qty": 1, "buyable": False}], "output_qty": 4})
    return {k: table[k] for k in EXCHANGE_ITEMS if k in table}


def exchange_groups(need: int, hold: int, per: int, max_groups: int = 0) -> int:
    """算出实际要兑换几组：缺口 = 需求 − 已有，按每组产出向上取整，再受上限约束.

    2026-11-23 新增：界面第三层的「希望买入」默认值必须走同一套算术，否则会出现
    「手上已有 5 个钛合金、根本不用兑换，界面却让你先买 1 份兑换材料」的矛盾。
    ``max_groups == 0`` 表示不限组数（旧语义保持）。
    """
    gap = max(0, int(need or 0) - int(hold or 0))
    if gap <= 0 or int(per or 0) <= 0:
        return 0
    groups = (gap + per - 1) // per
    cap = int(max_groups or 0)
    if cap > 0:
        groups = min(groups, cap)
    return groups


def exchange_material_demand(groups: int, per_group_qty: int, hold: int) -> int:
    """兑换材料「还要买几个」= 每组用量 × 组数 − 该材料持有（不小于 0）."""
    if groups <= 0:
        return 0
    return max(0, int(per_group_qty or 0) * int(groups) - int(hold or 0))


def derive_exchange(rows: list[dict],
                    exchange_mats: dict[str, dict] | None = None) -> dict[str, dict]:
    """按目标配方自动推导「本次计划涉及哪些兑换品」.

    2026-11-25：第三层手工输入已删除。用户只填「持有 / 希望买入」，兑换项由
    目标配方里出现的兑换品自动生成：

    * ``hold`` 取用户填的同名材料持有（只是参考记录，不实机扫描）；
    * ``max_groups = 0`` 表示不设上限（组数由缺口算）；
    * ``materials`` = 用户填的**兑换材料持有量**（挂耳咖啡/海盗弯刀/处理器/凝胶），
      缺多少买多少；没填就当 0（全买）。

    组数总量由 ``loop_plan`` 的累计账控制（``data/loop/exchange_done.json``），
    换够即停，不会每批重复换。

    ``rows`` 每项形如 ``{"materials": [{"name":..,"qty":..}], "holdings": {..}}``。
    ``exchange_mats`` 形如 ``{"高级燃料": {"盒装挂耳咖啡": 1, "海盗弯刀": 0}}``。
    """
    out: dict[str, dict] = {}
    for row in rows or []:
        holdings = row.get("holdings") or {}
        for m in row.get("materials") or []:
            name = str((m or {}).get("name") or "").strip()
            if name not in EXCHANGE_ITEMS:
                continue
            try:
                hold = max(0, int(holdings.get(name) or 0))
            except (TypeError, ValueError):
                hold = 0
            try:
                need = int((m or {}).get("qty") or 0)
            except (TypeError, ValueError):
                need = 0
            cur = out.get(name)
            if cur is None:
                mats = {}
                for k, v in ((exchange_mats or {}).get(name) or {}).items():
                    try:
                        mats[str(k)] = max(0, int(v or 0))
                    except (TypeError, ValueError):
                        mats[str(k)] = 0
                out[name] = {"hold": hold, "max_groups": 0,
                             "base_groups": 0, "materials": mats,
                             "need": need}
            else:
                # 同一兑换品被多个目标用到：需求累加，持有仍只算一次
                cur["need"] = int(cur.get("need") or 0) + need
    return out


def build_custom_plan(ui: LayerInput, candidates: dict[str, list[Candidate]] | None = None) -> dict:
    """把界面输入转成 {buy, exchange, craft, risks} 计划.

    买入数量优先取 ui.buy_overrides（用户"希望本次买入数量"），未提供或为 0 时
    回退到系统按缺口算出的数量。
    """
    candidates = candidates or load_candidates()
    index = {(FAC_CN[c.facility], _norm(c.output)): c
             for rows in candidates.values() for c in rows}
    try:
        mult = max(1, int(getattr(ui, "reserve_mult", 0) or RESERVE_MULT))
    except (TypeError, ValueError):
        mult = RESERVE_MULT

    craft: list[dict] = []
    buy_need: dict[str, int] = {}
    buy_reason: dict[str, str] = {}          # 买它的理由（清单里给人看）
    exchange_need: dict[str, int] = {}
    exchange_hint: dict[str, int] = {}       # 第二层也报过持有 → 与第三层是同一批库存
    risks: list[str] = []

    for t in ui.targets:
        fac = t.get("facility")
        name = t.get("output")
        qty = int(t.get("qty") or 0)
        if qty <= 0:
            continue
        cand = index.get((fac, _norm(name)))
        if cand is None:
            risks.append(f"未找到配方：{fac} / {name}")
            continue
        holdings = t.get("holdings") or {}
        craft.append({
            "facility": cand.facility,
            "facility_cn": cand.facility_cn,
            "output": cand.output,
            "output_qty": cand.output_qty * qty,
            "batches": qty,
            "craft_seconds": cand.craft_seconds * qty,
            "source": cand.source,
        })
        for m in cand.materials:
            need = m["qty"] * qty
            have = int(holdings.get(m["name"], 0) or 0)
            if m["name"] in EXCHANGE_ITEMS:
                # 2026-11-23：兑换品是"同一个东西"，第二层与第三层填的是同一批库存。
                # 旧实现在这里先减一次第二层持有、后面兑换时再减一次第三层持有，
                # 同一批库存被扣两遍，该换的不换（材料不够却没下单）。
                # 现在只把第二层报的持有量当"库存提示"带过去，统一在兑换处减一次。
                exchange_need[m["name"]] = exchange_need.get(m["name"], 0) + need
                exchange_hint[m["name"]] = max(exchange_hint.get(m["name"], 0), have)
                continue
            # 3 倍备料：目标库存 = 3 × 本批需求，已有 m → 买 3n−m（≤0 不买）
            target = need * mult
            gap = max(0, target - have)
            if gap <= 0:
                continue
            buy_need[m["name"]] = buy_need.get(m["name"], 0) + gap
            buy_reason[m["name"]] = f"备料 {target}（{mult}×{need}）− 持有 {have}"

    xtab = exchange_table()
    exchange_plan: list[dict] = []
    for item, need in exchange_need.items():
        ui_ex = ui.exchange.get(item) or {}
        # 第二层填的持有量 + 第三层顺带报的持有量（同一批库存取较大值，只扣一次）
        try:
            have_item = max(int(ui_ex.get("hold") or 0), exchange_hint.get(item, 0))
        except (TypeError, ValueError):
            have_item = exchange_hint.get(item, 0)
        # 2026-11-25 傍晚用户口径（Q4=B 的细化）：兑换品**不参与 3 倍备料**，
        # 只按「仓库里现存几个」判断：
        #   · 存量 m ≥ 4 → 不管：不兑换，也不补兑换料（自己捡够就够）
        #   · 存量 m < 4 → 换 1 组（每组 4 个），并把这一组要用的兑换料差额买齐
        #   · 组数上限不设（"兑换上限不管"），实际上由上面这条存量线决定
        #   · 兑换途中库存变多也不重算（"兑换时增加了也不管"）：计划生成即定死，
        #     循环里只认计划 + 累计账，不会因为界面数字跳动而改主意。
        target_item = int(need or 0)
        spec = xtab.get(item)
        if not spec:
            risks.append(f"缺少兑换配置：{item}")
            continue
        per = spec["output_qty"]
        # 组数口径（2026-12-02 补，2026-12-04 校正）：按每组实际产出分流。
        # 旧规则「存量 <4 就换 1 组」是按每组 4 个的钛合金/高级燃料定的。
        # 机械工蜂模型原先以为每组 1 个，实机确认弹窗写「兑换机械工蜂模型x4」，
        # 提交后金币 −1、咖啡豆 −1、到手 4 个 —— 每组也是 4 个，所以三个兑换品
        # 现在都走同一条 per ≥ 4 的口径；per < 4 的分支留给以后新增的小额兑换品。
        #   per ≥ 4 → 保持旧口径（存量 <4 换 1 组，存量够就不换）
        #   per < 4 → 按真实缺口向上取整（缺 2 个就换 2 组）
        if per >= EXCHANGE_TRIGGER_HOLD:
            groups = 1 if have_item < EXCHANGE_TRIGGER_HOLD else 0
        else:
            groups = exchange_groups(target_item, have_item, per)
        trigger = "low" if groups else ""
        # 保底组数（默认 0 = 不囤）：你显式填了才用，且同样不受上限约束。
        base_groups = int(ui_ex.get("base_groups") or 0)
        if base_groups > groups:
            groups, trigger = base_groups, "base"
        if groups <= 0:
            continue
        # 单组补不满需求时明说，不偷偷多换（用户口径：够不够靠下一轮）
        if have_item + per * groups < target_item:
            risks.append(f"{item}：本批需要 {target_item} 个，存量 {have_item} + 兑换 "
                         f"{per * groups} 个 = {have_item + per * groups}，仍差 "
                         f"{target_item - have_item - per * groups} 个；"
                         f"按你的口径本轮不追换，缺的部分留给下一轮")
        ex_holdings = ui_ex.get("materials") or {}
        need_mats = 0
        for m in spec["materials"]:
            total = m["qty"] * groups
            try:
                have = int(ex_holdings.get(m["name"], 0) or 0)
            except (TypeError, ValueError):
                have = 0
            gap2 = max(0, total - have)
            if gap2 <= 0:
                continue
            # 不可交易的兑换料（海盗金币 / 高级咖啡豆）不进买入清单：
            # 交易行根本搜不到，硬买只会产出 not_found 噪声并拖慢整轮。
            if not m.get("buyable", True):
                risks.append(f"{m['name']}：兑换料不可交易，需自行备够"
                             f"（{item} 要 {total}，记持有 {have}）")
                continue
            buy_need[m["name"]] = buy_need.get(m["name"], 0) + gap2
            buy_reason[m["name"]] = (f"兑换 {groups} 组要用 {total}"
                                     f" − 持有 {have}")
            need_mats += gap2
        exchange_plan.append({
            "item": item,
            "need": need,
            "target": target_item,
            "hold": have_item,
            "groups": groups,
            # trigger：low=存量 <4 补一组 / base=你填了保底组数
            "trigger": trigger,
            "output_qty": per * groups,
            "materials": spec["materials"],
            "buy_materials": need_mats,
        })

    # 买入：用户"希望本次买入数量"优先，未指定则回退到系统缺口。
    # 2026-11-22 修复：旧实现只遍历「系统算出的缺口项」再套 override，导致用户在
    # 第三层手填的兑换材料（可编程处理器/盒装挂耳咖啡等）因「持有充足→无需兑换」
    # 从未进入 buy_need，其 override 被静默丢弃——计划里买不到用户明确要买的东西。
    # 现在：缺口项按 override 覆盖；override 里 >0 但系统无缺口的项也照用户指定买入，
    # 并给出风险提示供核对（计划只生成不自动执行）。
    # 2026-11-23 修复：override = 0 现在表示「就是不买」（原来 0 被当成"没填"，回退缺口
    # 照样买）。界面默认值不再写进 override，只有用户真正改过才传，所以 0 一定是明确的。
    overrides = getattr(ui, "buy_overrides", {}) or {}
    buy: list[dict] = []
    seen: set[str] = set()
    for name, gap in sorted(buy_need.items()):
        override = overrides.get(name)
        qty = gap
        why = buy_reason.get(name, "")
        if override is not None:
            try:
                qty = max(0, int(override))
                why = f"你指定买 {qty}"
            except (ValueError, TypeError):
                pass
        if qty > 0:
            buy.append({"name": name, "qty": qty, "reason": why})
        seen.add(name)
    # 手动指定、但系统未算出缺口的材料（多为无需兑换时的兑换材料）
    for name, val in sorted(overrides.items()):
        if name in seen:
            continue
        try:
            q = int(val)
        except (ValueError, TypeError):
            continue
        if q > 0:
            buy.append({"name": name, "qty": q, "reason": "你指定买（系统未算缺口）"})
            seen.add(name)
            risks.append(f"{name} ×{q}：你手动指定买入，系统未算出缺口（如无需兑换），请核对是否确实要买")

    return {
        "generated_at": time.time(),
        "reserve_mult": mult,
        "buy": buy,
        "exchange": exchange_plan,
        "craft": craft,
        "risks": risks,
    }


def save_input(ui: LayerInput, name: str = "custom_layer_input.json") -> None:
    (DATA / name).write_text(
        json.dumps(ui.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")


def load_input(name: str = "custom_layer_input.json") -> LayerInput:
    d = _load(name, {}) or {}
    try:
        mult = int(d.get("reserve_mult") or RESERVE_MULT)
    except (TypeError, ValueError):
        mult = RESERVE_MULT
    # 2026-11-25 修：旧实现只读 targets/exchange，把 buy_overrides 丢了——
    # 「载入上次填写」后手填的「希望买入」全变回自动，等于用户的填写白存。
    return LayerInput(targets=d.get("targets") or [],
                      exchange=d.get("exchange") or {},
                      buy_overrides=d.get("buy_overrides") or {},
                      reserve_mult=mult)


__all__ = [
    "FACILITIES", "FAC_CN", "CN_FAC", "EXCHANGE_ITEMS",
    "RESERVE_MULT", "EXCHANGE_TRIGGER_HOLD", "EXCHANGE_MAX_GROUPS",
    "Candidate", "LayerInput", "load_candidates", "exchange_table",
    "build_custom_plan", "derive_exchange", "save_input", "load_input",
    "exchange_groups", "exchange_material_demand",
]
