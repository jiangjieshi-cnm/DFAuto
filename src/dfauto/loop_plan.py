# -*- coding: utf-8 -*-
"""排程生成：把"现实 + 目标"翻译成一张待办时刻表.

和旧 planner 的区别：这里**不算收益、不猜行情**，只做三件事——

1. 已经发生的事实（在制批次、挂单、售卖清单）→ 换算成"几点去领 / 几点去卖"；
2. 你配置的意愿（``loop.keep_batches``：某设施保持几批在制）→ 换算成"几点去开工"；
3. 所有时刻都取"窗口函数"给的下一班车，而不是"立刻"。

条目写法（存进 ``data/loop/schedule.json``）::

    {"at": 1795350000.0, "action": "claim", "params": {"facility": "workbench"}}
    {"at": 1795353600.0, "action": "sell",  "params": {"name": ".300 BLK TTV", ...}}
    {"at": 1795357200.0, "action": "craft", "params": {"facility": "armory", "output": "..."}}
    {"at": 1795360800.0, "action": "check", "params": {}}

为什么不做"每 N 秒把所有事做一遍"：制造要 8 小时，每 25 分钟刷一遍等于一天白
点 20 次，既抢界面又烧 OCR。排程让它**只在有事的那一刻醒**。
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import anchors as A
from .duty import LoopStore, _atomic_write, _read

CLAIM_DELAY = 120.0          # 完工后再等 2 分钟，等游戏把"可领取"状态刷出来
# 没有待办时的空闲轮询间隔。**有待办时不按它切碎睡眠**：直接睡到那件事
# （2026-11-24 用户问"是不是每 10 分钟都自检"，原来确实是，8 小时批次会白醒 48 次）。
IDLE_MAX = 1800.0
CHECK_INTERVAL = 6 * 3600    # 挂单核对周期
MAX_BATCHES_PER_DAY = 4
FAIL_WINDOW = 6 * 3600       # 失败计数回看窗口（也是"持续尝试"的时长）
FAIL_LIMIT = 3               # 连败几次算"别再试了"；配 0 = 永不放弃
FAIL_BACKOFF_MIN = 10 * 60.0     # 连败 1 次后至少等 10 分钟再试
FAIL_BACKOFF_MAX = 60 * 60.0     # 退避上限 1 小时（6 小时内仍会反复尝试）
#: 兑换**不设专属重试节奏**（用户口径 2026-11-25 夜：「兑换是买的附属步骤，
#: 什么时候买就什么时候兑换」）。它的到点时刻跟随同一批开工/买入，退避走全局
#: 的 ``fail_step``（``fail_backoff_minutes``），和领取/开工/核对完全一致——
#: 不再单独造一个 10 分钟 / 20 分钟的特例。

# ---------------------------------------------------------------- 四条轴 → 一条主轴
# 用户口径（2026-11-24）：「买先于造，再造，再卖；卖单等超过 30 分钟插到最前」。
# 这里只定义「同一时刻谁先」，不改变各自的到点时刻——各轴该几点做还由各自的
# 约束（价格窗口/开工窗口/卖窗/依赖）说了算。
ACTION_CLASS = {"claim": 0, "buy": 0, "exchange": 1, "craft": 2, "sell": 3, "check": 4}
TIME_BUCKET = 120.0          # 2 分钟内到点的算"同时"，这时才用优先类与号码分先后
SELL_AGE_PROMOTE = 30 * 60.0  # 卖单到点后等这么久还没轮上 → 提到造前面（防压货）

#: 永远不进买入清单的东西（用户口径 2026-12-04）。
#:
#: 机械工蜂模型 是军需处以物换物，它的料「海盗金币 / 高级咖啡豆」都不能在
#: 交易行买（金币是兑换专用货币、咖啡豆不可交易）。2026-12-04 01:16 / 01:33
#: 两轮各买了 1 枚「亮闪闪的海盗金币」@58,234，而仓库本来就有 4 枚 —— 账本里
#: 记成 0，程序就当成缺口去买，还买成了高价同名前缀货。
#:
#: 数据层已经给这些料打 ``buyable=false``，但那是"数据说了算"；这里是
#: **代码说了算**的最后一道闸：配方数据被改回、或者新增了同类不可交易料，
#: 也绝不进买入清单。扩展写在 config.yaml ``buy.never_buy``。
NEVER_BUY = ("机械工蜂模型", "海盗金币", "高级咖啡豆")


def _never_buy(cfg: dict | None) -> tuple[str, ...]:
    node = ((cfg or {}).get("buy") or {}).get("never_buy")
    extra = tuple(str(x) for x in node) if isinstance(node, (list, tuple)) else ()
    return NEVER_BUY + extra


def strip_never_buy(entries: list[dict], cfg: dict | None) -> list[str]:
    """从每条计划条目的 ``params.buy`` 里剔掉 NEVER_BUY，返回被剔掉的名字.

    只在**最后一道口**（取号之前）扫一遍，这样 craft 缺口、兑换缺口、计划级
    兜底三条路都覆盖到，不必在每处生成点各写一次判断。
    """
    banned = set(_never_buy(cfg))
    dropped_all: list[str] = []
    for e in entries or []:
        params = e.get("params") or {}
        gaps = params.get("buy")
        if not isinstance(gaps, list) or not gaps:
            continue
        keep = [g for g in gaps if str((g or {}).get("name") or "").strip() not in banned]
        if len(keep) == len(gaps):
            continue
        dropped = [str((g or {}).get("name") or "") for g in gaps
                   if str((g or {}).get("name") or "").strip() in banned]
        params["buy"] = keep
        dropped_all.extend(dropped)
        if not keep:
            note = str(e.get("note") or "")
            if "不含可买料" not in note:
                e["note"] = (note + "（买入项全部不可买，已剔除）").strip()
    return dropped_all



@dataclass
class Meta:
    """``data/loop/meta.json``：不在账本里、但重启要记住的杂项."""

    last_full_reconcile: float = 0.0
    last_plan_at: float = 0.0
    plan_fingerprint: str = ""
    # 上一次「挂单/余额核对」真正执行成功的时刻（2026-11-25 新增）。
    # 为什么必须落盘记住：核对时刻原来是 `now + check_interval`，而每轮重排都会
    # 重新算一遍，于是它永远停在"6 小时后"——日志里 20:28→02:28、22:38→04:38、
    # 00:39→06:39 一路往后飘，从 11-22 到 11-25 一次都没真正执行过。
    # 改成「以成功时刻为锚 + 周期」，连续跑十多个小时也只会按真实时间往前走。
    last_check_ok: float = 0.0
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, d: dict | None) -> "Meta":
        d = d or {}
        return cls(last_full_reconcile=float(d.get("last_full_reconcile") or 0),
                   last_plan_at=float(d.get("last_plan_at") or 0),
                   plan_fingerprint=str(d.get("plan_fingerprint") or ""),
                   last_check_ok=float(d.get("last_check_ok") or 0),
                   notes=list(d.get("notes") or []))


class MetaStore:
    def __init__(self, root: str | Path | None = None) -> None:
        if root is None:
            root = Path(__file__).resolve().parents[2] / "data" / "loop"
        self.root = Path(root)
        self.path = self.root / "meta.json"

    def load(self) -> Meta:
        return Meta.from_dict(_read(self.path, {}))

    def save(self, meta: Meta) -> None:
        _atomic_write(self.path, meta.to_dict())


class TicketStore:
    """给每条待办发一个**固定号码**（``data/loop/tickets.json``）.

    用户口径（2026-11-24）：号码跟着「第一次出现」走，跨重启、跨补货都不变；
    你在界面里重排清单不会让老货掉队。想插队就在 ``custom_layer_input.json``
    里写 ``order: ["卖:.300 BLK TTV", "造:精英防弹背心（全新）"]``（也可以只写
    物品名），被点到的那几条会拿到手填号码，排在自动号码之前。

    为什么不用「每次按清单从上到下重新数」：那样你拖一行就等于改所有货的优先级，
    半小时前排好的先后会被一次编辑全部打乱。
    """

    def __init__(self, root: str | Path | None = None) -> None:
        if root is None:
            root = Path(__file__).resolve().parents[2] / "data" / "loop"
        self.root = Path(root)
        self.path = self.root / "tickets.json"
        d = _read(self.path, {}) or {}
        self.seq: dict[str, int] = {str(k): int(v)
                                    for k, v in (d.get("seq") or {}).items()}
        top = max(self.seq.values()) + 1 if self.seq else 1
        self.next: int = max(int(d.get("next") or 1), top)

    def assign(self, keys: list[str], pins: dict[str, int] | None = None
               ) -> dict[str, int]:
        """给还没号码的 key 发号；``pins`` 里的先用（= 你手填的插队顺序）."""
        pins = {str(k): int(v) for k, v in (pins or {}).items()}
        changed = False
        used = set(self.seq.values())
        # 先落"插队"的手填号，再给其余发自动号——否则自动号可能先把 1 号占了，
        # 插队项反而拿不到自己想要的位次。
        for k in keys:
            if k in self.seq or k not in pins:
                continue
            pin = pins[k]
            if pin and pin not in used:
                self.seq[k] = pin
                used.add(pin)
                changed = True
        for k in keys:
            if k in self.seq:
                continue
            # 自动号码必须避开已占用的号，否则"插队 1 号"会和自动 1 号撞车
            while self.next in used:
                self.next += 1
            self.seq[k] = self.next
            used.add(self.next)
            self.next += 1
            changed = True
        # 手填号码也可能晚于自动号（插队）：next 必须大于所有已发号
        if self.seq:
            self.next = max(self.next, max(self.seq.values()) + 1)
        if changed:
            self.save()
        return dict(self.seq)

    def save(self) -> None:
        _atomic_write(self.path, {"seq": self.seq, "next": self.next})


def _pins_from_input() -> dict[str, int]:
    """读 ``custom_layer_input.json`` 的 ``order``：手填顺序优先于自动号码.

    ``order`` 里每项可以是 ``"动作:目标"``（与 ``_item_key`` 同格式），也可以是
    纯物品名——纯物品名会同时匹配「买/造/卖」三种键，先到先得。
    """
    root = Path(__file__).resolve().parents[2] / "data"
    d = _read(root / "custom_layer_input.json", {}) or {}
    raw = d.get("order") or []
    pins: dict[str, int] = {}
    n = 0
    for item in raw:
        n += 1
        s = str(item or "").strip()
        if not s:
            continue
        if ":" in s:
            pins[s] = n
            continue
        for act in ("sell", "craft", "buy"):
            pins[f"{act}:{s}"] = n
    return pins


# ------------------------------------------------------------------ 窗口


def _default_window(name: str, craft_hours: float) -> dict:
    """延迟导入，避免没网/没行情时整个模块导入失败."""
    try:
        from .windows import daily_craft_window
        return daily_craft_window(name, craft_hours)
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "note": f"窗口不可用：{type(exc).__name__}"}


def window_at(name: str, craft_hours: float = 0.0, *, now: float | None = None,
              window_fn: Callable[[str, float], dict] | None = None) -> tuple[float, dict]:
    """返回 ``(最早可做时刻, 窗口详情)``；算不出来就"现在做"（不阻塞）."""
    now = time.time() if now is None else now
    fn = window_fn or _default_window
    try:
        w = fn(name, craft_hours) or {}
    except Exception as exc:  # noqa: BLE001
        return now, {"available": False, "note": f"{type(exc).__name__}: {exc}"}
    if not w.get("available"):
        return now, w
    if w.get("in_window"):
        return now, w
    nxt = float(w.get("next_start_in_hours") or 0)
    return now + max(0.0, nxt) * 3600.0, w


# ------------------------------------------------------------------ 计划指纹


def plan_fingerprint(paths: list[Path] | None = None) -> str:
    """用户改了清单就换指纹 → 旧条目作废重排（不混着跑）."""
    root = Path(__file__).resolve().parents[2] / "data"
    paths = paths or [root / "custom_layer_input.json", root / "custom_layer_plan.json",
                      root / "custom_sell_list.json"]
    parts = []
    for p in paths:
        try:
            st = p.stat()
            parts.append(f"{p.name}:{int(st.st_mtime)}:{st.st_size}")
        except OSError:
            parts.append(f"{p.name}:-")
    return "|".join(parts)


# ------------------------------------------------------------------ 生成


def _plan_json_path() -> Path:
    return Path(__file__).resolve().parents[2] / "data" / "custom_layer_plan.json"


def _exchange_state_path() -> Path:
    return Path(__file__).resolve().parents[2] / "data" / "loop" / "exchange_done.json"


def _plan_id_of(doc: dict, path: Path) -> str:
    """计划身份 = 生成时刻（秒级）。重新生成计划 → id 变 → 累计账清零."""
    try:
        g = float(doc.get("generated_at") or 0)
    except (TypeError, ValueError):
        g = 0.0
    if g <= 0:
        try:
            g = path.stat().st_mtime
        except OSError:
            g = 0.0
    return f"{g:.0f}"


def load_exchange_state(plan_id: str) -> dict:
    """本次计划的兑换累计账：``{plan_id, done:{item:组}, blocked:{item:原因}}``.

    2026-11-25 用户口径「计划内累计」：填 N 组 = 整个计划只换 N 组，换够即停。
    计划换了（plan_id 不同）自动清零——旧账不能算到新计划头上。
    """
    p = _exchange_state_path()
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        d = {}
    if not isinstance(d, dict) or str(d.get("plan_id") or "") != str(plan_id):
        d = {"plan_id": str(plan_id), "done": {}, "blocked": {}}
    if not isinstance(d.get("done"), dict):
        d["done"] = {}
    if not isinstance(d.get("blocked"), dict):
        d["blocked"] = {}
    return d


def save_exchange_state(state: dict) -> None:
    """原子写（临时文件 + replace），写不进去就静默放弃——账本坏了最多多换一组."""
    p = _exchange_state_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(p)
    except Exception:  # noqa: BLE001
        pass


def _current_plan_id() -> str:
    p = _plan_json_path()
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return ""
    return _plan_id_of(doc, p)


def record_exchange(item: str, *, ok: bool, reason: str = "", groups: int = 1) -> dict:
    """兑换任务跑完后记一笔（由常驻循环调用）.

    * 成功 → ``done[item] += groups``，剩余组数随之减少；
    * 失败/blocked → 记进 ``blocked``，本计划内不再挂它（避免每批去撞同一个墙）。

    计数只看**兑换任务自己的执行结果**（弹窗 / 按钮翻转），不看防具台有没有开工，
    所以「开造了识别成失败、失败了识别成开始」不会污染这里的次数。
    """
    item = str(item or "").strip()
    pid = _current_plan_id()
    if not item or not pid:
        return {}
    st = load_exchange_state(pid)
    if ok:
        prev = int(st["done"].get(item) or 0)
        st["done"][item] = prev + max(1, int(groups or 1))
        st["blocked"].pop(item, None)
    else:
        st["blocked"][item] = str(reason or "failed")[:120]
    save_exchange_state(st)
    return st


def _declared_exchange_needs() -> dict[str, dict]:
    """清单里声明的兑换需求（``need>0`` 才算"真的用到"）.

    计划文件只会写**判定要换**的条目；被手填持有量误判成"够用"的条目
    （2026-11-28 钛合金：清单写 11、实际 1）在计划里是**不存在**的，
    所以这里从清单原件再读一遍，交给 ``_load_exchange_plan`` 用实读存量重判。
    """
    try:
        root = Path(__file__).resolve().parents[2] / "data"
        doc = json.loads((root / "custom_layer_input.json").read_text(encoding="utf-8"))
        raw = doc.get("exchange") or {}
    except Exception:  # noqa: BLE001
        return {}
    out: dict[str, dict] = {}
    for item, node in (raw or {}).items():
        try:
            need = int((node or {}).get("need") or 0)
        except (TypeError, ValueError):
            need = 0
        if need > 0:
            out[str(item)] = node or {}
    return out


def _load_exchange_plan(path: Path | None = None, ledger=None) -> list[dict]:
    """读出「本计划还要兑换哪些东西、各剩几组」.

    ``groups`` 已经是**剩余**组数（计划组数 − 已换），"换够即停"靠这个实现。
    每条带 ``_taken`` 标记，保证一次排程里同一个兑换品只挂给一个批次。

    2026-11-28 修正：给了 ``ledger`` 时，组数**按账本实读存量重算**
    （存量 < 触发线 → 换 1 组），不再沿用计划生成那一刻手填的持有量。
    手填值会过期：钛合金清单写 11、制造页实读 1，于是"判够用不换"，
    连带它的兑换料（清新橘味能量凝胶）永远进不了采购单，背心永远缺料。
    反过来高级燃料实读 7 却还在换，白花咖啡和弯刀。
    """
    out: list[dict] = []
    p = path or _plan_json_path()
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return out
    except Exception:  # noqa: BLE001
        return out
    pid = _plan_id_of(doc, p)
    st = load_exchange_state(pid)
    done_map = {str(k): int(v or 0) for k, v in (st.get("done") or {}).items()}
    # 2026-11-25 傍晚用户口径：兑换失败不要"一次就死"。
    # 「照旧执行，直到生产端识别到兑换物品不足、加进采购订单，在买入的执行
    #  过程中自然达成兑换」—— 所以 blocked 只用来**记录原因**，不再拦截重试。
    # 若以后想改成冷却重试，在这里加时间戳判断即可（blocked 值里已带秒数）。
    blocked = {str(k): str(v) for k, v in (st.get("blocked") or {}).items()}
    try:
        from .custom_layer import EXCHANGE_TRIGGER_HOLD as _TRIGGER
    except Exception:  # noqa: BLE001
        _TRIGGER = 4
    planned: dict[str, dict] = {}
    for e in doc.get("exchange") or []:
        item = str((e or {}).get("item") or "").strip()
        if item:
            planned[item] = e
    declared = _declared_exchange_needs()
    order = list(planned) + [k for k in declared if k not in planned]
    for item in order:
        e = planned.get(item) or {}
        try:
            g = int(e.get("groups") or 0)
        except (TypeError, ValueError):
            g = 0
        trigger = str(e.get("trigger") or "gap")
        if not item:
            continue
        if ledger is not None and item in (getattr(ledger, "materials", None) or {}):
            try:
                real = int(ledger.material(item) or 0)
            except Exception:  # noqa: BLE001
                real = None
            if real is not None:
                g = 1 if real < int(_TRIGGER) else 0
                trigger = "low(real)" if g else "real"
        base = int((declared.get(item) or {}).get("base_groups") or 0)
        if base > g:
            g, trigger = base, "base"
        if g <= 0:
            continue
        done = done_map.get(item, 0)
        remaining = g - done
        if remaining <= 0:
            continue
        out.append({"item": item, "groups": remaining, "plan_groups": g,
                    "done": done, "trigger": trigger,
                    "last_error": blocked.get(item, ""),
                    "_taken": False})
    return out


def _attach_exchange(ex_plan: list[dict], materials: list[dict],
                     gap: list[dict] | None = None) -> list[dict]:
    """挑出本批要带的兑换项.

    2026-11-25 用户口径：**买 0 也要兑换**。过去用「本批有没有买入」当开关，
    料齐就整批跳过兑换；现在兑换只看两件事：

    * 本批配方真的用到这个兑换品（不然换了也没处消耗）；
    * 本次计划还有剩余组数（累计账没换够）。

    ``gap`` 参数保留只为兼容旧调用，不再参与判断。
    """
    out: list[dict] = []
    if not ex_plan:
        return out
    try:
        from .custom_layer import _norm
    except Exception:  # noqa: BLE001
        _norm = None
    mats = set()
    if _norm is not None:
        for m in (materials or []):
            mats.add(_norm(str(m.get("name") or "")))
    for x in ex_plan:
        if x.get("_taken") or not x.get("groups"):
            continue
        if mats and _norm is not None and _norm(x["item"]) not in mats:
            continue
        x["_taken"] = True
        out.append({"item": x["item"], "groups": int(x["groups"])})
    return out


def _fac_en(cn: str) -> str | None:
    for en, name in A.FACILITY_NAMES.items():
        if name == cn or en == cn:
            return en
    return None


def _today_batches(store: LoopStore, now: float) -> dict[str, int]:
    """今天各设施已经开工几批（按账本 started_at 计）."""
    day_start = now - (now % 86400)
    out: dict[str, int] = {}
    for c in store.load_ledger().crafts:
        if float(c.get("started_at") or 0) >= day_start:
            fac = str(c.get("facility") or "")
            out[fac] = out.get(fac, 0) + 1
    return out


def _item_key(it: dict) -> str:
    p = it.get("params") or {}
    target = (p.get("name") or p.get("item") or p.get("output")
              or p.get("facility") or "")
    return f"{it.get('action')}:{target}"


def recent_failures(store: LoopStore, *, now: float | None = None,
                    window: float = FAIL_WINDOW) -> dict[str, int]:
    """最近 ``window`` 内每个目标的失败次数（用于退避）.

    没有这个，一条定位不到的售卖条目会**每轮重试一次**：白烧 30 秒界面时间，
    还会把日志刷满。连败 3 次就停 6 小时，等你在游戏里把位置改回来。
    """
    now = time.time() if now is None else now
    cnt: dict[str, int] = {}
    for it in store.load_schedule().items:
        if it.get("state") != "failed":
            continue
        if now - float(it.get("done_at") or 0) > window:
            continue
        key = _item_key(it)
        cnt[key] = cnt.get(key, 0) + 1
    return cnt


def last_failure_at(store: LoopStore, key: str, *, now: float | None = None,
                    window: float = FAIL_WINDOW) -> float:
    """同一目标最近一次失败的 ``done_at``；没有返回 0。用于指数式退避."""
    now = time.time() if now is None else now
    last = 0.0
    for it in store.load_schedule().items:
        if it.get("state") != "failed" or _item_key(it) != key:
            continue
        done = float(it.get("done_at") or 0)
        if now - done > window:
            continue
        last = max(last, done)
    return last


def _retry_at(store: LoopStore, key: str, base: float, fails: int, now: float, *,
              window: float = FAIL_WINDOW, step: float = FAIL_BACKOFF_MIN,
              cap: float = FAIL_BACKOFF_MAX, flat: bool = False) -> float:
    """把"现在就要做"的失败重试往后推：第 n 次连败等 n×step（封顶 cap）.

    用户要求「6 小时内持续尝试」而不是「3 次就静默 6 小时」：次数不设死线时，
    靠间隔逐步拉长（10 → 20 → 30 … 60 分钟）既不会每 10 分钟白烧界面，
    也不会把一件暂时卖不掉的货彻底放弃。

    ``flat=True``：不递增，每次都是 ``step``（卖单用，2026-11-25 用户口径
    「就在窗口内每 10 分钟重试，直到卖出」）。卖窗通常只有 1–2 小时，
    递增到 60 分钟等于窗口内只能试 2 次。
    """
    if fails <= 0:
        return base
    last = last_failure_at(store, key, now=now, window=window)
    if last <= 0:
        return base
    gap = step if flat else min(cap, step * fails)
    return max(base, last + gap)


def sell_gate(cfg: dict, name: str, *, now: float | None = None,
              window_fn: Callable[[str, float], dict] | None = None
              ) -> tuple[bool, float, str]:
    """上架执行前的窗口闸：``(现在能不能卖, 最早可卖时刻, 说明)``.

    排程阶段已经把 enforce 的售卖条目排到窗口时刻，但计划是提前算的：
    游戏关过、循环被暂停、行情刷新导致窗口移动，都会让"到点了"这件事失真。
    所以真上架前**再判一次**——这正是"窗口判定接到循环里"的那一步。
    ``advise``（默认）永远返回可卖，只把窗口写进说明。
    """
    now = time.time() if now is None else now
    craft_respect = str((cfg.get("custom_craft") or {}).get("respect_windows")
                        or "advise").lower()
    respect = str((cfg.get("custom_sell") or {}).get("respect_windows")
                  or craft_respect).lower()
    # advise 直接放行，连行情都不查：上架路径上每次多一次网络调用不值得
    if respect != "enforce":
        return True, now, "advise：不卡卖窗"
    at, w = window_at(name, 0.0, now=now, window_fn=window_fn)
    if at <= now + 1:
        return True, now, "在卖窗内"
    return False, at, (f"不在卖窗（最佳 {w.get('best_sell_hours')} 点），"
                       f"推迟到 {time.strftime('%H:%M', time.localtime(at))}")


def _material_gap(ledger, cand: Any, qty: int,
                  extra_have: dict[str, int] | None = None,
                  reserve_mult: int = 3) -> list[dict]:
    """按账本推演算材料缺口。账本会漂，但漂错只导致"多买一点"或"开工被 blocked"，
    不会造成错误提交——所以这里只用来"顺手把料买齐"，不做硬判。

    ``extra_have``：本批**即将通过兑换拿到**的数量。不扣掉它就会出现
    "既花兑换料换 4 个、又去交易行买 1 个"的重复采购（2026-11-25 实测）。

    ``reserve_mult``：备料倍数（2026-11-25 用户口径 = 3）。
    这批需要 n，目标库存是 3n，账本里已有 m 就买 3n−m；
    ≤0 时这一项不进买入清单——白天价格不合适的单子没成交，
    下一轮对账后 m 变了，会重新按 3n−m 算，不会一直挂着旧数量。
    """
    gaps: list[dict] = []
    extra = extra_have or {}
    try:
        mult = max(1, int(reserve_mult or 1))
    except (TypeError, ValueError):
        mult = 1
    try:
        from .custom_layer import EXCHANGE_ITEMS as _EX
        ex_items = set(_EX)
    except Exception:  # noqa: BLE001
        ex_items = set()
    for m in (getattr(cand, "materials", None) or []):
        name = str(m.get("name") or "")
        # 兑换品（钛合金 / 高级燃料）不进买入清单：交易行根本买不到，
        # 挂一条注定 blocked 的买单只会白跑一轮导航。它们只走兑换那一步，
        # 兑换完还不够就 blocked，等下一轮再换（2026-11-25 傍晚口径）。
        if name in ex_items:
            continue
        need = int(m.get("qty") or 0) * qty
        have = ledger.material(name) + max(0, int(extra.get(name) or 0))
        gap = need * mult - have
        if gap > 0 and name:
            gaps.append({"name": name, "qty": int(gap),
                         "reason": f"备料 {need * mult}（{mult}×{need}）− 有 {have}"})
    return gaps


def _merge_gaps(*parts: list[dict]) -> list[dict]:
    """把几份缺口按材料名合并（数量相加，原因保留第一条）."""
    acc: dict[str, dict] = {}
    for gs in parts:
        for g in gs or []:
            name = str((g or {}).get("name") or "")
            if not name:
                continue
            cur = acc.get(name)
            if cur is None:
                acc[name] = {"name": name, "qty": int(g.get("qty") or 0),
                             "reason": str(g.get("reason") or "")}
            else:
                cur["qty"] = int(cur["qty"]) + int(g.get("qty") or 0)
    return list(acc.values())


def _exchange_material_gap(batch_ex: list[dict], ledger) -> list[dict]:
    """本批兑换要用、但仓库里没有的**兑换料**（挂耳咖啡 / 海盗弯刀 / 处理器 / 凝胶）.

    2026-11-25 傍晚用户口径：兑换料不够时不要停在「一键补齐」等人工，
    要把它**加进采购订单**——买入那一步在价格允许时买回来，买到了下一轮
    自然就换得成。价格准则照旧（和普通材料一样受上限约束）。

    2026-12-04 修正：只加 ``buyable`` 的料。机械工蜂模型的料（海盗金币 /
    高级咖啡豆）不可交易，之前在 resident 侧过滤了、这里没过滤，于是每轮都
    生成买入单去交易行搜；01:16/01:33 还因为模糊匹配搜到「亮闪闪的海盗金币」
    各花 58,234 买了两枚——用户口径明确这两样「不可加入买入清单」。
    """
    out: list[dict] = []
    if not batch_ex:
        return out
    try:
        from .custom_layer import exchange_table
        tab = exchange_table()
    except Exception:  # noqa: BLE001
        return out
    for b in batch_ex:
        item = str((b or {}).get("item") or "")
        spec = tab.get(item) or {}
        groups = max(1, int((b or {}).get("groups") or 1))
        for m in spec.get("materials") or []:
            name = str((m or {}).get("name") or "")
            if not name:
                continue
            if not (m or {}).get("buyable", True):
                continue
            need = int(m.get("qty") or 0) * groups
            try:
                have = int(ledger.material(name) or 0)
            except Exception:  # noqa: BLE001
                have = 0
            if need - have > 0:
                out.append({"name": name, "qty": int(need - have),
                            "reason": f"兑换 {item} {groups} 组要 {need} − 有 {have}"})
    return out


def _exchange_output(batch_ex: list[dict]) -> dict[str, int]:
    """本批兑换能拿到多少（按 exchanges.json 的每组产出算）."""
    out: dict[str, int] = {}
    if not batch_ex:
        return out
    try:
        from .custom_layer import exchange_table
        tab = exchange_table()
    except Exception:  # noqa: BLE001
        return out
    for b in batch_ex:
        spec = tab.get(b.get("item") or "") or {}
        per = int(spec.get("output_qty") or 0)
        if per > 0:
            out[b["item"]] = out.get(b["item"], 0) + per * int(b.get("groups") or 0)
    return out


def build_entries(cfg: dict, store: LoopStore | None = None, *, now: float | None = None,
                  window_fn: Callable[[str, float], dict] | None = None,
                  craft_cutoff: float | None = None) -> dict:
    """算出该排哪些待办。**只读账本与配置，不点界面、不写盘。**

    返回 ``{"entries": [...], "notes": [...], "fingerprint": str}``，
    真正写盘交给 :func:`apply_entries`。

    ``craft_cutoff``：过了这个时刻就**不再开新批次**，只保留领取/上架/核对。
    开了也赶不及在收工前领到，等于白占材料白花钱（2026-11-23「跑到明天 12 点」
    场景：12:00 收工，8 小时后完工的批次 04:30 起就不该再开）。
    """
    store = store or LoopStore()
    now = time.time() if now is None else now
    loop = cfg.get("loop") or {}
    claim_delay = float(loop.get("claim_delay_seconds", CLAIM_DELAY))
    check_interval = float(loop.get("check_interval_seconds", CHECK_INTERVAL))
    max_batches = int(loop.get("max_batches_per_day", MAX_BATCHES_PER_DAY))
    auto_sell = bool(loop.get("auto_sell", True))
    keep = loop.get("keep_batches") or {}
    # 备料倍数（2026-11-25 用户口径）：需要 n → 目标库存 3n，已有 m → 买 3n−m。
    # 放在 config 里可改；0/缺省按 3。改小只会少买，不会影响开工判定（料不够=blocked）。
    try:
        reserve_mult = max(1, int(loop.get("reserve_mult", 3) or 3))
    except (TypeError, ValueError):
        reserve_mult = 3
    # 窗口(最佳开工/最佳售卖时段)是"建议"还是"命令"：
    #   advise（默认，config 里就是它）→ 只记备注，该干就干；
    #   enforce → 严格等到窗口。
    # 2026-11-23 01:40 实跑踩到：advise 却按窗口把三批开工推到 08:42/13:42/19:42，
    # 等于"今晚什么都不做"——夜班场景必须立刻开工。
    respect = str((cfg.get("custom_craft") or {}).get("respect_windows")
                  or "advise").lower()
    enforce_windows = respect == "enforce"
    # 售卖单独的开关（2026-11-24）：一个 respect_windows 同时管"开工"和"上架"太粗——
    # 用户想"只在卖窗卖"，但 enforcing 开工会把 8 小时的批次推到下一个开工窗口
    # （实测 TTV 会被推到 19:14，今晚等于不造）。所以拆开：
    #   custom_sell.respect_windows 不填 → 跟随 custom_craft 的老行为（向后兼容）
    respect_sell = str((cfg.get("custom_sell") or {}).get("respect_windows")
                       or respect).lower()
    enforce_sell = respect_sell == "enforce"
    # 失败退避（2026-11-24）：默认从"连败 3 次静默 6 小时"改成"6 小时内持续尝试"。
    #   fail_limit = 0 → 永不放弃（靠间隔退避控制频率）；>0 才在窗口内真正暂停。
    fail_limit = int(loop.get("fail_limit", FAIL_LIMIT) or 0)
    fail_window = float(loop.get("fail_window_hours", FAIL_WINDOW / 3600.0)
                        or FAIL_WINDOW / 3600.0) * 3600.0
    fail_step = float(loop.get("fail_backoff_minutes", FAIL_BACKOFF_MIN / 60.0)) * 60.0
    fail_cap = float(loop.get("fail_backoff_max_minutes", FAIL_BACKOFF_MAX / 60.0)) * 60.0
    # 卖单的失败重试间隔（固定、不递增）：2026-11-25 用户口径「窗口内每 10 分钟
    # 重试直到卖出」。卖窗常常只有 1–2 小时，递增到 60 分钟等于只试两次。
    sell_retry = float(loop.get("sell_retry_minutes", 10.0) or 10.0) * 60.0

    ledger = store.load_ledger()
    fails = recent_failures(store, now=now, window=fail_window)
    entries: list[dict] = []
    notes: list[str] = []

    # ---------------------------------------------------------- 1 领取
    for c in ledger.working():
        fac = str(c.get("facility") or "")
        if not fac:
            continue
        finish = float(c.get("finish_at") or 0)
        at = max(now, finish + claim_delay)
        entries.append({"at": at, "action": "claim",
                        "params": {"facility": fac},
                        "note": f"{A.FACILITY_NAMES.get(fac, fac)} 完工领取"})

    # ---------------------------------------------------------- 2 售卖
    if auto_sell:
        try:
            from . import custom_sell as CS
            from .custom_layer import _norm
            # 还在制的东西现在没货可卖：等它完工、领到手再排上架，
            # 否则每轮都会拿空仓库去核对（白烧 10 秒/件）。
            working_finish: dict[str, float] = {}
            working_fac_finish: dict[str, float] = {}
            for c in ledger.working():
                key = _norm(str(c.get("output") or ""))
                fin = float(c.get("finish_at") or 0)
                if key:
                    working_finish[key] = fin
                fac_cn = A.FACILITY_NAMES.get(str(c.get("facility") or ""), "")
                if fac_cn and fin > working_fac_finish.get(fac_cn, 0):
                    working_fac_finish[fac_cn] = fin
            # 产物 → 所属设施（对账认领的批次没有产物名，只能按设施保守判断）
            fac_of: dict[str, str] = {}
            try:
                from . import custom_layer as CL3
                for fac_cn, rows in CL3.load_candidates().items():
                    for c in rows:
                        fac_of[_norm(c.output)] = fac_cn
            except Exception:  # noqa: BLE001
                pass
            # 已经领到手的成品（账本 state=done → 玩家已收进仓库）。
            # 2026-11-24 实跑踩到的"最严重问题"：01:24 领完 240 发 TTV 立刻开工新
            # 一批，排程只看到"工作台还在制"，就把卖单从 01:28 推到 09:32、再推到
            # 17:45——一整天 480 发压在仓库里没上架。
            # 有成品在手就必须现在卖，"同名下一批在制"与它无关。
            claimed_ready = {
                _norm(str(c.get("output") or ""))
                for c in ledger.crafts
                if str(c.get("state") or "") == "done"
            }
            claimed_ready.discard("")
            listed = {str(it.get("name") or "") for it in ledger.open_listings()}
            # 今日「这一批」已经上架成功过的，不要再排一遍（2026-11-29 补）.
            # 提交账本里 done 是永久拦截：同一 (name,qty,day,gen) 再来一次，
            # ``loop_lock.begin`` 直接返回 duplicate，``resident._sell_one``
            # 按"已挂单"返回成功、什么都不做 —— 排进去只会每 10 分钟抢一次
            # 游戏窗口、白跑一趟仓库整理（01:20/01:31/01:41/02:11/02:26 实测）。
            # gen 与 resident._sell_key 的口径必须一字不差，否则算出的键对不上。
            from .loop_lock import CommitLog
            done_sell: set[str] = set()
            day_key = time.strftime("%Y%m%d", time.localtime(now))
            try:
                done_sell = {c.key for c in CommitLog(store.root).load()
                             if c.state == "done"}
            except Exception as exc:  # noqa: BLE001 - 读不到就退回旧行为
                notes.append(f"读提交账本失败（上架去重降级为仅靠挂单）：{exc!r}")
            for e in CS.load_list():
                if e.name in listed:
                    notes.append(f"{e.name} 已在挂单，跳过排程")
                    continue
                if done_sell:
                    gen = sum(1 for c in ledger.crafts
                              if str(c.get("output") or "").strip() == e.name.strip())
                    sk = CommitLog.key_of("sell", name=e.name, qty=int(e.qty),
                                          day=day_key, gen=gen)
                    if sk in done_sell:
                        notes.append(f"{e.name} 今日这批已上架成功过"
                                     f"（提交账本 done），跳过排程")
                        continue
                key = f"sell:{e.name}"
                n_fail = fails.get(key, 0)
                if fail_limit > 0 and n_fail >= fail_limit:
                    notes.append(f"{e.name} 连续失败 {n_fail} 次，"
                                 f"暂停 {fail_window / 3600:.0f} 小时再试"
                                 f"（fail_limit={fail_limit}，配 0 可改为持续尝试）")
                    continue
                at, w = window_at(e.name, 0.0, now=now, window_fn=window_fn)
                note = ("在卖窗内，立即上架" if at <= now + 1
                        else f"等到 {time.strftime('%H:%M', time.localtime(at))} 卖窗")
                if not enforce_sell and at > now + 1:
                    notes.append(f"{e.name} 最佳卖窗 {time.strftime('%H:%M', time.localtime(at))}，"
                                 f"按 advise 现在就卖（价格底线照旧生效）")
                    at = now
                    note = "advise：不在最佳卖窗也照卖"
                at = _retry_at(store, key, at, n_fail, now, window=fail_window,
                               step=sell_retry, cap=fail_cap, flat=True)
                if n_fail:
                    note += (f"；连败 {n_fail} 次，"
                             f"{max(0.0, (at - now) / 60):.0f} 分钟后重试")
                if _norm(e.name) in claimed_ready:
                    # 手上有货：不受"同产物/同设施的新批次还在制"影响，直接按当前
                    # 时刻卖（价格底线与卖窗闸门照旧在下单前生效）。
                    pass
                else:
                    fin = working_finish.get(_norm(e.name), 0.0)
                    if not fin:
                        fac_cn = fac_of.get(_norm(e.name), "")
                        fin = working_fac_finish.get(fac_cn, 0.0)
                    if fin > now:
                        wait_at = fin + claim_delay + 300
                        if wait_at > at:
                            at = wait_at
                            note = (f"等 {e.name} 完工并领取后再上架（"
                                    f"{time.strftime('%H:%M', time.localtime(fin))} 完工）")
                    elif fin:
                        # 已完工但账本还没领取：必须先领再卖，否则拿空仓库去核对
                        # （2026-11-22 医疗箱就是这样落空的）
                        at = max(at, now + claim_delay + 60)
                        note = f"{e.name} 已完工待领，先领取再上架"
                entries.append({
                    "at": at, "action": "sell",
                    "params": e.to_dict(),
                    "retry": bool(n_fail),
                    "note": note,
                })
        except Exception as exc:  # noqa: BLE001
            notes.append(f"读取售卖清单失败：{type(exc).__name__}: {exc}")

    # ---------------------------------------------------------- 3 开工（按意愿）
    if craft_cutoff is not None and now >= craft_cutoff:
        if keep:
            notes.append(f"已过开工截止 {time.strftime('%H:%M', time.localtime(craft_cutoff))}："
                         f"不再开新批次（只领取 / 上架 / 核对）")
        keep = {}
    # 本计划的兑换项（2026-11-25 接执行链）。只有第三层「保底组数」>0 时才会有，
    # 默认 0 → 这里恒为空，行为与旧版完全一致（等价于"兑换永不执行"）。
    ex_plan = _load_exchange_plan(ledger=ledger)
    if ex_plan:
        notes.append("本计划含兑换：" + "、".join(
            f"{e['item']}×{e['groups']}组（{e['trigger']}）" for e in ex_plan))

    if keep:
        working_cnt: dict[str, int] = {}
        for c in ledger.working():
            fac = str(c.get("facility") or "")
            working_cnt[fac] = working_cnt.get(fac, 0) + 1
        done_today = _today_batches(store, now)
        targets: list[dict] = []
        try:
            from . import custom_layer as CL
            targets = list(CL.load_input().targets or [])
        except Exception as exc:  # noqa: BLE001
            notes.append(f"读取自定义目标失败：{type(exc).__name__}: {exc}")
        for t in targets:
            fac_cn = str(t.get("facility") or "")
            fac = _fac_en(fac_cn)
            if not fac:
                continue
            want = int(keep.get(fac_cn) or keep.get(fac) or 0)
            if want <= 0:
                continue
            have = working_cnt.get(fac, 0)
            if have >= want:
                continue
            if done_today.get(fac, 0) >= max_batches:
                notes.append(f"{fac_cn} 今天已开工 {done_today.get(fac, 0)} 批，"
                             f"达到上限 {max_batches}，不再排")
                continue
            out = str(t.get("output") or "")
            if not out:
                continue
            cand = None
            try:
                from . import custom_layer as CL2
                for c in (CL2.load_candidates().get(fac_cn) or []):
                    if CL2._norm(c.output) == CL2._norm(out):
                        cand = c
                        break
            except Exception as exc:  # noqa: BLE001
                notes.append(f"读取配方失败（{out}）：{type(exc).__name__}")
            hours = (cand.craft_seconds / 3600.0) if cand else 8.0
            qty = int(t.get("qty") or 1)
            ckey = f"craft:{out}"
            n_fail_c = fails.get(ckey, 0)
            if fail_limit > 0 and n_fail_c >= fail_limit:
                notes.append(f"{out} 连续开工失败 {n_fail_c} 次，"
                             f"暂停 {fail_window / 3600:.0f} 小时（先看日志里的失败原因；"
                             f"fail_limit={fail_limit}）")
                continue
            gap = _material_gap(ledger, cand, qty, reserve_mult=reserve_mult)
            # 兑换先定下来，再按"兑换能拿到多少"重算缺口：
            # 换 4 个能覆盖缺口时，买入就是 0（买 0 也要走兑换那一步）。
            batch_ex = _attach_exchange(ex_plan, getattr(cand, "materials", []) or [], gap)
            if batch_ex:
                gap = _merge_gaps(
                    _material_gap(ledger, cand, qty, _exchange_output(batch_ex),
                                  reserve_mult=reserve_mult),
                    # 兑换料也进采购订单（价格准则照旧），买到下一轮就能换
                    _exchange_material_gap(batch_ex, ledger))
            at, w = window_at(out, hours, now=now, window_fn=window_fn)
            if w.get("available") and not w.get("in_window") and at > now + 1:
                if enforce_windows:
                    notes.append(f"{out} 不在最佳开工窗口，等到 "
                                 f"{time.strftime('%H:%M', time.localtime(at))}"
                                 f"（最佳开工 {w.get('best_start_hours')} 点）")
                else:
                    notes.append(f"{out} 最佳开工时段 {w.get('best_start_hours')} 点，"
                                 f"按 advise 现在就开工（{hours:.1f} 小时后完工）")
                    at = now
            if gap:
                txt = "、".join(f"{g['name']}×{g['qty']}" for g in gap)
                notes.append(f"{out} 材料缺口：{txt}（同一任务内先买后造，仍受价格上限约束）")
            at = _retry_at(store, ckey, at, n_fail_c, now, window=fail_window,
                           step=fail_step, cap=fail_cap)
            if n_fail_c:
                notes.append(f"{out} 开工失败 {n_fail_c} 次，"
                             f"{max(0.0, (at - now) / 60):.0f} 分钟后重试")
            # 兑换是「买」的附属步骤：只挂在真正用到该兑换品的批次上，
            # 每项只挂一次（不给三台设施重复换）。gap 为空时只有用户手填了
            # 保底组数（trigger=base）才挂——否则「没买就不换」。
            if batch_ex:
                notes.append(
                    f"{out} 附带兑换 " + "、".join(f"{b['item']}×{b['groups']}组"
                                                 for b in batch_ex))
            entries.append({
                "at": at, "action": "craft",
                "params": {"facility": fac, "output": out, "qty": qty,
                           "craft_seconds": int(round(hours * 3600 * qty)),
                           "buy": gap, "exchange": batch_ex},
                "retry": bool(n_fail_c),
                "note": f"{fac_cn} 开工 {out}"
                        + (f"（含 {len(gap)} 项买入）" if gap else "")
                        + (f"（含兑换 {len(batch_ex)} 项）" if batch_ex else ""),
            })

    # ------------------------------------------- 3.5 计划级兑换（兜底，2026-11-25）
    #
    # 兑换原本只挂在「本轮真的要开工的批次」上。实跑暴露一个洞：
    # 钛合金是给防具台背心用的，而背心 19:23 已经开工、本轮没有它的 craft 条目
    # （``working_cnt >= want`` 直接 continue）→ 没人认领 → 兑换整段消失，
    # 累计账里既没 done 也没 blocked，用户看到的就是「料够却一直不换」。
    #
    # 用户口径是「计划内累计账，换够即停」——兑换本来就该是**计划级**步骤，
    # 不该被某个批次的开工状态绑死。这里把没被任何 craft 认领的剩余组数
    # 补成一条条目：先买兑换料（价格准则照旧），再去军需处换。
    #
    # 时刻（2026-11-25 夜用户明确）：**兑换不是独立任务，是买的附属步骤**——
    # 什么时候买就什么时候兑换。所以这里不给自己排节奏，直接对齐「同一批开工
    # /买入」的时刻：那一轮先买料，买完（同一次执行）立刻换。本轮根本没有开工
    # 批次（料齐 / 宿主在制）时，没有"买"可伴随，就在本轮换掉。
    leftovers: list[dict] = []
    for x in ex_plan:
        if x.get("_taken") or not x.get("groups"):
            continue
        x["_taken"] = True
        leftovers.append({"item": x["item"], "groups": int(x["groups"])})
    if leftovers:
        ex_buy = _exchange_material_gap(leftovers, ledger)
        txt = "、".join(f"{b['item']}×{b['groups']}组" for b in leftovers)
        if ex_buy:
            notes.append("兑换料缺口：" + "、".join(
                f"{g['name']}×{g['qty']}" for g in ex_buy) + "（仍受价格上限约束）")
        batch_at = min((float(e["at"]) for e in entries
                        if e.get("action") == "craft"), default=None)
        at_ex = batch_at if batch_at is not None else now
        entry = {
            "at": at_ex, "action": "exchange",
            # item 只用于失败计数/去重 key（_item_key），不参与执行
            "params": {"item": "+".join(b["item"] for b in leftovers),
                       "exchange": leftovers, "buy": ex_buy},
            "retry": False,
            "note": f"兑换 {txt}" + (f"（含 {len(ex_buy)} 项买入）" if ex_buy else ""),
        }
        # 退避就用全局那套（fail_backoff_minutes，连败递增），不造特例。
        ekey = _item_key(entry)
        n_fail_ex = fails.get(ekey, 0)
        if n_fail_ex:
            entry["at"] = _retry_at(store, ekey, at_ex, n_fail_ex, now,
                                    window=fail_window, step=fail_step,
                                    cap=fail_cap)
            entry["retry"] = True
            notes.append(f"兑换 {txt} 上次没换成（{n_fail_ex} 次），"
                         f"{max(0.0, (entry['at'] - now) / 60):.0f} 分钟后重试")
        entries.append(entry)

    # ---------------------------------------------------------- 4 挂单核对
    # 固定锚点 + 「到期即 now」（2026-11-25 二次修复）。
    #
    # 第一版写的是「没锚点 → now + 600s」，而常驻循环的睡醒周期**正好也是 600s**：
    # 每一轮重排都把目标推到 10 分钟后，10 分钟后新一轮又推 10 分钟 —— 永远差一步。
    # 日志实证：13:14→13:23、13:23→13:33，check 被推了 65 轮，一次都没执行。
    #
    # 正确写法：只要「该核对了」，到点时刻就写 **now**，本轮立刻进 due；
    # 只有「还没到期」才写未来时刻。这样重排多少次都不会把它推走。
    try:
        check_anchor = float(MetaStore(store.root).load().last_check_ok or 0)
    except Exception as exc:  # noqa: BLE001
        notes.append(f"读取核对锚点失败：{type(exc).__name__}")
        check_anchor = 0.0
    due_at = (check_anchor + check_interval) if check_anchor > 0 else 0.0
    check_at = now if due_at <= now + 1 else due_at
    if check_anchor <= 0:
        notes.append("还没有成功核对过（无锚点）：本轮立即核对一次")
    n_fail_check = fails.get("check:", 0)
    check_at = _retry_at(store, "check:", check_at, n_fail_check, now,
                         window=fail_window, step=fail_step, cap=fail_cap)
    check_note = "交易行挂单/余额核对"
    if n_fail_check:
        check_note += (f"；连败 {n_fail_check} 次，"
                       f"{max(0.0, (check_at - now) / 60):.0f} 分钟后重试")
    entries.append({"at": check_at, "action": "check", "params": {},
                    "retry": bool(n_fail_check), "note": check_note})

    # ------------------------------------------------- 4.5 买入清单最后一道闸
    # 用户口径 2026-12-04：机械工蜂模型 / 海盗金币 / 高级咖啡豆 不可加入买入清单。
    # 放在这里（而不是每处生成 gap 的地方各判一次）是为了兜住所有路径：craft
    # 缺口、兑换缺口、计划级兜底兑换，都要经过这一步。
    dropped = strip_never_buy(entries, cfg)
    if dropped:
        uniq = sorted(set(dropped))
        notes.append("以下物品不可买入，已从买入清单剔除：" + "、".join(uniq))

    # ---------------------------------------------------------- 5 取号 + 排成一条主轴
    # 「四条轴投影到一条主轴」：上面每一段只决定"我最早几点能做"，这里统一发号，
    # 再按 (同时到点 → 买/兑换/造/卖 → 号码) 排出唯一顺序。
    try:
        tickets = TicketStore(store.root).assign(
            [_item_key(e) for e in entries], _pins_from_input())
    except Exception as exc:  # noqa: BLE001
        notes.append(f"取号失败（按 0 排）：{type(exc).__name__}")
        tickets = {}
    for e in entries:
        e["ticket"] = int(tickets.get(_item_key(e), 0))
    entries.sort(key=lambda e: (
        int(float(e.get("at") or 0) // TIME_BUCKET),
        ACTION_CLASS.get(str(e.get("action")), 9),
        int(e.get("ticket") or 0),
    ))
    return {"entries": entries, "notes": notes, "fingerprint": plan_fingerprint()}


def apply_entries(store: LoopStore, built: dict, *, now: float | None = None,
                  replace: bool = False) -> int:
    """把算出来的条目写进排程表（同 action+params 去重）.

    ``replace=True``：先清掉未完成的旧条目（清单改了/换策略时用），再写新的。
    返回新增条数。
    """
    now = time.time() if now is None else now
    sched = store.load_schedule()
    if replace:
        sched.items = [it for it in sched.items if it.get("state") != "pending"]
    added = 0
    for e in built.get("entries") or []:
        rec = sched.add(float(e["at"]), str(e["action"]), dict(e.get("params") or {}),
                        dedupe=True, note=str(e.get("note") or ""))
        if rec is not None:
            # 标记"这条是为失败重试排的"，next_wake 靠它区分
            # 「已经排好重试时刻」和「刚失败、还没重排」两种情况。
            if e.get("retry"):
                rec["retry"] = True
            if e.get("ticket"):
                rec["ticket"] = int(e["ticket"])
            added += 1
    sched.drop_done(3 * 86400, now)
    store.save_schedule(sched)
    return added


def next_wake(store: LoopStore, *, now: float | None = None,
              idle_max: float = IDLE_MAX, sleep_to_next: bool = True,
              retry_window: float = FAIL_WINDOW,
              retry_poll: float = FAIL_BACKOFF_MIN) -> tuple[float, str]:
    """下一次该醒的时刻.

    ``sleep_to_next=True``（默认，2026-11-24 起）：**有待办就直接睡到那件事**，
    不再按 ``idle_max`` 切碎。制造周期 8 小时的时候，旧行为会白醒 48 次
    （每次只是读几份 JSON 重排，什么也不做，纯刷日志）。F12 / 让位仍在
    ``sleep_until`` 的 2 秒心跳里响应，不依赖这个轮询。

    ``retry_window`` / ``retry_poll``：窗口内有失败记录时**不能睡到 6 小时外的
    核对**——退避时刻是"重排时"才换算出来的，睡过去就等于永不重试。这种情况
    按 ``retry_poll``（= `fail_backoff_minutes`，默认 10 分钟）醒来重排一次，
    拿新的退避时刻，排完再睡。

    只有"一条待办都没有"时才用 ``idle_max`` 空转，等失败记录过期之类的事。
    """
    now = time.time() if now is None else now
    sched = store.load_schedule()
    pend = sched.pending()
    if pend and float(pend[0].get("at") or 0) <= now:
        # 到期却没执行掉（多半是"游戏不在前台"被跳过）。别睡 30 分钟，
        # 5 分钟后再试；也不立刻重试，否则窗口失焦时会变成 2 秒一次的死循环。
        return min(now + 300.0, now + idle_max), "有到期未执行的待办，稍后重试"
    at = sched.next_at(now)
    if at is None:
        return now + idle_max, "无待办，空闲轮询"
    retry_at = None
    if sleep_to_next and retry_window > 0:
        recent_fail = any(it.get("state") == "failed"
                          and now - float(it.get("done_at") or 0) <= retry_window
                          for it in sched.items)
        # 已经排好重试时刻（条目带 retry 标记）就直接睡到那条，
        # 不必每 10 分钟醒来空看一遍。
        scheduled_retry = any(it.get("retry") for it in pend)
        if recent_fail and not scheduled_retry:
            retry_at = now + max(60.0, min(retry_poll, retry_window))
    if retry_at is not None and retry_at < at:
        return retry_at, "有失败记录等重试，先醒来按退避重排"
    gap = at - now
    if gap <= idle_max:
        return max(now, at), "到点执行"
    if sleep_to_next:
        return at, f"直接睡到最近待办（{gap / 3600:.1f}h 后，中途清单改动会提前醒）"
    return now + idle_max, f"最近待办还有 {gap / 3600:.1f}h，先空闲轮询"


def need_full_reconcile(cfg: dict, store: LoopStore, *, now: float | None = None) -> bool:
    """是否该做一次"完整对账"（含交易行）。启动那次由调用方强制。"""
    now = time.time() if now is None else now
    loop = cfg.get("loop") or {}
    interval = float(loop.get("full_reconcile_seconds", 6 * 3600))
    meta = MetaStore(store.root).load()
    return (now - float(meta.last_full_reconcile or 0)) >= interval


def pending_view(store: LoopStore, *, now: float | None = None, limit: int = 20) -> list[dict]:
    """给日志/报告用的可读排程视图."""
    now = time.time() if now is None else now
    out = []
    for it in store.load_schedule().pending()[:limit]:
        at = float(it.get("at") or 0)
        out.append({"at": time.strftime("%m-%d %H:%M", time.localtime(at)),
                    "in": f"{(at - now) / 60:+.0f}min",
                    "action": it.get("action"), "params": it.get("params"),
                    "note": it.get("note")})
    return out


def main(argv: list[str] | None = None) -> int:
    """命令行预览排程（不写盘、不点游戏）."""
    import argparse

    ap = argparse.ArgumentParser(description="预览排程")
    ap.add_argument("--write", action="store_true", help="写入 schedule.json")
    ap.add_argument("--no-window", action="store_true", help="跳过行情窗口（离线预览）")
    args = ap.parse_args()

    from . import config as config_mod
    cfg = config_mod.load()
    fn = (lambda name, hours: {"available": False}) if args.no_window else None
    built = build_entries(cfg, window_fn=fn)
    print(json.dumps({"entries": built["entries"], "notes": built["notes"]},
                     ensure_ascii=False, indent=2, default=str))
    if args.write:
        n = apply_entries(LoopStore(), built)
        print(f"写入 {n} 条")
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
