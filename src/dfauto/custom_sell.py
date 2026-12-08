"""自定义售卖层：三分类（子弹/护甲/药材）候选 + 顶置 + 前缀检索 + 容器编址.

与 custom_layer（制造层）独立，只复用其配方数据与归一化函数。
- 候选：recipes_oss.json 中 output_category ∈ {ammo, protect, props} 的配方
  （这三类正好覆盖工作台子弹/防具台护甲/制药台药材，共 129 条）
- 顶置：长期收益榜 profit_leaders.json 上榜次数 + zxfps 实时 price_hour 双重权重，
  取每类前列作为「长期收益榜 / 热门」置顶区
- 检索：startswith 前缀匹配（输入 4.6 → 4.6 开头，输入 4 → 4 开头）+ 包含匹配兜底
- 编址：容器 node 0=主仓库，1..9=从上往下拓展箱（复用 warehouse_grid 实测坐标）

数据源见 docs/audit/RECIPE_TAPTAP_OFFICIAL_CROSSCHECK_20261121.md 与
WAREHOUSE_NETWORK_20261122.md。
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

from .custom_layer import _norm, _load

# 三类中文名 → output_category
CATEGORIES = {"子弹": "ammo", "护甲": "protect", "药材": "props"}
CAT_ORDER = ("子弹", "护甲", "药材")

# 容器下拉：显示名 → node（与 warehouse_grid.cat_key 一致）
CONTAINERS: list[tuple[str, int]] = [
    ("主仓库", 0),
    ("拓展箱1", 1), ("拓展箱2", 2), ("拓展箱3", 3),
    ("拓展箱4", 4), ("拓展箱5", 5), ("拓展箱6", 6),
    ("拓展箱7", 7), ("拓展箱8", 8), ("拓展箱9", 9),
]
CONTAINER_NOTE = "1-9 为从上往下数的拓展箱次序（拓展箱9为预留位，界面暂未出现）"
COORD_NOTE = ("横排=从左到右的列(1-9)；竖排=从上到下的行。"
              "主仓库当前47行/最终51行、拓展箱8行/极限16行，超出一屏(8行)需滚动定位。")


@dataclass
class SellItem:
    name: str
    category: str          # 中文分类
    category_code: str     # ammo/protect/props
    leader_hits: int = 0   # 长期收益榜上榜次数(15 快照)
    price_hour: int = 0    # zxfps 实时每小时收益
    is_leader: bool = False
    is_hot: bool = False
    source_recipe: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"name": self.name, "category": self.category,
                "leader_hits": self.leader_hits, "price_hour": self.price_hour,
                "is_leader": self.is_leader, "is_hot": self.is_hot}


def _leader_hits() -> dict[str, int]:
    d = _load("profit_leaders.json", {}) or {}
    out: dict[str, int] = {}
    for rows in (d.get("facilities") or {}).values():
        for row in rows:
            out[_norm(row.get("output", ""))] = int(row.get("hits") or 0)
    return out


def _price_hour() -> dict[str, int]:
    d = _load("zxfps_craft_profit_live.json", {}) or {}
    out: dict[str, int] = {}
    for rows in (d.get("facilities") or {}).values():
        for row in rows:
            out[_norm(row.get("name", ""))] = int(row.get("price_hour") or 0)
    return out


def load_sell_items() -> dict[str, list[SellItem]]:
    """返回 {分类中文: [SellItem,...]}，顶置区排在每类列表最前面.

    排序权重：is_leader（上榜≥1）优先，再 is_hot（实时收益前 N），
    同类内按 leader_hits↓、price_hour↓ 排；这样点开下拉第一眼看到的就是榜单物品。
    """
    oss = _load("recipes_oss.json", {}) or {}
    hits = _leader_hits()
    ph = _price_hour()

    raw: dict[str, list[SellItem]] = {c: [] for c in CAT_ORDER}
    seen: dict[str, set[str]] = {c: set() for c in CAT_ORDER}
    for r in oss.get("recipes") or []:
        code = r.get("output_category")
        cat = next((c for c, v in CATEGORIES.items() if v == code), None)
        if not cat:
            continue
        name = r.get("output", "")
        k = _norm(name)
        if not k or k in seen[cat]:
            continue
        seen[cat].add(k)
        h = hits.get(k, 0)
        phv = ph.get(k, 0)
        raw[cat].append(SellItem(
            name=name, category=cat, category_code=code,
            leader_hits=h, price_hour=phv,
            is_leader=h > 0,
            source_recipe={"facility": r.get("facility"),
                           "output_qty": int(r.get("output_qty") or 1)},
        ))

    # 每类实时收益前 5 记为热门（即便没上过长期榜）
    for cat, items in raw.items():
        top = sorted(items, key=lambda x: -x.price_hour)[:5]
        top_names = {x.name for x in top if x.price_hour > 0}
        for it in items:
            it.is_hot = it.name in top_names

    def sort_key(it: SellItem):
        return (0 if it.is_leader else (1 if it.is_hot else 2),
                -it.leader_hits, -it.price_hour, it.name)

    return {cat: sorted(items, key=sort_key) for cat, items in raw.items()}


def pinned_names(items: list[SellItem]) -> list[str]:
    """顶置区物品名（长期榜 + 热门），按展示顺序."""
    return [it.name for it in items if it.is_leader or it.is_hot]


def search(items: list[SellItem], query: str, limit: int = 40) -> list[SellItem]:
    """输入识别：先前缀匹配（4.6→4.6开头，4→4开头），再包含匹配兜底.

    顶置物品在任一结果集中始终靠前；空查询返回全部（顶置区已在最前）。
    """
    q = _norm(query)
    if not q:
        return items[:limit]
    prefix = [it for it in items if _norm(it.name).startswith(q)]
    contains = [it for it in items
                if q in _norm(it.name) and not _norm(it.name).startswith(q)]
    # 前缀匹配严格优先于包含匹配（用户要的是「4→4开头」）；
    # 组内才按顶置优先，保持点开第一眼看到榜单物品。
    rank = {it.name: i for i, it in enumerate(items)}

    def group_key(it: SellItem):
        return (0 if (it.is_leader or it.is_hot) else 1,
                rank.get(it.name, 9999))

    prefix.sort(key=group_key)
    contains.sort(key=group_key)
    return (prefix + contains)[:limit]


@dataclass
class SellEntry:
    """售卖清单里的一行：物品 + 位置 + 定价/数量策略."""
    name: str
    category: str
    container: str = "主仓库"
    node: int = 0
    row: int = 0          # 竖排(逻辑行, 0起)
    col: int = 0          # 横排(列, 0起)
    qty: int = 0          # 0=全部
    unit_price: int = 0   # 0=表单默认价(推荐)
    note: str = ""

    def to_dict(self) -> dict:
        return {"name": self.name, "category": self.category,
                "container": self.container, "node": self.node,
                "row": self.row, "col": self.col,
                "横排": self.col + 1, "竖排": self.row + 1,
                "qty": self.qty, "unit_price": self.unit_price,
                "note": self.note}


def node_from_container(label: str) -> int:
    return next((n for name, n in CONTAINERS if name == label), 0)


def _verify_name(title: str, want: str) -> bool:
    """表单标题 vs 目标物品名：兼容中文名与弹药名.

    历史：flows._name_exact 的旧 _name_key 只留 [0-9a-z]，纯中文名归一化
    成空串会误判为不符，故这里曾用独立的 _norm 绕开。**2026-11-22 全局
    _name_key 已修（保留汉字），主链路与本层行为现已一致**；此处仍保留基于
    _norm 的独立实现，避免两层共用同一函数后将来一侧改动牵连售卖安全链。
    语义：去符号/空白/全新后完全相同即通过；再做前缀包含兜底（OCR 可能
    多吃/漏几个字符），但两者都必须非空，避免空串互吞。
    """
    a, b = _norm(title), _norm(want)
    if not a or not b:
        return False
    if a == b:
        return True
    long_, short_ = (a, b) if len(a) >= len(b) else (b, a)
    return long_.startswith(short_) and len(long_) - len(short_) <= 6


def price_floors(cfg: dict | None) -> dict[str, int]:
    """售卖价格底线表 ``{归一化品名: 最低单价}``.

    来源优先级：
      1. ``custom_sell.min_unit_price``：显式配置（本层自己的口径）
      2. ``sell_plan.targets[].min_unit_price``：旧售卖计划里用户定的底线。
         **即使 ``sell_plan.enabled=false`` 也照用这些数字**——它表达的是「低于这个
         价我不卖」，与哪条链路去卖无关。
    未列出的物品没有底线（只受「相对在售最低价崩塌 45%」那道闸保护）。
    """
    out: dict[str, int] = {}
    cfg = cfg or {}
    for t in ((cfg.get("sell_plan") or {}).get("targets") or []):
        if not isinstance(t, dict):
            continue
        try:
            v = int(t.get("min_unit_price") or 0)
        except (TypeError, ValueError):
            v = 0
        k = _norm(str(t.get("name") or ""))
        if v > 0 and k:
            out[k] = v
    explicit = (cfg.get("custom_sell") or {}).get("min_unit_price") or {}
    if isinstance(explicit, dict):
        for name, val in explicit.items():
            try:
                v = int(val)
            except (TypeError, ValueError):
                continue
            k = _norm(str(name))
            if v > 0 and k:
                out[k] = v
    return out


def floor_for(name: str, floors: dict[str, int]) -> int:
    """按品名取价格底线（先精确、再双向包含兜底；取不到返回 0）."""
    k = _norm(name)
    if not k or not floors:
        return 0
    if k in floors:
        return floors[k]
    for fk, fv in floors.items():
        if fk and (fk in k or k in fk):
            return fv
    return 0


def locate_and_verify(flows, entry: SellEntry, *, view_top_row: int = 0,
                      log=None) -> dict:
    """按位置跳转 → 点开格子 → 品名核对，命中时表单已打开可直接上架.

    这是"位置辅助 + 品名核对"的核心安全方法：
    1. 切到 entry.node 对应容器（点击容器进入键）
    2. 若目标行不在视口，按 1 notch=1 行滚动把它带入
    3. 点格子中心打开「上架物品」表单
    4. 读表单标题与 entry.name 核对，不符则 ESC 关掉并返回 False

    **位置错了只会定位到别的格子，品名核对不通过就不会上架**——绝不会卖错东西。
    返回 {"ok", "reason", "view_top_row", "form_title"}。
    """
    from . import warehouse_grid as WG

    def emit(msg: str) -> None:
        if log:
            log(msg)

    result = {"ok": False, "reason": "", "view_top_row": view_top_row,
              "form_title": ""}
    try:
        # 0) 页面硬闸：出售页的容器/格子坐标在购买页上指向价格图与商品卡，
        #    在这里点下去等于乱点购买区（2026-11-24 17:12 实跑就是这么跑到买入界面的）。
        kind_of = getattr(flows, "_market_page_kind", None)
        if callable(kind_of) and kind_of() == "buy":
            result["reason"] = "wrong_page：当前在交易行购买页，不是出售页"
            emit(result["reason"])
            return result
        # 1) 切容器（进入键归一化坐标）
        nx, ny = WG.cat_key(entry.node)
        flows.s.click_norm(nx, ny, tag=f"sell_cat_node_{entry.node}")
        import time
        time.sleep(0.9)

        # 2) 滚动把目标行带入视口中部（1 notch = 1 行）
        notches = WG.scroll_notches(entry.row, view_top_row)
        if notches < 0:                    # 负值=向下滚（看更大的行）
            flows.s.scroll(notches, at=(WG.GRID_X0_N + 4 * WG.CELL_NX, 0.5))
            view_top_row = WG.rows_to_top_row(notches, view_top_row)
        elif notches > 0:
            flows.s.scroll(notches, at=(WG.GRID_X0_N + 4 * WG.CELL_NX, 0.5))
            view_top_row = WG.rows_to_top_row(notches, view_top_row)
        time.sleep(0.5)
        result["view_top_row"] = view_top_row

        # 3) 点目标格子中心
        cx, cy = WG.cell_norm(entry.node, entry.row, entry.col, view_top_row)
        flows.s.click_norm(cx, cy, tag=f"sell_cell_{entry.node}_{entry.row}_{entry.col}")
        time.sleep(0.7)

        # 4) 品名核对
        if not flows._market_sell_form_quick():
            result["reason"] = "该格子没有物品或表单未打开"
            emit(f"位置核对：{entry.container} 横{entry.col+1}/竖{entry.row+1} "
                 f"未打开上架表单")
            return result
        title = flows._market_sell_form_title() or ""
        result["form_title"] = title
        if _verify_name(title, entry.name):
            result["ok"] = True
            emit(f"位置核对通过：{title}（{entry.container} 横{entry.col+1}/竖{entry.row+1}）")
        else:
            flows.esc(times=1, wait=0.5)   # 品名不符，关掉表单
            result["reason"] = f"品名不符：位置上是「{title}」，要卖「{entry.name}」"
            emit(result["reason"])
    except Exception as exc:  # noqa: BLE001
        result["reason"] = f"{type(exc).__name__}: {exc}"
        emit(f"位置核对异常：{result['reason']}")
    return result


def _fallback_enabled(cfg, override=None) -> bool:
    """位置核对失败后是否允许"按品名逐格找".

    物品一被领取/合并/挪动，清单里的 (容器,行,列) 就过期了；只按位置走会一直
    ``position_mismatch``，整夜的东西一件都卖不出去。默认允许兜底，但兜底本身
    仍然"点开格子→读表单标题→品名核对"，认错东西不会上架。
    """
    if override is not None:
        return bool(override)
    try:
        val = ((cfg or {}).get("custom_sell") or {}).get("fallback_by_name", True)
    except Exception:  # noqa: BLE001
        return True
    return bool(val)


def execute_list(flows, entries: list[SellEntry], *, allow: bool = True,
                 rehearse: bool = True, cfg=None, emit=None,
                 fallback: bool | None = None) -> list[dict]:
    """执行自定义售卖清单（供全链路脚本调用，GUI 不直接触发）.

    每条：先按位置跳转并品名核对（locate_and_verify），核对通过后复用现有
    market_sell 的定价/提交闸（默认单价、安全闸、授权动作都不绕过）。
    rehearse=True 时走到"数量价格已核对"就停手，不点上架（默认安全）。

    **价格底线**：``min_unit_price`` 从 :func:`price_floors` 取（custom_sell
    显式配置 > sell_plan.targets 的 min_unit_price）。低于底线时 market_sell
    返回 ``price_below_min`` 并关闭表单，本层原样上报——不重试、不改价。

    **位置漂移兜底**：清单里的 (容器,行,列) 是快照坐标，物品被领取/合并/挪位后
    就过期，只按位置走会一直 ``position_mismatch``。默认（``custom_sell.
    fallback_by_name``，可传 ``fallback=False`` 关掉）改为交给 market_sell 在容器内
    按品名逐格点开核对；品名对不上照样不挂单，安全性不变，只是慢一点。

    历史事故（2026-11-22）：这里曾把 ``minp`` 写死 0，等于整条自定义售卖链
    没有业务底价，58 个战地医疗箱按表单默认价 181,341（低于用户底线 200,000）
    整批挂出；``qty=0`` 又表示"全部"，两件事叠加就是"全被卖了且底线没作用"。

    Returns: [{name, position_ok, result, reason}, ...]
    """
    import time

    def say(msg: str, level: str = "info") -> None:
        if emit:
            emit(msg, level)

    floors = price_floors(cfg)
    use_fallback = _fallback_enabled(cfg, fallback)
    results: list[dict] = []
    view_top = 0
    for e in entries:
        rec = {"name": e.name, "position_ok": False, "result": "", "reason": ""}
        # 1) 确保在出售页
        try:
            if not flows._market_ensure("sell"):
                rec["result"] = "nav_fail"
                results.append(rec)
                say(f"自定义售卖跳过 {e.name}：无法进入出售页", "warning")
                continue
        except Exception as exc:  # noqa: BLE001
            rec["result"] = "nav_fail"
            rec["reason"] = str(exc)
            results.append(rec)
            continue

        # 2) 位置定位 + 品名核对（命中时表单已打开）
        loc = locate_and_verify(flows, e, view_top_row=view_top,
                                log=lambda m: say(m))
        view_top = int(loc.get("view_top_row", view_top))
        rec["position_ok"] = bool(loc.get("ok"))
        if not loc.get("ok"):
            rec["reason"] = loc.get("reason", "")
            if not use_fallback:
                rec["result"] = "position_mismatch"
                results.append(rec)
                say(f"自定义售卖跳过 {e.name}：{rec['reason']}", "warning")
                continue
            # 位置过期（领取/合并后物品挪了格）不等于物品不在：改走 market_sell
            # 自己的"按名字找 + 逐格点开核对"路径。品名对不上它同样不会挂单。
            rec["fallback"] = True
            say(f"位置核对未通过（{rec['reason']}）→ 改为在容器内按品名逐格找"
                f"「{e.name}」（位置会随领取漂移）", "warning")
            # 这里**不能**再按 ESC：位置核对失败只说明"那一格没东西/没开表单"，
            # 本来就没有浮层可关；而在出售页上按 ESC 会把整页退掉、落回交易行默认
            # 的「购买」页，之后所有出售坐标都点在购买页上（2026-11-24 17:12 实跑：
            # 卖单 6 分钟全打在价格柱状图和商品卡上，最后报 not_found）。
            # 真开了表单但品名不符的情况，locate_and_verify 内部已经 ESC 关掉了。

        # 3) 表单已开且品名核对通过 → 走现有定价/提交闸
        #    market_sell 会自己导航并按名字找/逐格核对；此处表单已开，
        #    它内部的 find_item_by_form 会重新核对同一物品，双保险。
        minp = floor_for(e.name, floors)
        qty_note = "全部" if not e.qty else str(e.qty)
        floor_note = f"价格底线 {minp:,}" if minp else "无价格底线"
        say(f"自定义售卖 {e.name}：数量 {qty_note}，{floor_note}")
        try:
            from .submit_guard import authorized_action
            with authorized_action("sell", "market_sell", f"custom_sell:{e.name}"):
                res = flows.market_sell(
                    e.name, e.qty, e.unit_price,
                    min_unit_price=minp, allow=allow, rehearse=rehearse)
        except Exception as exc:  # noqa: BLE001
            res = "failed"
            rec["reason"] = f"{type(exc).__name__}: {exc}"
        rec["result"] = res
        info = dict(getattr(flows, "_last_sell", {}) or {})
        if res in ("listed", "rehearse"):
            rec["position_ok"] = True        # 兜底命中：实际已经找对并挂上
            if rec.get("reason"):
                # 位置核对那段理由（"品名不符：位置上是 5.45x39mmBS…"）在兜底成功后
                # 只是过程记录，不能留在 reason 里 —— 否则日志会打成
                # 「上架 XX：listed 品名不符：…」，看着像失败（2026-11-29 01:10 实测）。
                rec["position_note"] = rec["reason"]
                rec["reason"] = ""
        say(f"自定义售卖 {e.name} → {res}"
            + (f"，数量 {info.get('qty')} 价 {info.get('price')}" if info else ""),
            "info" if res in ("listed", "rehearse") else "warning")
        if res in ("price_below_min", "price_collapsed"):
            say(f"自定义售卖 {e.name}：现价未达价格底线 {minp:,}，本次不挂单"
                f"（保留库存等价，不是失败）", "warning")
        results.append(rec)
        time.sleep(0.5)
    return results


def load_list(name: str = "custom_sell_list.json") -> list[SellEntry]:
    d = _load(name, {}) or {}
    out = []
    for r in d.get("entries") or []:
        out.append(SellEntry(
            name=r.get("name", ""), category=r.get("category", ""),
            container=r.get("container", "主仓库"), node=int(r.get("node") or 0),
            row=int(r.get("row") or 0), col=int(r.get("col") or 0),
            qty=int(r.get("qty") or 0), unit_price=int(r.get("unit_price") or 0),
            note=r.get("note", "")))
    return out


def save_list(entries: list[SellEntry], name: str = "custom_sell_list.json") -> str:
    p = __import__("pathlib").Path(__file__).resolve().parents[2] / "data" / name
    p.write_text(json.dumps({
        "generated_at": time.time(),
        "coord_note": COORD_NOTE,
        "container_note": CONTAINER_NOTE,
        "entries": [e.to_dict() for e in entries],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(p)


__all__ = [
    "CATEGORIES", "CAT_ORDER", "CONTAINERS", "CONTAINER_NOTE", "COORD_NOTE",
    "SellItem", "SellEntry", "load_sell_items", "pinned_names", "search",
    "node_from_container", "save_list", "load_list", "price_floors", "floor_for",
    "locate_and_verify", "execute_list",
]
