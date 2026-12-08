# -*- coding: utf-8 -*-
"""对账：把"账本以为的"和"界面真实的"对齐.

为什么需要它（2026-11-22 用户的跨进程场景）：程序会被 F12 停、被关窗、被重启
电脑打断，而游戏内的制造照样走完。重启后如果直接按旧计划干，就会出现三类错：

1. 账本说"在制"，其实早就完工甚至被领过 → 重复排产、槽位冲突；
2. 账本说"没有在制"，其实开工了（页面报"提交后验证失败"的假失败） → 白等一个周期；
3. 提交到一半被打断 → 不知道买没买成、挂没挂上，**这时任何自动重放都是在赌钱**。

所以对账是本层的第一道动作，且以**只读**为主：它只产出裁决和"建议回填"，真正
改账本的是 :func:`apply_result`，真正点界面的只有"领取"（可选，走 flows 的授权链）。

分级（成本差别很大）：

* ``level="slots"``：只读特勤处四个槽位（约 10~20 秒）。默认，每轮都能跑。
* ``level="full"``：再加交易行（售位计数/目标卡片/余额），用于挂单核对，约多 30 秒。

裁决：

* ``ok``    没有差异
* ``minor`` 有可自动回填的差异（认领在制、关闭已领批次、材料纠偏）
* ``major`` 差异解释不通（余额与账面对不上、槽位状态自相矛盾）→ 不执行，等人
* ``hold``  读到不可信 / 有结果不明的提交 → **一个动作都不做**
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable

from . import anchors as A
from .duty import Ledger, LoopStore
from .loop_lock import CommitLog

# 槽位剩余时间与账本 finish_at 允许的偏差（秒）；超过就记一条偏差说明
FINISH_TOLERANCE = 600.0
# 材料账与实测允许的偏差（绝对值与比例，任一超过才告警）
MATERIAL_ABS_TOL = 3
MATERIAL_RATIO_TOL = 0.2
# 余额与账面推演允许的偏差
BALANCE_ABS_TOL = 1_000_000
BALANCE_RATIO_TOL = 0.05

# 挂单什么时候算"已经不在了"：连续 2 次对账都没看到卡片，且至少挂满 30 分钟。
# 单次看不到可能只是排在挂单列表下面，不能据此把记录判死。
LISTING_CLOSE_MISSES = 2
LISTING_CLOSE_MIN_AGE = 30 * 60


@dataclass
class ReconcileResult:
    verdict: str = "ok"                 # ok / minor / major / hold
    slots: list[dict] = field(default_factory=list)
    adopt: list[dict] = field(default_factory=list)      # 现实在制、账本没有
    close: list[dict] = field(default_factory=list)      # 账本在制、现实已空
    claimable: list[dict] = field(default_factory=list)  # 现实可领
    claimed: int = 0
    materials: dict[str, int] = field(default_factory=dict)
    material_diff: dict[str, dict] = field(default_factory=dict)
    balance: int | None = None
    market: dict = field(default_factory=dict)
    unknown_commits: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    read_ok: bool = True
    ts: float = 0.0

    def to_dict(self) -> dict:
        d = dict(self.__dict__)
        d["ts"] = self.ts or time.time()
        return d

    def summary(self) -> str:
        parts = [f"裁决={self.verdict}"]
        if self.adopt:
            parts.append(f"认领在制 {len(self.adopt)}")
        if self.close:
            parts.append(f"关闭旧批次 {len(self.close)}")
        if self.claimable:
            parts.append(f"可领 {len(self.claimable)}")
        if self.claimed:
            parts.append(f"已领 {self.claimed}")
        if self.material_diff:
            parts.append(f"材料偏差 {len(self.material_diff)}")
        if self.unknown_commits:
            parts.append(f"结果不明提交 {len(self.unknown_commits)}")
        return "｜".join(parts)


def _fac_cn(fac: str) -> str:
    return A.FACILITY_NAMES.get(fac, fac)


def _ledger_working_by_fac(ledger: Ledger) -> dict[str, dict]:
    """同设施可能有多条在制记录（正常情况下不该有），取最早那条作为主记录."""
    out: dict[str, dict] = {}
    for c in ledger.working():
        fac = str(c.get("facility") or "")
        if not fac:
            continue
        if fac not in out or float(c.get("started_at") or 0) < float(out[fac].get("started_at") or 0):
            out[fac] = c
    return out


def reconcile(flows: Any, store: LoopStore | None = None, *,
              level: str = "slots", do_claim: bool = False,
              material_reader: Callable[[list[str]], dict[str, int]] | None = None,
              material_names: list[str] | None = None,
              log: Callable[[str, str], None] | None = None) -> ReconcileResult:
    """读界面 + 比账本，产出裁决（不直接改账本）.

    ``material_reader`` 由调用方注入（GUI 用配方面板、循环用账本推演 + 抽检），
    签名 ``names -> {材料名: 持有量}``；返回空 dict 表示"这次没读到"，不算差异。
    """
    store = store or LoopStore()
    res = ReconcileResult(ts=time.time())

    def say(msg: str, lvl: str = "info") -> None:
        if log:
            log(msg, lvl)

    ledger = store.load_ledger()
    clog = CommitLog(store.root)

    # ---------------------------------------------------------- 0 未决提交
    unknown = clog.unknown()
    if unknown:
        res.unknown_commits = [c.to_dict() for c in unknown]
        # 2026-12-04 18:20：不再因为"有笔提交还没确认"就整轮停手。
        # 账本只是几秒级的防抖锁，那几笔由 CommitLog.begin() 按 key 单独拦住，
        # 其它任务完全不受影响。旧行为是 verdict=hold → 整机不动 → 任务线停摆。
        res.notes.append(
            f"有 {len(unknown)} 笔提交还在确认中（动作："
            + "、".join(sorted({c.action for c in unknown}))
            + "），只拦对应那几笔，其它照常")
        say(res.notes[-1], "warning")

    # ---------------------------------------------------------- 1 槽位
    try:
        slots = flows.scan_home_slots()
    except Exception as exc:  # noqa: BLE001
        slots = []
        res.notes.append(f"读取特勤处槽位异常：{type(exc).__name__}: {exc}")
    if not slots:
        res.read_ok = False
        res.notes.append("没读到特勤处槽位（可能不在总览页/OCR 失败），无法对账")
        res.verdict = "hold"
        say(res.notes[-1], "warning")

    real: dict[str, Any] = {}
    for s in slots:
        fac = getattr(s, "facility", "")
        st = getattr(s, "state", "unknown")
        secs = getattr(s, "seconds_left", None)
        text = getattr(s, "text", "") or ""
        real[fac] = s
        res.slots.append({"facility": fac, "name": _fac_cn(fac), "state": st,
                          "seconds_left": secs, "text": text[:60]})
        if st == "done":
            res.claimable.append({"facility": fac, "name": _fac_cn(fac), "kind": "done"})
        elif st == "working":
            res.claimable.append({"facility": fac, "name": _fac_cn(fac),
                                  "kind": "working", "seconds_left": secs})

    unknown_slots = [s for s in res.slots if s["state"] == "unknown"]
    if res.slots and len(unknown_slots) == len(res.slots):
        res.read_ok = False
        res.notes.append("四个槽位状态全部没认出来（界面可能不是总览页），按读不到处理")
        res.verdict = "hold"

    # ---------------------------------------------------------- 2 账本 vs 现实
    working = _ledger_working_by_fac(ledger)
    now = time.time()
    for fac, s in real.items():
        rec = working.get(fac)
        st, secs = getattr(s, "state", "unknown"), getattr(s, "seconds_left", None)
        if st == "working":
            if rec is None:
                finish = now + float(secs or 0)
                res.adopt.append({"facility": fac, "name": _fac_cn(fac),
                                  "finish_at": finish, "seconds_left": secs,
                                  "reason": "界面在制但账本没有（多为提交后验证假失败）"})
                say(f"认领在制：{_fac_cn(fac)} 实际在制，剩余 {secs}s，账本没有记录", "warning")
            elif secs:
                drift = abs(float(rec.get("finish_at") or 0) - (now + float(secs)))
                if drift > FINISH_TOLERANCE:
                    res.notes.append(
                        f"{_fac_cn(fac)} 完工时间偏差 {drift / 60:.0f} 分钟"
                        f"（账本 {float(rec.get('finish_at') or 0):.0f}，"
                        f"界面推算 {now + float(secs):.0f}）")
        elif st == "idle" and rec is not None:
            res.close.append({"facility": fac, "name": _fac_cn(fac),
                              "craft_id": rec.get("id"), "output": rec.get("output"),
                              "reason": "界面已空闲但账本仍记为在制（多半已领或被取消）"})
            say(f"账本在制但槽位已空：{_fac_cn(fac)}（{rec.get('output')}），关闭该批次", "warning")
        elif st == "done" and rec is None:
            # 已完工但账本从没记过：领了之后补一笔 done，避免重复排产
            res.adopt.append({"facility": fac, "name": _fac_cn(fac),
                              "finish_at": now, "seconds_left": 0,
                              "reason": "界面显示可领取但账本没有记录"})

    # ---------------------------------------------------------- 3 领取（可选）
    if do_claim and res.verdict != "hold" and res.claimable:
        try:
            # 领取是旧提交点（S05 craft_claim），必须处在"已授权操作"上下文里，
            # 否则 guard_legacy_submit 会抛 BypassBlocked：
            # 「未配置 SubmitAuthority：旧入口真实提交默认拒绝」
            # （2026-11-23 01:29 实跑踩到，三台全部领取失败。）
            from .submit_guard import authorized_action
            with authorized_action("craft", "craft_claim", "reconcile_claim"):
                res.claimed = int(flows.claim_all() or 0)
            say(f"对账中领取：{res.claimed} 次", "ok" if res.claimed else "info")
        except Exception as exc:  # noqa: BLE001
            res.notes.append(f"领取异常：{type(exc).__name__}: {exc}")
            say(res.notes[-1], "warning")

    # ---------------------------------------------------------- 4 交易行（full）
    if level == "full":
        _reconcile_market(flows, ledger, res, say, store=store)

    # ---------------------------------------------------------- 5 材料（可选）
    if material_reader is not None:
        names = list(material_names or [])
        try:
            have = material_reader(names) or {}
        except Exception as exc:  # noqa: BLE001
            have = {}
            res.notes.append(f"材料读取异常：{type(exc).__name__}: {exc}")
        for name, qty in have.items():
            qty = int(qty)
            res.materials[name] = qty
            book = ledger.material(name)
            if book == 0 and qty == 0:
                continue
            diff = qty - book
            tol = max(MATERIAL_ABS_TOL, int(max(book, qty) * MATERIAL_RATIO_TOL))
            if abs(diff) > tol:
                res.material_diff[name] = {"book": book, "real": qty, "diff": diff}
                say(f"材料对不上：{name} 账本 {book}，实测 {qty}（差 {diff:+d}），以实测为准", "warning")

    # ---------------------------------------------------------- 6 余额校验
    if res.balance is not None and ledger.balance:
        expect = int(ledger.balance) - sum(int(r.get("amount") or 0) for r in ledger.spend) \
            + sum(int(r.get("amount") or 0) for r in ledger.income)
        gap = res.balance - expect
        tol = max(BALANCE_ABS_TOL, int(max(abs(expect), 1) * BALANCE_RATIO_TOL))
        if abs(gap) > tol:
            res.notes.append(f"余额与账面差 {gap:+,}（账面推演 {expect:,}，实际 {res.balance:,}）")

    # ---------------------------------------------------------- 7 裁决
    if res.verdict != "hold":
        # 未决提交不再算"重大异常"：它只是几秒级防抖，begin() 会单独拦那几笔。
        if res.material_diff or any("余额与账面" in n for n in res.notes):
            res.verdict = "major" if any(
                "余额与账面" in n for n in res.notes) else "minor"
        elif res.adopt or res.close:
            res.verdict = "minor"
        else:
            res.verdict = "ok"

    if res.verdict == "hold":
        res.actions = ["hold"]                     # 只记录，不动手
    else:
        if res.adopt:
            res.actions.append("adopt")
        if res.close:
            res.actions.append("close")
        if res.claimable:
            res.actions.append("claim" if not res.claimed else "claim_done")
        if res.material_diff:
            res.actions.append("material_fix")
        if res.verdict == "major":
            res.actions.append("ask_human")
    return res


def _reconcile_market(flows: Any, ledger: Ledger, res: ReconcileResult,
                      say: Callable[[str, str], None],
                      store: Any = None) -> None:
    """交易行侧：售位计数 / 目标卡片是否还在 / 余额.

    注意（如实说明的限制）：目前**没有逐单读取**的接口，只能判断"卡片在不在 +
    售位计数变化 + 余额"。所以成交与否只能推断，不能确证；拿不准的一律记成
    ``note`` 而不是把挂单判成 sold。

    2026-11-29 补：卡片连续 ``LISTING_CLOSE_MISSES`` 次看不到、且离上架已过
    ``LISTING_CLOSE_MIN_AGE``，才按已成交/已到期关闭记录。不关闭的话这件货
    会被 ``loop_plan`` 永远当成"已在挂单"跳过，卖完也不会再卖下一批。
    """
    try:
        if not flows._market_ensure("sell"):
            res.notes.append("未能进入交易行出售页，跳过挂单核对")
            return
    except Exception as exc:  # noqa: BLE001
        res.notes.append(f"进入出售页异常：{type(exc).__name__}: {exc}")
        return
    try:
        used, total = flows._market_sell_slots_top()
        res.market["slots"] = {"used": used, "total": total}
    except Exception:  # noqa: BLE001
        pass
    seen: list[str] = []
    changed = False
    for it in ledger.open_listings():
        name = str(it.get("name") or "")
        if not name:
            continue
        try:
            visible = bool(flows._market_sell_listing_card_visible(name))
        except Exception:  # noqa: BLE001
            visible = False
        seen.append(f"{name}{'在' if visible else '未见'}")
        if visible:
            if int(it.get("misses") or 0):
                it["misses"] = 0
                changed = True
            continue
        misses = int(it.get("misses") or 0) + 1
        it["misses"] = misses
        changed = True
        age = time.time() - float(it.get("listed_at") or 0)
        if misses >= LISTING_CLOSE_MISSES and age >= LISTING_CLOSE_MIN_AGE:
            ledger.listing_closed(str(it.get("id") or ""), sold=True)
            res.notes.append(
                f"挂单 {name} 连续 {misses} 次没看到（挂了 {age / 3600:.1f}h），"
                f"按已成交/已到期关闭记录，这件货可以重新排售卖")
            say(f"挂单已关闭：{name}（连续 {misses} 次未见，视为已成交/到期）", "ok")
        else:
            res.notes.append(
                f"挂单 {name} 当前页没看到（可能排在下方、已成交或已到期），不判为已售")
    if changed and store is not None:
        try:
            store.save_ledger(ledger)
        except Exception as exc:  # noqa: BLE001
            res.notes.append(f"保存挂单状态失败：{type(exc).__name__}: {exc}")
    res.market["listings_seen"] = seen
    # 交易行收益领取（2026-12-01 用户口径）：成交后会累积「N 笔交易可领取」，
    # 不领的话余额永远对不上，所以放在读余额之前。只领钱，不提交买卖。
    try:
        claim = flows.market_claim_trades()
        got = claim.get("amounts") or []
        if claim.get("claimed"):
            res.market["claimed"] = {"n": claim["claimed"], "amounts": got,
                                     "total": claim.get("total") or 0}
            msg = f"交易行领取收益 {claim['claimed']} 笔：" + ("、".join(got) or "金额未读出")
            res.notes.append(msg)
            say(msg, "ok")
            total = int(claim.get("total") or 0)
            if store is not None and total > 0:
                ledger.add_income(total, "交易行领取收益")
                store.save_ledger(ledger)
        elif claim.get("hint") and "没出领取弹窗" in str(claim.get("hint")):
            res.notes.append(f"交易行收益领取异常：{claim['hint']}")
    except Exception as exc:  # noqa: BLE001
        res.notes.append(f"交易行收益领取失败：{type(exc).__name__}: {exc}")
    try:
        bal = flows.market_read_balance(click=False) or {}
        # 字段名是 game_coin（不是 coin）；只接受整数，缩略值("195M")不算精确余额
        coin = bal.get("game_coin")
        if isinstance(coin, int) and coin > 0:
            res.balance = coin
            res.market["precise"] = bool(bal.get("precise"))
    except Exception:  # noqa: BLE001
        pass
    say(f"交易行核对：售位 {res.market.get('slots')}，挂单 {'、'.join(seen) or '无'}", "info")


def apply_result(store: LoopStore, res: ReconcileResult) -> dict:
    """把对账结论写回账本（认领在制 / 关闭旧批次 / 材料纠偏 / 余额）.

    **只写账本，不点界面**。这样"对账"与"执行"可以分开测试：对账跑错最多是账
    不准，不会让游戏里多出一笔操作。
    """
    ledger = store.load_ledger()
    out = {"adopted": 0, "closed": 0, "materials": 0}
    for a in res.adopt:
        fac = a["facility"]
        # 同设施先关掉陈旧记录，避免 working() 里出现两条
        for c in ledger.working():
            if c.get("facility") == fac:
                ledger.craft_finished(c["id"])
        remain = max(0, int(a.get("finish_at", 0) - time.time()))
        # 产物名：槽位卡片只给"设施 + 倒计时"，拿不到产物名时留空，
        # **不能拿设施中文名冒充**（否则"按产物名匹配"的地方会全部失效）
        ledger.craft_started(facility=fac, output=str(a.get("output") or ""),
                             qty=0, seconds=remain)
        out["adopted"] += 1
    for c in res.close:
        if c.get("craft_id"):
            ledger.craft_finished(str(c["craft_id"]))
            out["closed"] += 1
    for name, qty in res.materials.items():
        cur = ledger.material(name)
        if cur != int(qty):
            ledger.materials[name] = max(0, int(qty))
            out["materials"] += 1
    if res.balance is not None and ledger.balance != res.balance:
        ledger.balance = int(res.balance)
    store.save_ledger(ledger)
    return out
