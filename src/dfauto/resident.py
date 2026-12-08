# -*- coding: utf-8 -*-
"""常驻入口：对账 → 执行到期条目 → 重排程 → 睡到下一件事.

这是"关掉再开也能接着干"的那一层。和 ``tools/full_econ_run.py`` 的分工：

* ``full_econ_run``：**跑有限轮**（一次实跑、出一份报告），适合白天盯着看；
* 本文件：**跑到你按 F12**，中间跨制造周期、跨进程启停，状态全在磁盘上。

一轮做什么::

    对账（读槽位/交易行/材料，纠正账本）
      → 重排程（按当前账本+完工时刻+窗口，整表重算）
      → 执行到期条目（claim / sell / craft+buy / check）
      → 睡到 min(最近待办, 10 分钟)

**顺序不能反**：先排程再执行，保证"现在做"是针对当前现实算出来的；否则上一轮
排的过期条目（那时以为能卖，其实还在制）会被立刻当成"到点"执行。

安全口径（与 GUI/总程序共用，不新开旁路）：

* 提交全部走 ``submit_guard.authorized_action`` + ``ModeController``（沿用 services）；
* 每次提交前先写 :class:`CommitLog`（结果不明时**禁止自动重放**）；
* 同一时刻只能有一个"会点界面"的进程（:class:`OwnerLock`）；
* 你切出游戏超过 15 秒 → 暂停点击（不截图、不抢焦点），回到游戏 20 秒后自动接上。

用法::

    python tools/custom_loop.py --once --rehearse   # 演练一轮：只对账+打印，不提交
    python tools/custom_loop.py --once              # 实跑一轮
    python tools/custom_loop.py                     # 常驻，F12 停
    python tools/dfauto_guard.py                    # 带看护的常驻（推荐无人值守）
"""
from __future__ import annotations

import argparse
import faulthandler
import json
import os
import re
import sys
import threading
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]      # ...\DFAuto

from . import config as config_mod
from . import batch_fsm as BF
from . import loop_plan as LP
from . import reconcile as RC
from .duty import LoopStore
from .loop_lock import CommitLog, OwnerLock

STAMP = datetime.now().strftime("%Y%m%d_%H%M%S")
LOGDIR = ROOT / "logs"
LOGDIR.mkdir(exist_ok=True)
LOGFILE = LOGDIR / f"custom_loop_{STAMP}.log"
FLAG_PATH = ROOT / "data" / "f9_emergency_stop.flag"

_stop = threading.Event()
_phase = {"name": "boot"}
_lock = threading.Lock()

EXIT_OK, EXIT_ERROR, EXIT_LOCKED, EXIT_NEED_HUMAN = 0, 1, 2, 3


def request_stop() -> None:
    """请求停止（GUI 按钮 / F12 都走这里）。线程安全：Event.set 本身可重入."""
    _stop.set()


def clear_stop() -> None:
    """启动前清掉上一次的停止信号（否则一进循环就退出）."""
    _stop.clear()


def stop_requested() -> bool:
    return _stop.is_set()


# --------------------------------------------------------------------------- 日志
_LOG_SINK = None


def set_log_sink(fn) -> None:
    """把日志额外转发一份给调用方（GUI 面板用；命令行保持 ``None``）.

    GUI 里没有 stdout 可看，只能靠这个把每一行塞进界面日志框。回调在锁外调用，
    避免界面卡顿把主循环的日志锁一起拖住。
    """
    global _LOG_SINK
    _LOG_SINK = fn


def log(msg: str, level: str = "info") -> None:
    line = f"{datetime.now():%H:%M:%S} [{_phase['name']}/{level}] {msg}"
    with _lock:
        print(line, flush=True)
        try:
            with LOGFILE.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass
    sink = _LOG_SINK
    if sink is not None:
        try:
            sink(line, level)
        except Exception:  # noqa: BLE001
            pass


def set_phase(name: str) -> None:
    _phase["name"] = name


# --------------------------------------------------------------------------- 心跳/停止
def heartbeat(store: LoopStore, lock: OwnerLock, owner: str, hotkey_down) -> None:
    """独立线程：刷心跳 + 检测 F12/急停标记.

    心跳必须与主线程解耦：主线程正在点界面（几十秒不返回）时，看护进程不能
    因此把我们还活着的进程杀掉。

    ``hotkey_down`` 由主线程预热后传进来：**不能在本线程里首次 import**
    （2026-11-22 实测，线程内 import automation 与主线程 import cv2 并发，
    会撞 numpy 的 "partially initialized module" 循环导入）。
    """
    while not _stop.is_set():
        try:
            store.beat(_phase["name"])
            lock.beat(owner)
        except Exception:  # noqa: BLE001
            pass
        try:
            if FLAG_PATH.exists():
                log("检测到急停标记，请求停止", "warn")
                _stop.set()
                break
            if hotkey_down is not None and hotkey_down("F12"):
                log("检测到 F12，请求停止", "warn")
                _stop.set()
                break
        except Exception:  # noqa: BLE001
            pass
        _stop.wait(10.0)


# --------------------------------------------------------------------------- 会话
class Ctx:
    """会话/流对象延迟创建：--once --rehearse 也要读界面，但绝不提交."""

    def __init__(self, cfg: dict, *, rehearse: bool) -> None:
        self.cfg = cfg
        self.rehearse = rehearse
        self.session = None
        self.flows = None
        self.store = LoopStore()
        self.commits = CommitLog(self.store.root)
        self._win_cache: dict[str, tuple[float, dict]] = {}

    def ensure_flows(self):
        if self.flows is not None:
            return self.flows
        from dfauto.flows import GameFlows
        from dfauto.session import GameSession
        # 演练也要真导航真点击（否则读不到目标页面）；只是所有"提交点"都被
        # 传了 rehearse=True，走到核对通过就停手，不点上架/不开工。
        live = config_mod.live_enabled(self.cfg)
        self.session = GameSession(self.cfg, dry_run=not live, log_cb=log)
        if not self.session.ensure_window():
            raise RuntimeError("GameSession 无法就绪（游戏窗口/分辨率）")
        self.flows = GameFlows(self.session)
        return self.flows

    def window_fn(self, name: str, hours: float) -> dict:
        """窗口查询加 30 分钟缓存：每轮都查行情太慢，且当天窗口不会变."""
        now = time.time()
        hit = self._win_cache.get(name)
        if hit and now - hit[0] < 1800:
            return hit[1]
        try:
            from dfauto.windows import daily_craft_window
            w = daily_craft_window(name, hours)
        except Exception as exc:  # noqa: BLE001
            w = {"available": False, "note": f"{type(exc).__name__}: {exc}"}
        self._win_cache[name] = (now, w)
        return w


# --------------------------------------------------------------------------- 让位
def game_in_foreground() -> bool:
    """游戏是否在前台。查不到一律当"在前台"（不因为探测失败就停手）."""
    try:
        from dfauto import winio
        w = winio.find_game_window()
        return bool(w and w.is_foreground())
    except Exception:  # noqa: BLE001
        return True


# 一批制造最长工时 + 领取余量（小时）。收工前不足这个时间就别再开工：
# 9 小时内赶不完，开了也领不到，白占材料白花钱。
CRAFT_LEAD_HOURS = 8.5


def resolve_deadline(until: str | None, minutes: float, *,
                     now: float | None = None) -> float:
    """把「跑到某个钟点」换算成绝对时间戳；都不给返回 ``inf``（跑到 F12）.

    ``until`` 形如 ``"12:00"``：今天还没到这个点就是今天，已经过了就是明天。
    与 ``minutes`` 同时给出时取**更早**的那个，避免配错跑过头。
    """
    base = time.time() if now is None else float(now)
    limit = float("inf")
    if minutes and minutes > 0:
        limit = base + float(minutes) * 60.0
    if until is not None:
        hour_text, sep, minute_text = str(until).strip().partition(":")
        if not sep or not hour_text or not minute_text:
            raise ValueError(f"--until 需要 HH:MM 格式，收到 {until!r}")
        try:
            hour, minute = int(hour_text), int(minute_text)
        except ValueError as exc:
            raise ValueError(f"--until 需要 HH:MM 格式，收到 {until!r}") from exc
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError(f"--until 时间越界，收到 {until!r}")
        target = datetime.fromtimestamp(base).replace(
            hour=hour, minute=minute, second=0, microsecond=0)
        if target.timestamp() <= base:
            target = target + timedelta(days=1)
        limit = min(limit, target.timestamp())
    return limit


def craft_cutoff_for(deadline: float, *, lead_hours: float = CRAFT_LEAD_HOURS) -> float | None:
    """开工截止 = 收工时刻 - 一批最长工时 - 领取余量；无截止时返回 ``None``."""
    if deadline == float("inf"):
        return None
    return deadline - lead_hours * 3600.0


def sleep_until(deadline: float, ctx: Ctx, *, yield_enabled: bool,
                away_limit: float = 15.0, watch_fp: bool = True) -> bool:
    """睡到 ``deadline``，期间响应停止；游戏不在前台超过 15 秒就暂停.

    返回 ``True`` 表示"发生过让位"，调用方应重新对账（你可能在游戏里改了什么）。

    ``watch_fp``：长睡（例如 8 小时制造周期）期间每 60 秒看一眼清单指纹。
    你在客户端改了售卖清单/目标，不必等到完工才被读到——立刻醒来重排。
    """
    yielded = False
    away = 0.0
    fp = LP.plan_fingerprint() if watch_fp else ""
    next_fp_check = time.time() + 60.0
    while time.time() < deadline and not _stop.is_set():
        step = min(2.0, max(0.2, deadline - time.time()))
        _stop.wait(step)
        if watch_fp and time.time() >= next_fp_check:
            next_fp_check = time.time() + 60.0
            cur = LP.plan_fingerprint()
            if cur != fp:
                log("检测到自定义清单/目标已改动，提前结束睡眠重新排程", "warn")
                return yielded
        if not yield_enabled:
            continue
        if game_in_foreground():
            away = 0.0
            continue
        away += step
        if away < away_limit:
            continue
        # 进入让位：只睡，不点、不截图
        yielded = True
        set_phase("yield")
        log(f"游戏不在前台 {away:.0f}s，暂停点击（心跳继续）；等你回来", "warn")
        back = 0.0
        while not _stop.is_set():
            _stop.wait(10.0)
            if game_in_foreground():
                back += 10.0
                if back >= 20.0:
                    break
            else:
                back = 0.0
        if _stop.is_set():
            break
        log("游戏回到前台，恢复运行（先重新对账）", "ok")
        away = 0.0
    return yielded


