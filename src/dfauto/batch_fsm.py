"""批次状态机：对账 → 买 → 下一轮再对账，最多 N 次对账后不再买。

用户口径（2026-11-28）：

* 买入**不再核验「交易记录 → 购买记录」**。那一页是累计流水，只能证明
  "这个物品的累计数量变多了"，证明不了"这一单成了"；而且只显示 5 行，
  9 项要找齐必须翻页——它是全流程最贵的识别负担，也是误判→重复买的源头。
  改成：买完直接用**使用处**（配方详情里的「持有 N」）够不够来判。
* **每发生一次对账就计一次，跨轮累计**。第 ``max_audits`` 次对账之后不再买，
  批次转 ``onhold`` 等人工。这样即便某一轮识别错，也不会每 10 分钟重买一轮。
* **价格拦截**（单价 > 上限）的项单独记 ``parked``，不计次数、不再重买。
  但"整批都被价格拦"不能无限等（2026-11-28 实跑：医疗箱卡 5 小时、对账 6 次）：
  先按 ``relax_pct`` 放宽上限**试买一次**；那一次还是超限，就 ``onhold`` 停运转人工。
* **读不到持有量 → 本轮不买、也不计数**。现状是"按账本推演缺口买（可能多买、
  不会少买）"，那正是重复买料的放大器。

状态只落磁盘（``data/loop/batches.json``）：常驻循环每轮都不保证同一进程，
内存状态机活不过一轮，只有文件能在轮与轮之间记住"已经对账过几次"。

本模块**不点界面、不提交**，只做记账与判定（纯函数 + 读写文件），
所以可以完全离线测试。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from . import config as dfconfig

# 最多对账次数（含每轮开始那一次）。3 = 第 3 次对账后不再买，
# 也就是最多 2 轮买入；想买 3 轮把它设成 4。
MAX_AUDITS = 3
# 整批差额全被价格拦时，放宽多少百分比再试一次（0 = 不放宽，直接转人工）
RELAX_PCT = 5
# 放宽那次买不到之后，最多再等多久转人工（分钟）；0 = 立刻转
RELAX_ONHOLD_MINUTES = 60
# 保留最近几次对账的持有量快照（诊断用，不需要全留）
_KEEP_AUDITS = 8
# 卷宗保留天数：完工/停摆的批次记 3 天足够回溯
_KEEP_DAYS = 3

_FILE = "batches.json"
_DATA_DIR: str | Path | None = None      # 测试用覆盖；None = 正常 data/loop


def _dir() -> Path:
    if _DATA_DIR:
        return Path(_DATA_DIR)
    return Path(dfconfig.DATA) / "loop"


def _path() -> Path:
    return _dir() / _FILE


# --------------------------------------------------------------------- 读写
def load() -> dict[str, dict]:
    """读全部批次卷宗；文件坏了按空处理（判定层允许丢历史，不允许崩）."""
    try:
        raw = json.loads(_path().read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 缺失/损坏都当空
        return {}
    if not isinstance(raw, dict):
        return {}
    return {str(k): v for k, v in raw.items() if isinstance(v, dict)}


def save(data: dict[str, dict]) -> None:
    """原子写：先写临时文件再 replace，避免中途崩溃留下半个 JSON."""
    p = _path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, p)
    except Exception:  # noqa: BLE001 - 记账失败不影响主流程（下一轮重新计）
        pass


def purge(data: dict[str, dict], *, now: float | None = None) -> dict[str, dict]:
    """丢掉过期批次：完工的留 1 天、其余留 3 天."""
    now = time.time() if now is None else float(now)
    out: dict[str, dict] = {}
    for k, rec in data.items():
        ts = float(rec.get("updated_at") or rec.get("created_at") or 0)
        if not ts:
            continue
        keep_days = 1 if str(rec.get("state")) == "done" else _KEEP_DAYS
        if now - ts <= keep_days * 86400:
            out[k] = rec
    return out


# --------------------------------------------------------------------- 单条
def entry(data: dict[str, dict], key: str) -> dict:
    """取一条卷宗（不存在就建）."""
    rec = data.get(key)
    if not isinstance(rec, dict):
        rec = {
            "key": key,
            "state": "open",          # open | done | onhold | parked
            "audits": [],             # [{ts, hold}]，长度即"第几次对账"
            "parked": {},             # {物品名: {"reason","ts"}}
            "no_hold": 0,             # 连续读不到持有量的轮数（只日志用）
            "created_at": time.time(),
            "updated_at": time.time(),
        }
        data[key] = rec
    rec.setdefault("audits", [])
    rec.setdefault("parked", {})
    rec.setdefault("state", "open")
    rec.setdefault("no_hold", 0)
    return rec


def audits_done(rec: dict) -> int:
    return len(rec.get("audits") or [])


def is_parked(rec: dict, name: str, *, now: float | None = None,
              ttl_minutes: int = 0) -> bool:
    """这个物品是否还在"价格拦截、不许重买"里.

    ``ttl_minutes`` > 0 时给了**过期重试**：拦截记录超过这么久就失效，下一轮
    会重新报价——价格真跌回上限内就能买进，而不是本批内永久封死
    （2026-11-28 发现：parked 一旦写入没有任何解除机制，纯净水改固定上限后
    本批仍然买不到）。0 = 永不过期（旧行为）。
    """
    got = (rec.get("parked") or {}).get(str(name))
    if not isinstance(got, dict):
        return False
    ttl = int(ttl_minutes or 0)
    if ttl <= 0:
        return True
    now = time.time() if now is None else float(now)
    ts = float(got.get("ts") or 0)
    return (now - ts) < ttl * 60


def exhausted(rec: dict, *, max_audits: int = MAX_AUDITS) -> bool:
    """对账次数是否已经用完（用完就不许再买）.

    语义按用户口径：**第 max_audits 次对账之后不再买**。
    所以 ``audits_done >= max_audits`` 即停买。
    """
    if str(rec.get("state")) == "onhold":
        return True
    return audits_done(rec) >= max(1, int(max_audits))


# --------------------------------------------------------------------- 记账
def begin_round(key: str, hold: dict[str, int] | None,
                *, max_audits: int = MAX_AUDITS) -> dict:
    """本轮开始时记一次对账.

    ``hold`` 为空表示这次没读到持有量 → **不计数**（只累加 ``no_hold``），
    因为把"读失败"当成一次对账会让坏 OCR 把重试预算烧光。
    """
    data = load()
    rec = entry(data, key)
    hold = {str(k): int(v) for k, v in (hold or {}).items()}
    if hold:
        rec["audits"].append({"ts": time.time(), "hold": hold})
        if len(rec["audits"]) > _KEEP_AUDITS:
            rec["audits"] = rec["audits"][-_KEEP_AUDITS:]
        rec["no_hold"] = 0
        if rec["state"] in ("done", "parked"):
            rec["state"] = "open"      # 新一轮（新批次键）重新打开
    else:
        rec["no_hold"] = int(rec.get("no_hold") or 0) + 1
    rec["updated_at"] = time.time()
    save(purge(data))
    return rec


def undo_audit(key: str) -> None:
    """撤销最近一次对账计数（整批都是价格拦截时用）.

    那种轮次**一分钱都没花**，不该消耗对账预算——否则等价格回落的几轮就把
    3 次用光，价格真跌下来时反而不能买了。onhold 也一并解开。
    """
    data = load()
    rec = data.get(key)
    if not isinstance(rec, dict):
        return
    if rec.get("audits"):
        rec["audits"] = rec["audits"][:-1]
    if str(rec.get("state")) == "onhold":
        rec["state"] = "open"
        rec.pop("onhold_reason", None)
    rec["updated_at"] = time.time()
    save(purge(data))


def park(key: str, name: str, reason: str = "price_cap") -> None:
    """把某个物品记成"价格拦截"，后续轮次不再买它，也不占对账次数."""
    if not name:
        return
    data = load()
    rec = entry(data, key)
    rec.setdefault("parked", {})[str(name)] = {
        "reason": str(reason or "price_cap"), "ts": time.time(),
    }
    rec["updated_at"] = time.time()
    save(purge(data))


def mark_done(key: str) -> None:
    data = load()
    rec = entry(data, key)
    rec["state"] = "done"
    rec["updated_at"] = time.time()
    save(purge(data))


def mark_onhold(key: str, reason: str = "") -> None:
    data = load()
    rec = entry(data, key)
    rec["state"] = "onhold"
    if reason:
        rec["onhold_reason"] = str(reason)[:200]
    rec["updated_at"] = time.time()
    save(purge(data))


# ------------------------------------------------------- 放宽一次（价格拦截的出路）
def mark_relax(key: str, pct: int) -> None:
    """记「本批已经放宽过一次」——同一条卷宗不再放宽第二次."""
    data = load()
    rec = entry(data, key)
    rec["relax"] = {"pct": int(pct), "ts": time.time()}
    rec["updated_at"] = time.time()
    save(purge(data))


def mark_relax_failed(key: str, names: list[str] | None = None) -> None:
    """放宽之后仍然超限 → 下一轮就该转人工，不再试."""
    data = load()
    rec = entry(data, key)
    relax = dict(rec.get("relax") or {})
    relax["failed"] = True
    relax["failed_at"] = time.time()
    if names:
        relax["failed_names"] = [str(n) for n in names if n]
    rec["relax"] = relax
    rec["updated_at"] = time.time()
    save(purge(data))


def relax_of(rec: dict) -> dict:
    got = rec.get("relax") if isinstance(rec, dict) else None
    return dict(got) if isinstance(got, dict) else {}


def is_relaxed(rec: dict) -> bool:
    """本批是否已经用过那次放宽（不管成没成）."""
    return bool(relax_of(rec).get("ts"))


# --------------------------------------------------------------------- 判定
def decide(gaps: list[dict], rec: dict, *,
           max_audits: int = MAX_AUDITS,
           price_cap_no_retry: bool = True,
           relax_pct: int = RELAX_PCT,
           relax_onhold_minutes: int = RELAX_ONHOLD_MINUTES,
           park_ttl_minutes: int = 0,
           now: float | None = None) -> dict:
    """本次对账之后该干什么（纯函数）.

    ``gaps`` 是 ``_gap_with_holdings`` 的输出：``[{"name","qty"}, ...]``，
    已经按实读持有量算过差额（空列表 = 够了）。

    返回 ``{"action", "buy", "parked", "reason"}``，action 只有四种：

    * ``done``   —— 差额为空，直接去开工；
    * ``buy``    —— 还要买这些（已剔掉价格拦截项；``relax_pct>0`` 时表示放宽一次）；
    * ``parked`` —— 有差额但全部是价格拦截项，本轮不买、等回落；
    * ``onhold`` —— 不再买了，转人工：对账次数用完 / 放宽一次仍超限 / 等回落超时。
    """
    gaps = [g for g in (gaps or []) if str(g.get("name") or "")]
    if not gaps:
        return {"action": "done", "buy": [], "parked": [], "reason": "持有量已够"}
    # 先看次数：旧顺序把 parked 判在 exhausted 之前，导致"整批全被价格拦"的批次
    # 永远走 parked、max_audits 对它完全失效（2026-11-28 医疗箱卡 5 小时）。
    if exhausted(rec, max_audits=max_audits):
        why = str(rec.get("onhold_reason") or "").strip()
        return {"action": "onhold", "buy": [],
                "parked": [g["name"] for g in gaps
                           if is_parked(rec, g["name"], now=now,
                                        ttl_minutes=park_ttl_minutes)],
                "reason": why or f"已对账 {audits_done(rec)} 次，达到上限 {max_audits}，不再买"}
    parked = [g["name"] for g in gaps
              if is_parked(rec, g["name"], now=now, ttl_minutes=park_ttl_minutes)]
    buy = list(gaps)
    if price_cap_no_retry:
        buy = [g for g in buy
               if not is_parked(rec, g["name"], now=now, ttl_minutes=park_ttl_minutes)]
    if not buy:
        return _all_parked(gaps, parked, rec, relax_pct=relax_pct,
                           wait_minutes=relax_onhold_minutes, now=now)
    return {"action": "buy", "buy": buy, "parked": parked,
            "reason": f"第 {audits_done(rec)} 次对账后续买 {len(buy)} 项"}


def _all_parked(gaps: list[dict], parked: list[str], rec: dict, *,
                relax_pct: int, wait_minutes: int, now: float | None) -> dict:
    """差额全被价格拦：放宽一次 → 不行就转人工（不再无限等回落）."""
    now = time.time() if now is None else float(now)
    relax = relax_of(rec)
    names = "、".join(g["name"] for g in gaps)
    if relax.get("failed"):
        pct = relax.get("pct") or relax_pct
        return {"action": "onhold", "buy": [], "parked": parked,
                "reason": f"放宽 {pct}% 后仍超限（{names}），停运转人工"}
    if relax.get("ts"):
        waited = now - float(relax["ts"])
        if waited >= max(0, int(wait_minutes)) * 60:
            return {"action": "onhold", "buy": [], "parked": parked,
                    "reason": f"价格未回落，已等 {int(waited // 60)} 分钟（{names}），转人工"}
        return {"action": "parked", "buy": [], "parked": parked,
                "reason": "差额全是价格拦截项，本轮不买（放宽已在等回落）"}
    if int(relax_pct) > 0:
        # 放宽这一轮：把被 park 的项原样带回买列表，上限在决策层转换
        # （custom_exec 的决策层转换函数）里按 relax_pct 放大，
        # 只放大这一次，不写回 config。
        return {"action": "buy", "buy": list(gaps), "parked": parked,
                "relax_pct": int(relax_pct),
                "reason": f"差额全是价格拦截项 → 放宽 {int(relax_pct)}% 试买一次"}
    return {"action": "parked", "buy": [], "parked": parked,
            "reason": "差额全部是价格拦截项，本轮不买"}


def describe(rec: dict) -> str:
    """一行日志描述（不含时间戳，便于测试断言）."""
    a = audits_done(rec)
    p = list((rec.get("parked") or {}).keys())
    tail = f"，价格拦截 {'、'.join(p)}" if p else ""
    return f"对账 {a} 次，状态 {rec.get('state')}{tail}"


def cfg_of(cfg: dict | None) -> dict:
    """取 ``loop.batch_fsm`` 配置（缺省全关，保持旧行为）."""
    node = ((cfg or {}).get("loop") or {}).get("batch_fsm") or {}
    return {
        "enabled": bool(node.get("enabled", False)),
        "max_audits": int(node.get("max_audits", MAX_AUDITS) or MAX_AUDITS),
        "price_cap_no_retry": bool(node.get("price_cap_no_retry", True)),
        "verify_buy_records": bool(node.get("verify_buy_records", False)),
        "relax_pct": int(node.get("relax_pct", RELAX_PCT) or 0),
        "relax_onhold_minutes": int(node.get("relax_onhold_minutes",
                                           RELAX_ONHOLD_MINUTES) or 0),
        "park_ttl_minutes": int(node.get("park_ttl_minutes", 0) or 0),
    }


__all__ = [
    "MAX_AUDITS", "RELAX_PCT", "RELAX_ONHOLD_MINUTES", "load", "save", "purge",
    "entry", "audits_done", "is_parked", "exhausted", "begin_round", "undo_audit",
    "park", "mark_done", "mark_onhold", "mark_relax", "mark_relax_failed",
    "relax_of", "is_relaxed", "decide", "describe", "cfg_of",
]