# --------------------------------------------------------------------------- 对账
def _exchange_material_reader(flows) -> dict:
    """全量对账用的材料读数（兑换处）。返回 reconcile 的 kwargs，读不到就留空.

    2026-11-28 用户口径：兑换料（咖啡/弯刀/处理器/凝胶）不在任何配方面板里，
    账本永远是 0 → 每轮都按"缺 1 个"重复买。全量对账时顺手把兑换详情的
    ``持有/需要`` 读回来，账本才能纠成真值，买入清单也就跟着准了。

    只在 ``level="full"`` 时挂上：这一步要进部门、点卡片、逐图标读名字，
    每轮都做太贵（约 1~2 分钟）；读不到就返回空，reconcile 视为"没读到"，
    不写账本、不误判差异。
    """
    try:
        from .custom_layer import exchange_table
        names = sorted({str(m.get("name") or "")
                        for spec in (exchange_table() or {}).values()
                        for m in (spec.get("materials") or []) if m.get("name")})
    except Exception as exc:  # noqa: BLE001
        log(f"兑换料清单读取失败：{type(exc).__name__}: {exc}", "warn")
        return {}
    if not names:
        return {}
    return {"material_reader": lambda _names=None: flows.read_exchange_holdings(),
            "material_names": names}


def do_reconcile(ctx: Ctx, *, level: str, do_claim: bool) -> RC.ReconcileResult:
    set_phase("reconcile")
    flows = ctx.ensure_flows()
    extra: dict = _exchange_material_reader(flows) if level == "full" else {}
    res = RC.reconcile(flows, ctx.store, level=level, do_claim=do_claim,
                       log=lambda m, lvl="info": log(m, lvl), **extra)
    applied = RC.apply_result(ctx.store, res)
    if any(applied.values()):
        log(f"账本已按现实纠偏：{applied}", "ok")
    log(f"对账完成：{res.summary()}", "ok" if res.verdict in ("ok", "minor") else "warn")
    for n in res.notes:
        log(f"对账备注：{n}", "warn")
    if level == "full":
        meta = LP.MetaStore(ctx.store.root).load()
        meta.last_full_reconcile = time.time()
        LP.MetaStore(ctx.store.root).save(meta)
    return res


# --------------------------------------------------------------------------- 执行
def _mark(store: LoopStore, items: list[dict], state: str) -> None:
    if not items:
        return
    sched = store.load_schedule()
    for it in items:
        sched.mark(str(it.get("id")), state)
    store.save_schedule(sched)


def _postpone(store: LoopStore, items: list[dict], at: float, note: str = "") -> None:
    """把到期条目改回 pending 并挪到 ``at``（不在卖窗时用，**不算失败**）.

    不能标 failed：这不是"上架失败"，只是"还没到时间"。标失败会立刻吃掉
    退避次数，等真到窗口时反而被 pause 挡在外面。
    """
    if not items:
        return
    sched = store.load_schedule()
    for it in items:
        rec = next((x for x in sched.items if x.get("id") == it.get("id")), None)
        if rec is None:
            continue
        rec["at"] = float(at)
        rec["state"] = "pending"
        if note:
            rec["note"] = note
    store.save_schedule(sched)


# ---------------------------------------------------------------- 每轮小结
# 用户口径 2026-12-04 18:20：「对于不可识别应该是总结在简短报告中呈现给客户，
# 比如"xx步骤未识别成功"」。程序的价值是拿碎片时间自动变现，人只需要知道
# **成了什么、哪里没看清**，不需要读滚动的技术日志。
_ROUND: dict[str, list[str]] = {"done": [], "skipped": [], "unknown": []}


def _round_reset() -> None:
    for k in _ROUND:
        _ROUND[k].clear()


def _round_add(kind: str, text: str) -> None:
    """记一条本轮结果。kind: done / skipped / unknown."""
    if not text:
        return
    bucket = _ROUND.setdefault(kind, [])
    if text not in bucket:
        bucket.append(text)


def _round_report(ctx: Ctx, cycle: int = 0) -> None:
    """打一段人话小结，并 append 到 data/report/rounds.jsonl（只存摘要）."""
    done, skipped, unknown = _ROUND["done"], _ROUND["skipped"], _ROUND["unknown"]
    if not (done or skipped or unknown):
        return
    balance = None
    try:
        balance = ctx.store.load_ledger().balance
    except Exception:  # noqa: BLE001
        pass

    log("本轮小结：", "ok")
    if done:
        log("  完成 " + str(len(done)) + " 项：" + "、".join(done), "ok")
    if skipped:
        log("  跳过 " + str(len(skipped)) + " 项：" + "、".join(skipped), "warn")
    if unknown:
        log("  未确认 " + str(len(unknown)) + " 项：" + "、".join(unknown)
            + "（到期自动以界面为准，不用处理）", "warn")
    if balance:
        log(f"  余额 {balance:,}", "info")

    try:
        import json as _json
        rep = ROOT / "data" / "report"
        rep.mkdir(parents=True, exist_ok=True)
        rec = {"ts": time.time(), "time": time.strftime("%m-%d %H:%M"),
               "cycle": cycle, "done": done, "skipped": skipped,
               "unknown": unknown, "balance": balance}
        with (rep / "rounds.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(_json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception as exc:  # noqa: BLE001
        log(f"写本轮小结失败（不影响运行）：{exc!r}", "warn")


def _sell_key(ctx: Ctx, name: str, qty: int, day: str) -> str:
    """上架提交的幂等键：带「这一批产物」的序号，避免昨天卖掉今天卖不出去.

    同 ``_craft_key`` 的道理：``done`` 是永久拦截。账本里该产物的开工记录数
    只有在真的开工后才 +1，所以新一批成品入库后键会变，不会继承旧批次的 done。
    """
    gen = 0
    try:
        ledger = ctx.store.load_ledger()
        gen = sum(1 for c in ledger.crafts
                  if str(c.get("output") or "").strip() == name.strip())
    except Exception as exc:  # noqa: BLE001
        log(f"取上架批次序号失败（{name}）：{exc!r}", "warn")
    return CommitLog.key_of("sell", name=name, qty=qty, day=day, gen=gen)


def _record_listing(ctx: Ctx, flows, name: str) -> None:
    """上架成功后把「这条挂单」写进账本（2026-11-29 补）.

    为什么必须有：``loop_plan`` 排售卖时靠 ``ledger.open_listings()`` 判「已在挂单，
    跳过排程」，而全代码里 ``listing_added`` 从来没有调用点 —— 于是每次成功上架后，
    下一轮排程又把同一件货排一遍，撞上提交账本里同一天、同一 gen 的 ``done`` 记录，
    被判 ``duplicate`` 标成 failed，从此每 10 分钟"连败"一次（01:20/01:31/01:41）。
    写进来之后：挂单期间不再重排；对账发现卡片消失（成交/到期）再关闭记录，重新可卖。
    """
    try:
        info = dict(getattr(flows, "_last_sell", {}) or {})
        if info.get("sold_in_records"):
            return                     # 秒成交：没有挂单可记，货已出手
        ledger = ctx.store.load_ledger()
        if not hasattr(ledger, "listing_added"):
            return
        if any(str(x.get("name") or "") == name for x in ledger.open_listings()):
            return                     # 同一件货已有挂单记录，不重复写
        ledger.listing_added(name=name, qty=int(info.get("qty") or 0),
                             price=int(info.get("price") or 0))
        ctx.store.save_ledger(ledger)
        log(f"挂单已记账：{name}×{int(info.get('qty') or 0)} "
            f"@{int(info.get('price') or 0)}（挂单期间不再重排）", "info")
    except Exception as exc:  # noqa: BLE001 - 记账失败不能影响"已经挂上去了"这个事实
        log(f"挂单记账失败（不影响上架结果）：{exc!r}", "warn")


def _sell_one(ctx: Ctx, params: dict) -> tuple[bool, str]:
    from dfauto import custom_sell as CS
    flows = ctx.ensure_flows()
    e = CS.SellEntry(
        name=str(params.get("name") or ""),
        category=str(params.get("category") or ""),
        container=str(params.get("container") or "主仓库"),
        node=int(params.get("node") or 0), row=int(params.get("row") or 0),
        col=int(params.get("col") or 0), qty=int(params.get("qty") or 0),
        unit_price=int(params.get("unit_price") or 0),
        note=str(params.get("note") or ""),
    )
    # 上架前先回仓库页触发游戏自带的「进入仓库自动整理」（2026-11-24 用户指定）。
    # 物品位置稳定，后面"按位置核对 + 按名字找"才靠得住；进不去也不致命，
    # 继续走按名字逐格核对（旧链路 `automation.warehouse_sort_before_sell` 同口径）。
    if bool((ctx.cfg.get("custom_sell") or {}).get("warehouse_sort", True)):
        try:
            if flows.visit_warehouse_sort():
                log("上架前已进仓库，触发自动整理", "info")
            else:
                log("上架前没能进仓库整理（继续按名字核对）", "warn")
        except Exception as exc:  # noqa: BLE001
            log(f"上架前仓库整理异常（继续）：{exc!r}", "warn")
    if ctx.rehearse:
        recs = CS.execute_list(flows, [e], allow=True, rehearse=True,
                               cfg=ctx.cfg, emit=lambda m, l: log(m, l))
        r = (recs or [{}])[0]
        return False, f"演练：{r.get('result')} {r.get('reason', '')}".strip()

    day = datetime.now().strftime("%Y%m%d")
    key = _sell_key(ctx, e.name, e.qty, day)
    op, why = ctx.commits.begin("sell", key, {"name": e.name, "qty": e.qty})
    if op is None:
        if why == "duplicate":
            # 同 key 已 done = 这件货今天已经上架成功过，**不是失败**。
            # 记 failed 会把失败计数顶上去、每 10 分钟重试一遍（2026-11-29
            # 01:20-01:41 实测：一次成功后连排三次"连败"）。
            return True, "已挂单（同 key 幂等拦截，本次不重复提交）"
        return False, f"提交被拦（{why}）"
    try:
        recs = CS.execute_list(flows, [e], allow=True, rehearse=False,
                               cfg=ctx.cfg, emit=lambda m, l: log(m, l))
        r = (recs or [{}])[0]
        ok = str(r.get("result")) == "listed"
        ctx.commits.finish(op.op_id, "done" if ok else "failed",
                           f"{r.get('result')}:{r.get('reason', '')}"[:200])
        if ok:
            _record_listing(ctx, flows, e.name)
        return ok, f"{r.get('result')} {r.get('reason', '')}".strip()
    except Exception as exc:  # noqa: BLE001
        ctx.commits.finish(op.op_id, "unknown", f"{type(exc).__name__}: {exc}"[:200])
        raise


def _recipe_of(fac_cn: str, output: str):
    """从配方表取候选（材料表 + 耗时），找不到返回 None."""
    try:
        from dfauto.custom_layer import load_candidates, _norm
        for c in (load_candidates().get(fac_cn) or []):
            if _norm(c.output) == _norm(output):
                return c
    except Exception as exc:  # noqa: BLE001
        log(f"查配方表异常：{exc!r}", "warn")
    return None


def _reserve_mult(cfg: dict | None = None) -> int:
    """备料倍数（config.loop.reserve_mult，默认 3）.

    2026-11-25 用户口径：这批需要 n → 目标库存 3n，已有 m → 买 3n−m。
    实读持有量这一步也必须用同一个倍数，否则排程算 3n、开工时又被削回 1n。
    """
    try:
        if cfg is None:
            from dfauto import config as _cfg
            cfg = _cfg.load()
        return max(1, int((cfg.get("loop") or {}).get("reserve_mult", 3) or 3))
    except Exception:  # noqa: BLE001
        return 3


def _gap_with_holdings(output: str, qty: int, have: dict[str, int],
                       *, reserve_mult: int | None = None) -> list[dict]:
    """用**实读到的**持有量算缺口（纯函数，便于测试）.

    和 ``loop_plan._material_gap`` 的区别：那个按账本推演（会漂），这个按界面
    上真实显示的数字。实读失败时不要调用本函数，退回推演值。

    2026-11-25：改成 3 倍备料（3n − m），并且**兑换品不进买入清单**——
    钛合金 / 高级燃料只能以物换物，买不到；它们由同一批的 exchange 步骤拿。
    """
    fac_cn = ""
    cand = None
    try:
        from dfauto.custom_layer import load_candidates, _norm
        for fac, rows in load_candidates().items():
            for c in rows:
                if _norm(c.output) == _norm(output):
                    fac_cn, cand = fac, c
                    break
            if cand is not None:
                break
    except Exception:  # noqa: BLE001
        return []
    if cand is None:
        return []
    _ = fac_cn
    try:
        from dfauto.custom_layer import EXCHANGE_ITEMS
    except Exception:  # noqa: BLE001
        EXCHANGE_ITEMS = ("钛合金", "高级燃料")
    mult = max(1, int(reserve_mult or _reserve_mult()))
    gaps: list[dict] = []
    for m in (getattr(cand, "materials", None) or []):
        name = str(m.get("name") or "")
        if not name or name in EXCHANGE_ITEMS:
            continue
        need = int(m.get("qty") or 0) * max(1, int(qty))
        got = int(have.get(name, 0) or 0)
        gap = need * mult - got
        if gap > 0:
            gaps.append({"name": name, "qty": int(gap),
                         "reason": f"备料 {need * mult}（{mult}×{need}）− 有 {got}"})
    return gaps


def _exchange_buy(ex: list[dict], ctx: Any = None) -> list[dict]:
    """本批兑换要用的**兑换料**（可编程处理器 / 盒装挂耳咖啡 …）还缺多少.

    兑换料不在配方面板里，实读持有量永远读不到它们；所以开工前那次"实读覆盖
    买入清单"必须把它们单独补回来，否则兑换那一步必然报「一键补齐」。
    数量 = 每组用量 × 组数 − 账本里的量；账本读不到就按 0 算（宁可多买一个）。
    """
    out: list[dict] = []
    if not ex:
        return out
    try:
        from dfauto.custom_layer import exchange_table
        tab = exchange_table()
    except Exception:  # noqa: BLE001
        return out
    ledger = None
    try:
        if ctx is not None:
            ledger = ctx.store.load_ledger()
    except Exception:  # noqa: BLE001
        ledger = None
    for b in ex:
        item = str((b or {}).get("item") or "")
        spec = tab.get(item) or {}
        groups = max(1, int((b or {}).get("groups") or 1))
        for m in spec.get("materials") or []:
            name = str((m or {}).get("name") or "")
            if not name:
                continue
            # 不可交易的兑换料（海盗金币 / 高级咖啡豆）不进买入清单：
            # 交易行搜不到，硬买只会得到 not_found（2026-12-02 用户口径：
            # 机械工蜂模型相关材料「不执行购买，只负责兑换」）。
            if not (m or {}).get("buyable", True):
                continue
            # 2026-12-04：再加一遍代码级黑名单（数据层被改回也拦得住）。
            if name in set(LP.NEVER_BUY):
                continue
            need = int(m.get("qty") or 0) * groups
            have = 0
            if ledger is not None:
                try:
                    have = int(ledger.material(name) or 0)
                except Exception:  # noqa: BLE001
                    have = 0
            if need - have > 0:
                out.append({"name": name, "qty": int(need - have),
                            "reason": f"兑换 {item} {groups} 组要 {need} − 有 {have}"})
    return out


def _read_holdings(ctx: Ctx, fac_cn: str, output: str) -> dict[str, int]:
    """读制造页配方详情里的「持有 N」。

    这是本程序唯一"真的看到了你有多少料"的来源：
    账本是推演值（会漂）、``custom_layer_input.json`` 里的 holdings 是你手填的
    （会过期），只有界面上的数字是当下真实。**读不到就返回空**，绝不猜、绝不
    覆盖账本——宁可多买一点，也不假装知道。

    ``fac_cn`` 允许传英文键（workbench），内部统一转中文（配方表用中文键）。
    """
    try:
        from dfauto.anchors import FACILITY_NAMES
        fac_cn = FACILITY_NAMES.get(fac_cn, fac_cn)
    except Exception:  # noqa: BLE001
        pass
    cand = _recipe_of(fac_cn, output)
    if cand is None:
        return {}
    mats = [m for m in (getattr(cand, "materials", None) or [])
            if str(m.get("name") or "")]
    names = [str(m.get("name")) for m in mats]
    counts = [int(m.get("qty") or 1) for m in mats]
    if not names:
        return {}
    fac_en = ""
    try:
        from dfauto.anchors import FACILITY_NAMES
        fac_en = next((en for en, cn in FACILITY_NAMES.items() if cn == fac_cn), "")
    except Exception:  # noqa: BLE001
        fac_en = ""
    try:
        flows = ctx.ensure_flows()
        # 默认「点开图标读品名」把位置和材料名钉死（2026-11-24 用户口径：默认全自动）；
        # 布局变了可临时关掉，退回按图标顺序配数字的旧行为。
        by_detail = bool(((getattr(ctx, "cfg", None) or {}).get("custom_craft") or {}
                          ).get("holdings_bind_by_click", True))
        got = flows.read_recipe_materials(output, facility=fac_en or None,
                                          names=names, expect_counts=counts,
                                          by_detail=by_detail) or {}
    except Exception as exc:  # noqa: BLE001
        log(f"实读持有量失败（{output}）：{type(exc).__name__}: {exc}", "warn")
        return {}
    return {str(k): int(v) for k, v in got.items()}


def _remember_holdings(ctx: Ctx, hold: dict[str, int]) -> None:
    """把实读值写进账本（对账也是这么做的：以实测为准）."""
    try:
        ledger = ctx.store.load_ledger()
        for name, n in hold.items():
            ledger.materials[str(name)] = max(0, int(n))
        ctx.store.save_ledger(ledger)
    except Exception as exc:  # noqa: BLE001
        log(f"实读值写账本失败：{exc!r}", "warn")


def _craft_key(ctx: Ctx, fac: str, out: str, qty: int, day: str) -> str:
    """开工提交的幂等键：必须包含「第几批」，不能只用设施+产物.

    2026-11-23 13:48 实跑踩到：键原本是 ``facility+output+day+n``，
    而 ``CommitLog`` 对 ``done`` 是**永久**拦截（幂等设计）。于是同一设施同一
    产物只要成功过一次，当天再开第二批就会返回 ``duplicate``（制药台战地医疗箱
    就是这么被拦下的，TTV/背心只是运气好——它们上一次的状态是 failed）。

    批次序号取「账本里该设施已有的 craft 记录数」：
    * 提交成功后账本才新增记录 → 序号才前进，所以崩溃重试仍是同一批（幂等仍在）；
    * 成功落账后序号 +1 → 下一批是新键，不会被历史 done 拦死。
    """
    seq = 0
    try:
        ledger = ctx.store.load_ledger()
        seq = sum(1 for c in ledger.crafts if str(c.get("facility") or "") == fac)
    except Exception as exc:  # noqa: BLE001
        log(f"取批次序号失败（{fac}）：{exc!r}", "warn")
    return CommitLog.key_of("craft", facility=fac, output=out, day=day, n=qty, seq=seq)


def _craft_batch(ctx: Ctx, params: dict) -> tuple[bool, str]:
    """开工（含材料买入）。复用 build_gui_supervisor 的完整链路."""
    from dfauto import custom_exec as CE
    from dfauto.gui_supervisor import build_gui_supervisor

    out = str(params.get("output") or "")
    fac = str(params.get("facility") or "")
    qty = max(1, int(params.get("qty") or 1))
    buy = list(params.get("buy") or [])
    # 兑换是「买」后面的固定一步（2026-11-25 用户口径修正）：
    # 买 0 个也照样执行兑换——流程是「买料 → 兑换 → 开工」，不能因为
    # 本批不需要买料就把兑换整段跳掉。剩余组数已由排程侧（累计账）控好，
    # 这里不再二次拦截。下面按实读持有量把 buy 削成空，也不会连带取消兑换。
    ex = list(params.get("exchange") or [])

    if ctx.rehearse:
        log(f"演练：将开工 {out}（{fac}）×{qty}，先买 {[b.get('name') for b in buy]}", "warn")
        return False, "演练未提交"

    day = datetime.now().strftime("%Y%m%d")
    key = _craft_key(ctx, fac, out, qty, day)
    # 2026-12-04 18:20：账本只做几秒级的防抖。这里只在**窗口内**跳过（省掉一次
    # 约 3 分钟的导航+读料+算价）；窗口一过就以界面为准，照常开工。
    # 旧实现（不限期的 unknown_blocked）会让这一项永远不动，只能人工清账。
    cl = CommitLog(ctx.store.root)
    try:
        prev = cl.get(key)
    except Exception as exc:  # noqa: BLE001
        prev = None
        log(f"查提交账本失败（不影响本批）：{exc!r}", "warn")
    if prev is not None and prev.state == "unknown" and not cl.expired(prev):
        left = max(1, int(float(prev.expires_at or 0) - time.time()) or int(cl.ttl))
        log(f"开工 {out}：上一笔还在确认中（{left}s 后自动以界面为准），本轮先跳过")
        return False, "checking_in_flight"
    fsm = BF.cfg_of(getattr(ctx, "cfg", None))
    plan_relax = 0

    # 开工前读一次配方面板里的「持有 N」，只买真正缺的。
    # 放在提交登记之前：读界面失败不该产生一条"结果不明"的提交。
    hold = _read_holdings(ctx, fac, out)
    rec = None
    if fsm["enabled"]:
        # 批次卷宗：每**成功读到一次持有量**就记一次对账（跨轮累计）。
        # 第 max_audits 次之后不再买，转 onhold —— 这样即便某轮识别错，
        # 也不会每 10 分钟重买一轮（弯刀连买 3 次就是这么来的）。
        rec = BF.begin_round(key, hold, max_audits=fsm["max_audits"])
        log(f"{out} 批次对账：{BF.describe(rec)}")
        if not hold:
            # 用户口径（2026-11-28）：读不到就不买。旧行为是"按账本推演缺口买
            # （可能多买，不会少买）"——账本会漂，那正是重复买料的放大器。
            # 代价：读数一直失败这一批就开不了工，所以连续多次读不到要升级成
            # error 让人看见（否则只是安静地什么都不做）。
            n = int(rec.get("no_hold") or 0)
            log(f"{out} 对账没读到持有量（连续第 {n} 次）：本轮不买、不动钱，"
                f"等下一轮重读；若长时间如此需检查配方页/锚点",
                "error" if n >= 6 else "warn")
            # 读不到就没买，同样不该消耗对账预算（否则连读失败几次就把配额烧光）
            BF.undo_audit(key)
            return False, "对账未读到持有量，本轮不买"
    if hold:
        verified = _gap_with_holdings(out, qty, hold,
                                      reserve_mult=_reserve_mult(getattr(ctx, "cfg", None)))
        gap_txt = "、".join(f"{g['name']}×{g['qty']}" for g in verified) or "无"
        _remember_holdings(ctx, hold)
        if rec is not None:
            # 只买差额；价格拦截项自动剔除，且不计对账次数
            dec = BF.decide(verified, rec, max_audits=fsm["max_audits"],
                            price_cap_no_retry=fsm["price_cap_no_retry"],
                            relax_pct=fsm.get("relax_pct", 0),
                            relax_onhold_minutes=fsm.get("relax_onhold_minutes", 60),
                            park_ttl_minutes=fsm.get("park_ttl_minutes", 0))
            log(f"{out} 实读持有量 {hold} → 差额 {gap_txt}")
            log(f"{out} 对账判定 {dec['action']}：{dec['reason']}",
                "warn" if dec["action"] in ("onhold", "parked") else "info")
            buy = list(dec["buy"])
            relax_pct = int(dec.get("relax_pct") or 0)
            if relax_pct:
                # 整批全被价格拦 → 放宽一次（只放大本次上限，不写回 config）。
                # 这一轮要是又被拦，下面 park 时会记 relax_failed，下轮转人工。
                BF.mark_relax(key, relax_pct)
                log(f"{out} 价格拦截项放宽 {relax_pct}% 试买一次："
                    + "、".join(f"{b['name']}×{b['qty']}" for b in buy), "warn")
            if dec["action"] in ("onhold", "parked"):
                if dec["action"] == "onhold":
                    BF.mark_onhold(key, dec["reason"])
                else:
                    # 整批都是价格拦截：这一轮没花钱，不占对账预算，
                    # 否则等回落的几轮会把次数用光，真跌下来时反而不能买。
                    BF.undo_audit(key)
                # 已知差额不足且不许再买 → 不去撞那次注定失败的开工，
                # 省一轮导航和截图。下一轮重新对账。
                return False, dec["reason"]
            plan_relax = relax_pct
        else:
            buy = verified
            plan_relax = 0
            log(f"{out} 实读持有量 {hold} → 需买入 {gap_txt}")
        # 2026-11-25 19:11 实跑踩到：实读只覆盖配方材料，把排程算好的**兑换料**
        # （可编程处理器/盒装挂耳咖啡…）整段覆盖掉了 → 兑换那步必然「一键补齐」。
        # 兑换料不在配方面板里，读不到就按这一组的需求全额买（价格准则照旧）。
        # 用户口径（2026-11-28）：兑换照常执行，所以即使本批不用买料也照补。
        ex_buy = _exchange_buy(ex, ctx)
        if ex_buy:
            names = {b.get("name") for b in buy}
            buy = list(buy) + [b for b in ex_buy if b.get("name") not in names]
            log(f"{out} 兑换料补齐："
                + "、".join(f"{b['name']}×{b['qty']}" for b in ex_buy))
    else:
        plan_relax = 0
        gap_txt = "、".join(f"{b.get('name')}×{b.get('qty')}" for b in buy) or "无"
        log(f"{out} 持有量没读到，按账本推演缺口买（可能多买，不会少买）：{gap_txt}",
            "warn")

    op, why = ctx.commits.begin("craft", key, {"facility": fac, "output": out})
    if op is None:
        # 2026-12-04 18:45：**没买成就不该消耗对账次数**。
        # 实跑踩到：战地医疗箱 3 次对账里，14:39 提交后进程被杀、15:29 提交被拦，
        # 两次都没真正下单，却各占了一次配额，于是第 3 次直接 onhold 不再买，
        # 任务被"配额"堵死。对账次数只该统计"真的发起了购买"的轮次。
        if rec is not None:
            BF.undo_audit(key)
            log(f"{out} 未发起购买（{why}），本次不计入对账次数", "warn")
        return False, f"提交被拦（{why}）"

    plan = {"buy": buy, "craft": [{
        "facility_cn": fac, "facility": fac, "output": out,
        "qty": qty,
    }], "exchange": ex}
    if plan_relax:
        plan["relax_pct"] = int(plan_relax)
    # 从配方表补齐 output_qty / craft_seconds（缺了 converter 会按 1 个/0 秒算错，
    # 0 秒会直接算出"立刻完工"，把排程带偏——所以找不到配方就不开工）
    found = False
    try:
        from dfauto.custom_layer import load_candidates, _norm
        for _fac_cn, rows in load_candidates().items():
            for c in rows:
                if _norm(c.output) == _norm(out):
                    plan["craft"][0].update({
                        "output_qty": c.output_qty * qty,
                        "craft_seconds": c.craft_seconds * qty,
                    })
                    found = True
                    break
            if found:
                break
    except Exception as exc:  # noqa: BLE001
        log(f"查配方表异常：{exc!r}", "warn")
    if not found:
        ctx.commits.finish(op.op_id, "failed", "配方表缺耗时/产出")
        return False, f"配方表里找不到 {out} 的耗时/产出，不开工（避免按 0 秒排程）"

    runtime = None
    try:
        sp = CE.build_supervisor_plan(plan, ctx.cfg, log=lambda m: log(m))
        runtime, meta = build_gui_supervisor(
            ctx.cfg, sp, log_cb=lambda m, lvl="info": log(m, lvl),
            operator="custom_loop", assist=False)
        count = runtime.start()
        log(f"开工任务入队 {count} 个，开始执行…")
        result = runtime.drain(stop_on_unknown=False)
        rdict = result.to_dict()
        records = rdict.get("records") or []
        summary = {k: v for k, v in rdict.items() if k != "records"}
        log(f"开工执行完成：{json.dumps(summary, ensure_ascii=False)}", "ok")
        # 兑换累计账（2026-11-25）。**只看兑换任务自己的结果**：
        # 成功 → 本次计划剩余组数 -1；blocked/failed → 记进 blocked 只留原因，
        # 下一轮仍会再试（用户口径「照旧执行，直到采购自然达成」）。
        # 与防具台开没开工、识别成没成功完全解耦——所以"开造了识别成失败"不会污染计数。
        _record_exchanges(records, ctx)
        # 价格拦截入卷宗（2026-11-28）：block_code 是服务层给的**机器码**，
        # 不靠 reason 文案匹配。记进 parked 之后，本批后续轮次不再买这一项，
        # 也不占对账次数 —— 这就是"价格拦截不会反复买入死循环"的实现位置。
        if rec is not None:
            parked_now = []
            parked_why: dict[str, str] = {}
            for r in records:
                if str(r.get("block_code") or "") != "price_cap":
                    continue
                nm = str(r.get("subject") or "").strip()
                if not nm:
                    continue
                BF.park(key, nm, "price_cap")
                parked_now.append(nm)
                # 2026-12-02：把服务层那句「单价 13025 超过上限 12789」也带进日志。
                # 原来只打一个物品名，事后问「为什么不买」得翻三层代码才看得出是闸口。
                why = str(r.get("reason") or "").strip()
                if why:
                    parked_why[nm] = why
            if parked_now:
                detail = "、".join(
                    f"{n}（{parked_why[n]}）" if n in parked_why else n
                    for n in parked_now)
                log(f"{out} 价格拦截（本批不再重买，等回落）：" + detail, "warn")
                if plan_relax:
                    # 放宽过还是被拦 → 说明价差大于放宽比例，别再等下一次：
                    # 下一轮 decide 看到 relax.failed 直接 onhold 转人工。
                    BF.mark_relax_failed(key, parked_now)
                    log(f"{out} 放宽 {plan_relax}% 后仍超限（{'、'.join(parked_now)}）"
                        f"→ 本批停运转人工，不再重复对账", "error")
        done = [r for r in records if r.get("task_state") == "done"]
        unknown = [r for r in records if r.get("task_state") == "unknown_hold"]
        # 2026-11-25 修 P1：整批成功 ≠ 开工成功。
        # 11-25 11:31 背心那批：原木木板买入 done、craft 被 blocked（缺钛合金），
        # 旧逻辑「只要有任意一条 done 就算成功」→ 账本挂 8 小时在制、
        # 排程排出 19:33 领取，而防具台 11:26 起就空着，白等 1 小时 23 分。
        # 现在只认 kind=="craft" 那条：它 done 才算开工成功。
        craft_recs = [r for r in records if str(r.get("kind") or "") == "craft"]
        if craft_recs:
            bad = [r for r in craft_recs if r.get("task_state") != "done"]
            if not bad:
                ctx.commits.finish(op.op_id, "done", f"craft done（同批 {len(done)} 个任务成功）")
                if rec is not None:
                    BF.mark_done(key)     # 卷宗收口：下一批是新键，重新从 0 计
                return True, "craft done"
            why = "；".join(
                f"{r.get('task_state')}：{str(r.get('reason') or '')[:80]}" for r in bad)
            log(f"开工未成功（craft 任务 {why}）；买入等其它步骤成功也不算开工", "warn")
            state = "unknown" if any(r.get("task_state") == "unknown_hold" for r in bad) else "failed"
            ctx.commits.finish(op.op_id, state, f"craft_not_done: {why}"[:400])
            return False, f"开工未成功（{why}）"
        # 兜底：执行记录没有 kind（老版本写的记录 / 其它链路）时按旧口径，但要说清楚
        log("执行记录缺少 kind 字段，退回旧判定（可能有任意一步成功就算开工）", "warn")
        if done:
            ctx.commits.finish(op.op_id, "done", f"done={len(done)}")
            return True, f"done={len(done)}"
        state = "unknown" if unknown else "failed"
        ctx.commits.finish(op.op_id, state,
                           json.dumps(records, ensure_ascii=False)[:400])
        return False, f"{state}（{json.dumps(summary, ensure_ascii=False)}）"
    except Exception as exc:  # noqa: BLE001
        ctx.commits.finish(op.op_id, "unknown", f"{type(exc).__name__}: {exc}"[:200])
        raise
    finally:
        if runtime is not None:
            try:
                runtime.stop(reason="manual", clean=True)
            except Exception:  # noqa: BLE001
                pass
            try:
                runtime.close()
            except Exception:  # noqa: BLE001
                pass


def _apply_exchange_materials(ctx: Ctx, item: str, groups: int = 1) -> None:
    """兑换成功后按兑换表把产物/材料写进账本.

    为什么要写：兑换组数是按 ``ledger.material(item)`` 算的（``_load_exchange_plan``），
    而对账只读**兑换材料**（处理器/凝胶、咖啡/弯刀），从来不读兑换产物本身，
    制造页读数又只在开工前读某个设施时才顺带刷新。结果：01:40 换到 4 个钛合金、
    账本还写着 1 → 02:11 又排一次兑换、再花 38,731 买一块凝胶（2026-11-29 实测）。
    这里换完就把 ``item +output_qty``、兑换材料 ``-qty`` 记上，账本立刻自洽。
    """
    try:
        from .custom_layer import exchange_table
        spec = (exchange_table() or {}).get(item) or {}
        out_qty = int(spec.get("output_qty") or 4) * max(1, groups)
        ledger = ctx.store.load_ledger()
        ledger.adjust_material(item, out_qty)
        used: list[str] = []
        for m in spec.get("materials") or []:
            mn = str(m.get("name") or "")
            if not mn:
                continue
            ledger.adjust_material(mn, -int(m.get("qty") or 1) * max(1, groups))
            used.append(f"{mn}-{int(m.get('qty') or 1) * max(1, groups)}")
        ctx.store.save_ledger(ledger)
        log(f"账本按兑换纠偏：{item} +{out_qty}"
            + (f"（{ '、'.join(used) }）" if used else ""), "info")
    except Exception as exc:  # noqa: BLE001 - 记账失败不影响"兑换已经成功"
        log(f"兑换产物记账失败（不影响本次兑换）：{exc!r}", "warn")


def _record_exchanges(records: list[dict],
                      ctx: Ctx | None = None) -> tuple[list[str], list[str]]:
    """把兑换任务的结果写进计划内累计账（``data/loop/exchange_done.json``）.

    返回 ``(成功名单, 失败名单)`` 只为打日志；判定只看 kind=="exchange" 那条，
    与 craft 是否开工成功无关（防具台会把"开造/失败"读反，不能拿它当计数依据）。
    """
    ex_done: list[str] = []
    ex_bad: list[str] = []
    ex_unknown: list[str] = []
    for r in records:
        if str(r.get("kind") or "") != "exchange":
            continue
        subj = str(r.get("subject") or "").strip()
        if not subj:
            continue
        st_r = str(r.get("task_state") or "")
        if st_r == "done":
            LP.record_exchange(subj, ok=True, groups=1)
            if ctx is not None:
                _apply_exchange_materials(ctx, subj, 1)
            ex_done.append(subj)
        elif st_r == "unknown_hold":
            # 用户口径（2026-11-25 夜）：**不记账**。
            # 兑换这一步只做「识别到按钮是『兑换』就点」，成败判别交给别的闸口
            # （按钮翻成「一键补齐」= 材料不足就 blocked，那才是硬信号）。
            # 不写累计账 → 下一轮仍会尝试，换到材料不够为止，自然收敛。
            ex_unknown.append(subj)
        elif st_r in ("blocked", "failed"):
            why = str(r.get("reason") or st_r)[:80]
            LP.record_exchange(subj, ok=False, reason=why)
            ex_bad.append(f"{subj}（{why}）")
    if ex_done:
        log(f"兑换成功并入账：{'、'.join(ex_done)}（本计划内不再重复换）", "ok")
    if ex_unknown:
        log(f"兑换已点确认但结果不明（不记账，下轮仍会尝试）：{'、'.join(ex_unknown)}"
            f"——只作观察记录，成败判别交给按钮状态/后续开工缺料", "warn")
    if ex_bad:
        log(f"兑换未成功（只记原因，下一轮仍会再试）：{'、'.join(ex_bad)}", "warn")
    return ex_done, ex_bad


def _run_exchanges(ctx: Ctx, items: list[dict]) -> None:
    """计划级兑换：不绑某个批次的开工，先补兑换料再去军需处换.

    2026-11-25 新增。原先兑换只挂在「本轮真的要开工的批次」上，于是出现
    用户看到的洞：钛合金是给背心用的，背心已经在制（本轮没有 craft 条目），
    兑换没人认领就整段消失，累计账里既没 done 也没 blocked。

    它是**买的附属步骤**，不是一个独立任务：排程把它的到点时刻对齐到同一批
    开工/买入，这里走同一个 supervisor 队列，优先级依然是「买入(900000) →
    兑换(899990)」——买完立刻换；买 0 个也照样换（料可能已在仓库）。
    """
    if not items:
        return
    from dfauto import custom_exec as CE
    from dfauto.gui_supervisor import build_gui_supervisor

    ex: list[dict] = []
    buy: list[dict] = []
    for it in items:
        p = it.get("params") or {}
        for x in p.get("exchange") or []:
            ex.append({"item": str(x.get("item") or ""),
                       "groups": int(x.get("groups") or 1)})
        for b in p.get("buy") or []:
            buy.append({"name": str(b.get("name") or ""),
                        "qty": int(b.get("qty") or 1)})
    if not ex:
        _mark(ctx.store, items, "skipped")
        return
    if ctx.rehearse:
        log("演练：将兑换 " + "、".join(
            "{0}×{1}组".format(x["item"], x["groups"]) for x in ex)
            + "，先买 " + str([b["name"] for b in buy]), "warn")
        _mark(ctx.store, items, "skipped")
        return

    # 兑换料兜底：排程已算过缺口，这里按账本再核一次（账本漂了也不至于少买）
    ex_buy = _exchange_buy(ex, ctx)
    if ex_buy:
        names = {b["name"] for b in buy}
        buy = list(buy) + [b for b in ex_buy if b["name"] not in names]
        log("兑换料补齐：" + "、".join(f"{b['name']}×{b['qty']}" for b in ex_buy))

    plan = {"buy": buy, "craft": [], "exchange": ex}
    runtime = None
    try:
        sp = CE.build_supervisor_plan(plan, ctx.cfg, log=lambda m: log(m))
        runtime, _meta = build_gui_supervisor(
            ctx.cfg, sp, log_cb=lambda m, lvl="info": log(m, lvl),
            operator="custom_loop", assist=False)
        count = runtime.start()
        log(f"兑换任务入队 {count} 个（买入 {len(buy)} 项 + 兑换 {len(ex)} 项），开始执行…")
        result = runtime.drain(stop_on_unknown=False)
        rdict = result.to_dict()
        records = rdict.get("records") or []
        summary = {k: v for k, v in rdict.items() if k != "records"}
        log(f"兑换执行完成：{json.dumps(summary, ensure_ascii=False)}", "ok")
        ex_done, ex_bad = _record_exchanges(records, ctx)
        # 兑换料没买到时说清楚：用户看到的「兑换成功」有时是靠仓库里原有的料，
        # 不点明会误以为买入也成了（2026-11-25 22:15 实跑就是这种）。
        buy_bad = [r for r in records
                   if str(r.get("kind") or "") == "buy"
                   and str(r.get("task_state") or "") != "done"]
        if buy_bad:
            log("兑换料没买到（不影响本次兑换，料来自仓库）："
                + "、".join(f"{r.get('subject')}（{str(r.get('reason') or '')[:60]}）"
                            for r in buy_bad), "warn")
        # 成功或「结果不明」（已点确认）都算这一步做完了，下轮不再重复发；
        # 只有明确 blocked/failed（一键补齐、没提交）才留 failed 让下轮再试。
        ex_ok = ex_done or any(
            str(r.get("kind") or "") == "exchange"
            and str(r.get("task_state") or "") == "unknown_hold" for r in records)
        _mark(ctx.store, items, "done" if (ex_ok and not ex_bad) else "failed")
    except Exception as exc:  # noqa: BLE001
        log(f"兑换执行异常：{exc!r}", "error")
        # 落 failed 而不是 skipped：兑换的到点时刻跟着买入（没有买入时就是本轮），
        # 不记失败就没有退避，下一轮会在原地再跑一遍 → 空转忙跑。
        _mark(ctx.store, items, "failed")
    finally:
        if runtime is not None:
            try:
                runtime.stop(reason="manual", clean=True)
            except Exception:  # noqa: BLE001
                pass
            try:
                runtime.close()
            except Exception:  # noqa: BLE001
                pass


def ensure_foreground(timeout: float = 9.0) -> bool:
    """执行前把游戏窗口切到前台；抢不到就不点任何东西.

    截图走**屏幕 DC**（``session.shot`` 注释里写过：窗口被遮挡会拍到别的窗口，
    OCR 全错），而 ``click_norm`` 是按窗口客户区坐标换算成屏幕坐标去点的——
    窗口没在前台时，那一枪会打在**别人家的窗口**上。所以宁可这一轮不动手，
    也不盲点。

    探测本身异常时返回 True（沿用 ``game_in_foreground`` 的口径：不因为探测
    失败就停工）。
    """
    try:
        from dfauto import winio
        w = winio.find_game_window()
        if w is None:
            log("执行前检查：找不到《三角洲行动》窗口，本轮不点击", "error")
            return False
        if w.is_foreground():
            return True
        deadline = time.time() + max(1.0, timeout)
        while time.time() < deadline:
            try:
                w.foreground()
            except Exception:  # noqa: BLE001
                pass
            if w.is_foreground():
                log("执行前检查：已把游戏切到前台", "info")
                return True
            time.sleep(1.0)
        log(f"执行前检查：抢不到游戏前台（{timeout:.0f}s），可能被锁屏/最小化/"
            f"别的窗口置顶——本轮不点击，避免点到其它窗口", "error")
        return False
    except Exception as exc:  # noqa: BLE001
        log(f"执行前检查异常（按可继续处理）：{exc!r}", "warn")
        return True


def _run_claims(ctx: Ctx, claims: list[dict]) -> None:
    try:
        flows = ctx.ensure_flows()
        if ctx.rehearse:
            log(f"演练：将领取 {len(claims)} 个设施", "warn")
            _mark(ctx.store, claims, "skipped")
        else:
            # 领取走的是旧提交点 S05（craft_claim）：必须有"已授权操作"上下文，
            # 否则 throw BypassBlocked（2026-11-23 01:29 实跑三台全失败）。
            from dfauto.submit_guard import authorized_action
            with authorized_action("craft", "craft_claim", "loop_claim"):
                n = int(flows.claim_all() or 0)
            log(f"领取完成：{n} 次", "ok" if n else "info")
            if n:
                _round_add("done", f"{n} 个设施（领取）")
            ledger = ctx.store.load_ledger()
            if n:
                for it in claims:
                    fac = (it.get("params") or {}).get("facility")
                    for c in ledger.working():
                        if c.get("facility") == fac:
                            ledger.craft_finished(c["id"])
                ctx.store.save_ledger(ledger)
                _mark(ctx.store, claims, "done")
            else:
                # 没领到：可能还没完工、也可能早就领过了。直接看槽位状态，
                # 只有确认"已空闲"才关账本，否则保留等下一轮（不瞎关）。
                states = {s.facility: s.state for s in flows.scan_home_slots()}
                closed = 0
                for it in claims:
                    fac = (it.get("params") or {}).get("facility")
                    if states.get(fac) != "idle":
                        continue
                    for c in ledger.working():
                        if c.get("facility") == fac:
                            ledger.craft_finished(c["id"])
                            closed += 1
                if closed:
                    ctx.store.save_ledger(ledger)
                log(f"领取返回 0：槽位空闲 {closed} 个，已关账；其余保留待下一轮",
                    "info")
                _mark(ctx.store, claims, "done" if closed else "failed")
    except Exception as exc:  # noqa: BLE001
        log(f"领取失败：{exc!r}", "error")
        _mark(ctx.store, claims, "failed")


WRONG_PAGE_MARK = "wrong_page"      # market_sell 返回：当前在购买页，不是出售页
WRONG_PAGE_HOLD = 600.0             # 页面错位时整轮停多久（用户口径：10 分钟后再试）
# 对账 hold 后的重试间隔（用户口径 2026-12-04 14:53：退避 10 分钟，
# 不再 2 分钟一次——full 对账实测 6 分 44 秒，2 分钟的间隔比它还短，
# 实际效果是"对账完立刻再对账"，永远不干活）。
HOLD_RETRY = 600.0
# 卖单连续 not_found 到这个次数就先放 60 分钟，别再每轮扫 4 分钟
SELL_MISS_LIMIT = 3
SELL_MISS_HOLD = 3600.0


def _fmt_ts(ts: Any) -> str:
    try:
        return time.strftime("%m-%d %H:%M", time.localtime(float(ts or 0)))
    except (TypeError, ValueError, OSError):
        return "?"


def _log_blind(res: Any) -> None:
    """界面读不准时，把原因和接下来的动作说清楚.

    2026-12-04 18:20：未决提交不再导致 hold（账本改成几秒级防抖，见
    loop_lock.DOING_TTL），所以走到这里的 hold 只剩一个原因——**界面读不出来**
    （总览页槽位认不出、不在该在的页面）。这种情况确实不能动：认错槽位会重复
    开工，认错挂单会重复上架。
    """
    for n in (getattr(res, "notes", None) or []):
        log(f"界面读不准：{n}", "error")
    unk = list(getattr(res, "unknown_commits", None) or [])
    if unk:
        log(f"  另有 {len(unk)} 笔提交在防抖窗口内，到期自动以界面为准，无需处理",
            "warn")



def _run_sells(ctx: Ctx, sells: list[dict]) -> bool:
    """执行卖单。返回 False = 页面错位，本轮应整体停下（不再动造/核对）."""
    for idx, it in enumerate(sells):
        p = it.get("params") or {}
        try:
            # 排程时算过窗口，但计划是提前算的：真上架前再判一次（enforce 才拦）。
            allowed, next_at, gate_why = LP.sell_gate(
                ctx.cfg, str(p.get("name") or ""),
                window_fn=getattr(ctx, "window_fn", None))
            if not allowed:
                log(f"上架 {p.get('name')}：{gate_why}，本轮不点", "warn")
                _postpone(ctx.store, [it], next_at, gate_why)
                continue
            ok, why = _sell_one(ctx, p)
            log(f"上架 {p.get('name')}：{why}", "ok" if ok else "warn")
            _nm = str(p.get("name") or "")
            _round_add("done" if ok else "skipped",
                       f"{_nm}（上架）" if ok else f"{_nm} —— {why}")
            if WRONG_PAGE_MARK in why:
                # 用户口径（2026-11-24）：判到页面不对就整轮停下，10 分钟后再试。
                # 不继续点、不标 failed——这不是"卖不出去"，是"站错页面了"。
                log(f"页面错位（在交易行购买页，不是出售页）：整轮停下，"
                    f"{WRONG_PAGE_HOLD / 60:.0f} 分钟后再试", "error")
                _postpone(ctx.store, sells[idx:], time.time() + WRONG_PAGE_HOLD,
                          "页面错位，整轮推迟")
                return False
            _mark(ctx.store, [it], "done" if ok else "failed")
            if not ok and "not_found" in str(why):
                # 2026-12-04 用户口径「越来越慢」：一条定位不到的卖单会被每轮
                # 重扫一遍（逐格探测 4 分钟 + 每次失败存现场要整屏 OCR 5 秒）。
                # 连续 3 次还找不到就先放 60 分钟，别拿它烧掉整个循环的时间。
                try:
                    n_miss = int(LP.recent_failures(ctx.store).get(LP._item_key(it), 0))
                except Exception:  # noqa: BLE001
                    n_miss = 0
                if n_miss >= SELL_MISS_LIMIT:
                    _postpone(ctx.store, [it], time.time() + SELL_MISS_HOLD,
                              f"连续 {n_miss} 次没找到")
                    log(f"上架 {p.get('name')}：连续 {n_miss} 次 not_found，"
                        f"转 {SELL_MISS_HOLD / 3600:.0f} 小时后再试（不再每轮白扫）",
                        "warn")
        except Exception as exc:  # noqa: BLE001
            log(f"上架 {p.get('name')} 异常：{exc!r}", "error")
            _mark(ctx.store, [it], "failed")
    return True


def _run_crafts(ctx: Ctx, crafts: list[dict]) -> None:
    for it in crafts:
        p = it.get("params") or {}
        try:
            ok, why = _craft_batch(ctx, p)
            log(f"开工 {p.get('output')}：{why}", "ok" if ok else "warn")
            out = str(p.get("output") or "")
            if ok:
                _round_add("done", f"{out}（开工）")
                ledger = ctx.store.load_ledger()
                ledger.craft_started(facility=str(p.get("facility")),
                                     output=str(p.get("output")),
                                     qty=int(p.get("qty") or 1),
                                     seconds=int(p.get("craft_seconds") or 8 * 3600))
                ctx.store.save_ledger(ledger)
            # 演练不落 failed：失败计数（recent_failures）会把"演练未提交"
            # 当成真实连败，于是实跑时先被退避 14 分钟、连演两次还会撞上
            # fail_limit=3 直接停 6 小时（2026-11-25 18:48 实测踩到）。
            # "还在确认中"不是失败：不消耗退避次数，窗口过了自然会重试。
            if not ok and why.startswith("checking_in_flight"):
                _round_add("unknown", f"{out}（开工结果确认中）")
                _mark(ctx.store, [it], "skipped")
                continue
            if not ok:
                _round_add("skipped", f"{out} —— {why}")
            # 2026-12-04 18:55：**暂停类原因不是失败**，不该吃退避次数。
            # 实跑踩到：配额用完/价格回落中连续几轮标 failed，累计 4 次后
            # 被退避 30 分钟，本来能开工的一批被"失败次数"挡住了。
            paused = any(k in why for k in ("达到上限", "不再买", "回落", "parked"))
            mark = "done" if ok else ("skipped" if (ctx.rehearse or paused) else "failed")
            _mark(ctx.store, [it], mark)
        except Exception as exc:  # noqa: BLE001
            log(f"开工 {p.get('output')} 异常：{exc!r}", "error")
            _mark(ctx.store, [it], "skipped" if ctx.rehearse else "failed")


def execute_due(ctx: Ctx, due: list[dict]) -> None:
    """执行到期条目。同类聚合成一次导航，减少界面占用.

    **一轮之内的顺序**（2026-11-24 用户定：买 → 兑换 → 造 → 卖）：

        领 → 造（料已齐）→ 卖 → 造（还要买料）→ 核对

    两个例外都是为了"不被卡死"：

    * 某条卖单到点后已经等了 30 分钟还没轮上 → 卖提到造前面（连续开工不能
      把库存一直压着，2026-11-24 实跑 480 发 TTV 压了一整天）；
    * 需要先买料的造排在卖后面：买不一定成功（没到价、被上限挡住），把界面
      时间耗在注定失败的开工上，等于让卖单陪着等。
    """
    set_phase("execute")
    _round_reset()
    if not ctx.rehearse and due and not ensure_foreground():
        # 留在 pending：不标记失败，下一轮/人工再看（避免 FAIL_LIMIT 把它们退避 6h）
        for it in due:
            log(f"跳过 {it.get('action')} {it.get('note') or ''}：游戏不在前台", "warn")
        return
    now = time.time()
    claims = [it for it in due if it.get("action") == "claim"]
    exchanges = [it for it in due if it.get("action") == "exchange"]
    sells = [it for it in due if it.get("action") == "sell"]
    crafts = [it for it in due if it.get("action") == "craft"]
    checks = [it for it in due if it.get("action") == "check"]

    def _key(it: dict) -> tuple[int, float]:
        return (int(it.get("ticket") or 0), float(it.get("at") or 0))

    claims.sort(key=_key)
    sells.sort(key=_key)
    ready = sorted([c for c in crafts if not (c.get("params") or {}).get("buy")],
                   key=_key)
    needing = sorted([c for c in crafts if (c.get("params") or {}).get("buy")],
                     key=_key)
    aged = [it for it in sells
            if now - float(it.get("at") or now) >= LP.SELL_AGE_PROMOTE]

    hold = False
    if claims:
        _run_claims(ctx, claims)
    # 兑换是「买」的附属步骤（用户口径 2026-11-25 夜）：排程侧已把它的到点
    # 时刻对齐到同一批开工/买入，所以这里紧接在买入链路之前执行，同一个 runtime
    # 内就是「买兑换料(900000) → 兑换(899990) → 开工」，买完立刻换。
    # 不再有独立的兑换节奏（20 分钟那种特例已删）。
    if exchanges and not hold:
        _run_exchanges(ctx, exchanges)
    if aged:
        log(f"{len(aged)} 条卖单已等超过 {LP.SELL_AGE_PROMOTE / 60:.0f} 分钟，"
            f"提到开工前面", "warn")
        hold = _run_sells(ctx, sells) is False
        sells = []
    if ready and not hold:
        _run_crafts(ctx, ready)
    if sells and not hold:
        hold = _run_sells(ctx, sells) is False
    if needing and not hold:
        _run_crafts(ctx, needing)
    if checks and not hold:
        try:
            res_chk = do_reconcile(ctx, level="full", do_claim=False)
            if str(getattr(res_chk, "verdict", "ok")) == "hold":
                # 读不准就不算"核对过了"，否则锚点一写，下一次要再等 6 小时
                raise RuntimeError("对账裁决 hold：界面读不准，本次核对不计入锚点")
            _mark(ctx.store, checks, "done")
            # 记下"真的核对成功了"的时刻：下次排程以它为锚（Meta.last_check_ok）。
            # 不写这一步，锚点永远是 0，又会退回"6 小时后"的死循环。
            try:
                meta_chk = LP.MetaStore(ctx.store.root).load()
                meta_chk.last_check_ok = time.time()
                LP.MetaStore(ctx.store.root).save(meta_chk)
            except Exception as exc:  # noqa: BLE001
                log(f"核对锚点回写失败（下次仍会立即重试）：{exc!r}", "warn")
        except Exception as exc:  # noqa: BLE001
            log(f"挂单核对异常：{exc!r}", "error")
            _mark(ctx.store, checks, "failed")
    if hold:
        # 页面错位：这一轮剩下的（卖 / 造 / 核对）全部推迟，别在半错的界面上继续。
        left = [it for it in (sells + ready + needing + checks) if it.get("id")]
        if left:
            log(f"页面错位：把剩余 {len(left)} 条也推迟 "
                f"{WRONG_PAGE_HOLD / 60:.0f} 分钟", "warn")
            _postpone(ctx.store, left, time.time() + WRONG_PAGE_HOLD,
                      "页面错位，整轮推迟")


# --------------------------------------------------------------------------- 主流程
def run_resident(cfg: dict, *, owner: str = "loop", deadline: float = float("inf"),
                 idle_max: float | None = None, yield_enabled: bool = True,
                 rehearse: bool = False, once: bool = False,
                 craft_cutoff: float | None = None,
                 lock: OwnerLock | None = None) -> int:
    """常驻循环主体：对账 → 排程 → 执行 → 睡到下一件事（命令行与 GUI 共用）.

    停止统一看模块级 ``_stop``：命令行由 heartbeat 里的 F12 / 急停标记 set，
    GUI 由「停止」按钮 set（**启动前必须 clear**，否则一进循环就退出）。

    ``lock`` 传入 = 调用方已持有窗口锁（GUI 用自己的 owner），本函数不抢也不放；
    传 ``None`` 则自己抢、退出时释放。
    """
    loop_cfg = cfg.get("loop") or {}
    if idle_max is None:
        idle_max = float(loop_cfg.get("idle_seconds", LP.IDLE_MAX))
    # 有待办直接睡到那件事（制造周期里不再每 10 分钟空醒一次）
    sleep_to_next = bool(loop_cfg.get("sleep_to_next", True))
    retry_window = float(loop_cfg.get("fail_window_hours",
                                      LP.FAIL_WINDOW / 3600.0) or 0) * 3600.0
    # 失败后多久醒来重排一次（拿新的退避时刻）；与 fail_backoff_minutes 同源
    fail_step = float(loop_cfg.get("fail_backoff_minutes",
                                   LP.FAIL_BACKOFF_MIN / 60.0) or 0) * 60.0

    own_lock = lock is None
    if own_lock:
        lock = OwnerLock()
        ok, why = lock.acquire(owner, ttl=90, wait=15, note="custom_loop")
        if not ok:
            log(f"拒绝启动：游戏窗口已被占用（{why}）。"
                f"请先关掉另一个循环/自动运行，或等它退出。", "error")
            return EXIT_LOCKED

    store = LoopStore()
    moved = CommitLog(store.root).migrate_stale()
    if moved:
        log(f"上次有 {len(moved)} 笔提交停在'进行中'，已标为结果不明（不会自动重放）", "warn")
    if store.interrupted():
        log("上次不是干净退出（被关窗/断电/崩溃），先对账再动手", "warn")
    store.begin("boot")

    ctx = Ctx(cfg, rehearse=rehearse)
    # 预热重模块：numpy/cv2 的懒加载在多线程同时 import 时会撞循环导入
    # （2026-11-22 实测 ImportError: NDArray）。必须在起线程之前串行做掉。
    hotkey_down = None
    try:
        import dfauto.ocr as _ocr  # noqa: F401
        from dfauto.automation import hotkey_down as _hk
        hotkey_down = _hk
        log("重模块（OCR/图像）预热完成")
    except Exception as exc:  # noqa: BLE001
        log(f"预热导入失败（OCR 可能不可用、F12 检测关闭）：{exc!r}", "warn")

    hb = threading.Thread(target=heartbeat, args=(store, lock, owner, hotkey_down),
                          name="hb", daemon=True)
    hb.start()

    meta_store = LP.MetaStore(store.root)
    code = EXIT_OK
    try:
        # ---------------- 启动对账（强制 full：要知道挂单还在不在）
        set_phase("boot_reconcile")
        if not rehearse and not ensure_foreground():
            # 读不到前台就截图 → 拍到别的窗口 → OCR 全错 → 会把槽位/挂单认错。
            # 这种情况什么都不做，比"对着一堆错字对账"安全。
            log("启动对账前检查：游戏不在前台，本轮不读界面、不点击", "error")
            store.end("unfocused")
            code = EXIT_ERROR
            return code
        # 2026-12-04 18:20 用户口径（架构级）：账本只做**几秒级防抖**，不是长期记忆。
        # 使用场景是"即开即关、随时启停"，所以每次启动都等于从零开始：
        # 界面是唯一真相，账本里未决的记录超过 DOING_TTL 就自动按未完成放行
        # （loop_lock.begin）。之前那一版把未决当永久欠账，后果是任务线停摆、
        # 要人工清账——与使用场景直接冲突，已回滚。
        #
        # 于是 hold 只剩一个来源：**界面读不准**（reconcile 里只有 read_ok=False
        # 那几处）。这种情况真的不能动——认错槽位会重复开工，认错挂单会重复上架。
        res = do_reconcile(ctx, level="full", do_claim=not rehearse)
        blind = False
        if res.verdict == "hold":
            _log_blind(res)
            blind = True
            log(f"界面不可读：本轮不执行任何动作，{HOLD_RETRY / 60:.0f} 分钟后"
                f"用轻量对账重试（进程继续运行，不退出）", "error")
            if _stop.wait(HOLD_RETRY):
                store.end("stopped")
                return EXIT_OK
        if res.verdict != "hold":
            # 启动这次 full 对账本身就是「读到了界面真相」的一次核对，记进锚点。
            # 不记的话锚点永远是 0，排程会以为从没核对过、每轮都想再 full 一次。
            try:
                _m = meta_store.load()
                _m.last_check_ok = time.time()
                meta_store.save(_m)
                log(f"启动对账计入核对锚点：下一次核对约 "
                    f"{time.strftime('%H:%M', time.localtime(time.time() + LP.CHECK_INTERVAL))}",
                    "info")
            except Exception as exc:  # noqa: BLE001
                log(f"启动对账锚点回写失败（不影响本轮）：{exc!r}", "warn")

        cycle = 0
        while not _stop.is_set() and time.time() < deadline:
            # 0) 启动对账读不准时（blind），先用**轻量**的 slots 级探测界面
            #    有没有恢复：只读总览页四张卡（约 40 秒），不像 full 那样
            #    逛交易行 + 三个兑换品（6 分 44 秒）。恢复不了就继续等，
            #    进程一直活着，但不重复烧 full。
            if blind:
                set_phase("blind_probe")
                probe = do_reconcile(ctx, level="slots", do_claim=False)
                if probe.verdict == "hold":
                    why = (probe.notes or ["界面仍不可读"])[-1]
                    log(f"界面仍不可读（{why}）；{HOLD_RETRY / 60:.0f} 分钟后重试",
                        "error")
                    set_phase("sleep")
                    if _stop.wait(HOLD_RETRY):
                        break
                    continue
                blind = False
                log("界面恢复可读，恢复正常执行", "ok")
                try:
                    _m = meta_store.load()
                    _m.last_check_ok = time.time()
                    meta_store.save(_m)
                except Exception:  # noqa: BLE001
                    pass

            cycle += 1
            set_phase("cycle")
            log(f"---------- 第 {cycle} 轮 ----------")

            # 1) 先重排程（整表替换 pending），再执行到期的。
            #    顺序不能反：上一轮排的 at 可能已经过期（那时以为要立即上架，
            #    其实东西还在制），先执行就会拿陈旧计划干活。
            #    failed/done 保留：失败次数是退避依据。
            set_phase("plan")
            built = LP.build_entries(cfg, store, window_fn=ctx.window_fn,
                                     craft_cutoff=craft_cutoff)
            meta = meta_store.load()
            changed = bool(meta.plan_fingerprint) and meta.plan_fingerprint != built["fingerprint"]
            added = LP.apply_entries(store, built, replace=True)
            meta.plan_fingerprint = built["fingerprint"]
            meta.last_plan_at = time.time()
            meta.notes = built["notes"][-20:]
            meta_store.save(meta)
            log(f"排程更新：{added} 条"
                + ("（清单已变更）" if changed else ""), "ok" if added else "info")
            for n in built["notes"]:
                log(f"排程备注：{n}", "warn")
            for row in LP.pending_view(store, limit=10):
                log(f"  待办 {row['at']}（{row['in']}）{row['action']} "
                    f"{row['params'] or ''} {row['note'] or ''}")

            # 2) 执行到期条目
            due = store.load_schedule().due(time.time())
            if due:
                log(f"到期待办 {len(due)} 条：" +
                    "、".join(f"{it.get('action')}({(it.get('params') or {}).get('name') or (it.get('params') or {}).get('output') or (it.get('params') or {}).get('facility') or ''})"
                              for it in due))
                execute_due(ctx, due)
            else:
                log("本轮没有到期待办")

            # 2.5) 刚领完 → 槽位空出来了，立刻重排一次把「开工」做掉。
            #      否则 --once 一轮就退出，要等下一次触发才排 craft，
            #      8 小时制造等于白等一晚（2026-11-23 夜班踩到）。
            if due and any(it.get("action") == "claim" for it in due):
                set_phase("replan")
                built2 = LP.build_entries(cfg, store, window_fn=ctx.window_fn,
                                          craft_cutoff=craft_cutoff)
                LP.apply_entries(store, built2, replace=True)
                sched2 = store.load_schedule()
                now2 = time.time()
                due2 = [it for it in sched2.due(now2) if it.get("action") == "craft"]
                if due2:
                    log("领取后重排：立即开工 " + "、".join(
                        str((it.get("params") or {}).get("output") or "") for it in due2))
                    execute_due(ctx, due2)
                else:
                    log("领取后重排：没有可开工的条目（受材料/窗口/每日上限限制）", "info")

                # 2.6) 刚领完货 → 上架条目排在「领取 + 几分钟」之后。--once 原来做完
                #      craft 就 break，于是「领到了却没上架」（2026-11-23 12:44 实机：
                #      4 件全领回、3 条 sell 排在 12:42 却一条没执行）。
                #      这里只在 --once 且 5 分钟内到期时才等，常驻模式不受影响。
                if once and not rehearse:
                    pend_sell = [it for it in sched2.pending()
                                 if it.get("action") == "sell"]
                    soon = [it for it in pend_sell
                            if float(it.get("at") or 0) <= time.time() + 300]
                    if soon:
                        wait = max(0.0, min(float(it["at"]) for it in soon)
                                   - time.time()) + 2
                        log(f"等 {wait:.0f}s 让 {len(soon)} 条上架条目到期（领完就地卖）")
                        time.sleep(wait)
                        due_sell = store.load_schedule().due(time.time())
                        if due_sell:
                            execute_due(ctx, due_sell)

            # 2.9) 本轮小结：人只需要知道"成了什么、哪里没看清"。
            _round_report(ctx, cycle)
            if once:
                break
            # 3) 睡到下一件事
            wake, why = LP.next_wake(store, idle_max=idle_max,
                                     sleep_to_next=sleep_to_next,
                                     retry_window=retry_window,
                                     retry_poll=fail_step or 600.0)
            set_phase("sleep")
            log(f"睡到 {datetime.fromtimestamp(wake):%H:%M:%S}（{why}）")
            if sleep_until(min(wake, deadline), ctx, yield_enabled=yield_enabled):
                do_reconcile(ctx, level="slots", do_claim=not rehearse)

        if _stop.is_set():
            stop_reason = "f12"
        elif time.time() >= deadline:
            stop_reason = "deadline"
        else:
            stop_reason = "done"
        store.end(stop_reason)
    except Exception as exc:  # noqa: BLE001
        log(f"主流程异常：{exc!r}\n{traceback.format_exc(limit=6)}", "error")
        try:
            store.end("error")
        except Exception:  # noqa: BLE001
            pass
        code = EXIT_ERROR
    finally:
        _stop.set()
        try:
            if ctx.session is not None:
                ctx.session.stopped.set()
        except Exception:  # noqa: BLE001
            pass
        if own_lock:
            lock.release()
        log(f"===== 常驻循环退出 code={code} =====")
    return code


def main() -> int:
    ap = argparse.ArgumentParser(description="DFAuto 自定义常驻循环")
    ap.add_argument("--once", action="store_true", help="只跑一轮就退出（试跑用）")
    ap.add_argument("--rehearse", action="store_true", help="演练：对账+排程+打印，不提交")
    ap.add_argument("--no-yield", action="store_true", help="不因游戏失焦而暂停")
    ap.add_argument("--idle", type=float, default=None, help="空闲睡眠上限（秒）")
    ap.add_argument("--minutes", type=float, default=0, help="总时长上限（0=不限）")
    ap.add_argument("--until", default=None,
                    help="跑到某个钟点自动收尾（HH:MM；今天没过就是今天，过了就是明天）")
    ap.add_argument("--no-craft-cutoff", action="store_true",
                    help="收工前不足 8.5 小时也照常开新批次（默认不开）")
    ap.add_argument("--owner", default="loop", help="锁的 owner 名")
    args = ap.parse_args()

    faulthandler.enable()
    cfg = config_mod.load()
    loop_cfg = cfg.get("loop") or {}
    idle_max = float(args.idle or loop_cfg.get("idle_seconds", LP.IDLE_MAX))
    yield_enabled = not args.no_yield and bool(loop_cfg.get("yield_when_unfocused", True))

    try:
        deadline = resolve_deadline(args.until, args.minutes)
    except ValueError as exc:
        print(f"参数错误：{exc}", file=sys.stderr)
        return EXIT_ERROR
    craft_cutoff = None if args.no_craft_cutoff else craft_cutoff_for(deadline)

    log(f"===== custom_loop 启动 pid={os.getpid()} "
        f"模式={'演练' if args.rehearse else ('实跑' if config_mod.live_enabled(cfg) else '非实跑')}"
        f" once={args.once} yield={yield_enabled} =====")
    if deadline == float("inf"):
        log("收工时间：未设（跑到 F12 / 关窗）")
    else:
        log(f"收工时间：{datetime.fromtimestamp(deadline):%Y-%m-%d %H:%M}"
            f"；开工截止："
            + (f"{datetime.fromtimestamp(craft_cutoff):%H:%M}" if craft_cutoff else "不限")
            + "（截止后只领取/上架/核对，不再开新批次）")
    log(f"日志：{LOGFILE}")

    return run_resident(cfg, owner=args.owner, deadline=deadline, idle_max=idle_max,
                        yield_enabled=yield_enabled, rehearse=args.rehearse,
                        once=args.once, craft_cutoff=craft_cutoff)


if __name__ == "__main__":
    sys.exit(main())
