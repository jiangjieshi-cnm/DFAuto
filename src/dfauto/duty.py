# -*- coding: utf-8 -*-
"""跨进程事务层：排程表 + 账本 + 运行状态.

存在意义（用户 2026-11-22 场景）：程序会被 F12 停、被关窗、被重启电脑打断，
而游戏内的制造还在走。所以"要做什么"必须落在磁盘上，进程只是执行器。

三份文件（都在 ``data/loop/``）：

* ``schedule.json``：待办时刻表 ``{at, action, params, state}``。
  进程退出不影响它；下次启动先补做 ``at`` 已过但没做的条目。
* ``ledger.json``：在制批次、挂单、材料、收支。用于重算缺口和对账。
* ``status.json``：pid / 阶段 / 是否干净退出。**判断上次是不是被打断**靠它。

一致性策略：所有写入都是 ``temp + os.replace`` 原子替换；读取失败一律退回
默认值而不是抛异常（宁可少一条账，不能让程序起不来）。
"""
from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

NEG_INF = float("-inf")


def _atomic_write(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _read(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def pid_alive(pid: int) -> bool:
    """跨平台判断进程是否还活着（只读，不发送任何信号）."""
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            handle = k32.OpenProcess(0x00100000, False, int(pid))  # SYNCHRONIZE
            if not handle:
                return False
            try:
                # WAIT_TIMEOUT=258 表示还活着；WAIT_OBJECT_0=0 表示已退出
                return k32.WaitForSingleObject(handle, 0) == 258
            finally:
                k32.CloseHandle(handle)
        except Exception:  # noqa: BLE001
            return False
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


@dataclass
class Ledger:
    """账本：在制 / 挂单 / 材料 / 收支.

    ``materials`` 只是"推演值"：买入 +、开工 −、领取 +。它一定会漂，所以每轮
    还要抽检一个设施材料面板纠偏（见 reconcile）。
    """

    crafts: list[dict] = field(default_factory=list)
    listings: list[dict] = field(default_factory=list)
    materials: dict[str, int] = field(default_factory=dict)
    spend: list[dict] = field(default_factory=list)
    income: list[dict] = field(default_factory=list)
    balance: int | None = None

    # ---------------------------------------------------------------- 序列化
    def to_dict(self) -> dict:
        return {
            "crafts": self.crafts, "listings": self.listings,
            "materials": self.materials, "spend": self.spend,
            "income": self.income, "balance": self.balance,
        }

    @classmethod
    def from_dict(cls, d: dict | None) -> "Ledger":
        d = d or {}
        return cls(
            crafts=list(d.get("crafts") or []),
            listings=list(d.get("listings") or []),
            materials={str(k): int(v) for k, v in (d.get("materials") or {}).items()},
            spend=list(d.get("spend") or []),
            income=list(d.get("income") or []),
            balance=d.get("balance"),
        )

    # ---------------------------------------------------------------- 制造
    def _next_id(self, prefix: str, now: float, bucket: list[dict]) -> str:
        """生成批内唯一 id.

        只用毫秒时间戳会撞号：对账一次 adopt 三个设施时都在同一毫秒内，
        三条记录 id 相同 → ``craft_finished`` 永远只关掉第一条，后两条
        一直 "working"，排程就会反复去领同一批。加序号兜住。
        """
        base = f"{prefix}{int(now * 1000)}"
        used = {str(x.get("id") or "") for x in bucket}
        if base not in used:
            return base
        n = 1
        while f"{base}-{n}" in used:
            n += 1
        return f"{base}-{n}"

    def craft_started(self, *, facility: str, output: str, qty: int,
                      seconds: int, now: float | None = None) -> dict:
        now = time.time() if now is None else now
        rec = {
            "id": self._next_id("c", now, self.crafts),
            "facility": facility, "output": output,
            "qty": int(qty), "started_at": now, "finish_at": now + int(seconds),
            "state": "working",
        }
        self.crafts.append(rec)
        return rec

    def craft_finished(self, craft_id: str) -> dict | None:
        for c in self.crafts:
            if c.get("id") == craft_id:
                c["state"] = "done"
                return c
        return None

    def claimable(self, now: float | None = None) -> list[dict]:
        now = time.time() if now is None else now
        return [c for c in self.crafts
                if c.get("state") == "working" and float(c.get("finish_at") or 0) <= now]

    def working(self) -> list[dict]:
        return [c for c in self.crafts if c.get("state") == "working"]

    # ---------------------------------------------------------------- 挂单
    def listing_added(self, *, name: str, qty: int, price: int,
                      expires_at: float | None = None,
                      now: float | None = None) -> dict:
        now = time.time() if now is None else now
        rec = {"id": self._next_id("l", now, self.listings),
               "name": name, "qty": int(qty),
               "price": int(price), "listed_at": now,
               "expires_at": expires_at, "state": "listed",
               # misses：对账时"当前页没看到这个挂单卡片"的连续次数。
               # 连续两次看不到才按已成交/已到期关闭（见 reconcile._reconcile_market）：
               # 单次看不到可能只是排在下面，不能据此把挂单判死。
               "misses": 0}
        self.listings.append(rec)
        return rec

    def listing_closed(self, listing_id: str, *, sold: bool) -> dict | None:
        for it in self.listings:
            if it.get("id") == listing_id:
                it["state"] = "sold" if sold else "closed"
                it["closed_at"] = time.time()
                return it
        return None

    def open_listings(self) -> list[dict]:
        return [it for it in self.listings if it.get("state") == "listed"]

    # ---------------------------------------------------------------- 钱与料
    def add_spend(self, amount: int, what: str, now: float | None = None) -> None:
        if amount <= 0:
            return
        self.spend.append({"ts": time.time() if now is None else now,
                           "amount": int(amount), "what": what})

    def add_income(self, amount: int, what: str, now: float | None = None) -> None:
        if amount <= 0:
            return
        self.income.append({"ts": time.time() if now is None else now,
                            "amount": int(amount), "what": what})

    def spend_within(self, seconds: float, now: float | None = None) -> int:
        now = time.time() if now is None else now
        return sum(int(r.get("amount") or 0) for r in self.spend
                   if now - float(r.get("ts") or 0) <= seconds)

    def income_within(self, seconds: float, now: float | None = None) -> int:
        now = time.time() if now is None else now
        return sum(int(r.get("amount") or 0) for r in self.income
                   if now - float(r.get("ts") or 0) <= seconds)

    def material(self, name: str) -> int:
        return int(self.materials.get(name) or 0)

    def adjust_material(self, name: str, delta: int) -> int:
        cur = self.material(name) + int(delta)
        self.materials[name] = max(0, cur)
        return self.materials[name]

    def prune(self, keep_seconds: float = 7 * 86400, now: float | None = None) -> None:
        """砍掉过期流水，避免文件无限长（账本只留 7 天明细）."""
        now = time.time() if now is None else now
        cut = now - keep_seconds
        self.spend = [r for r in self.spend if float(r.get("ts") or 0) >= cut]
        self.income = [r for r in self.income if float(r.get("ts") or 0) >= cut]
        self.crafts = [c for c in self.crafts
                       if c.get("state") == "working" or float(c.get("started_at") or 0) >= cut]
        self.listings = [it for it in self.listings
                         if it.get("state") == "listed"
                         or float(it.get("listed_at") or 0) >= cut]


@dataclass
class Schedule:
    """待办时刻表：``at`` 是计划执行时刻（epoch 秒）."""

    items: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"items": self.items}

    @classmethod
    def from_dict(cls, d: dict | None) -> "Schedule":
        return cls(items=list((d or {}).get("items") or []))

    def add(self, at: float, action: str, params: dict | None = None, *,
            dedupe: bool = True, note: str = "") -> dict | None:
        """加一条待办。``dedupe`` 时，同 action+params 的未完成条目不会重复加."""
        params = dict(params or {})
        if dedupe:
            for it in self.items:
                if (it.get("state") == "pending" and it.get("action") == action
                        and (it.get("params") or {}) == params):
                    return None
        # id 带序号：同一微秒内连加多条时（批量排程/测试）纯时间戳会撞号
        rec = {"id": f"s{int(time.time() * 1000000)}_{len(self.items)}",
               "at": float(at), "action": action, "params": params,
               "state": "pending", "created_at": time.time(), "note": note}
        self.items.append(rec)
        return rec

    def pending(self) -> list[dict]:
        return sorted([it for it in self.items if it.get("state") == "pending"],
                      key=lambda x: float(x.get("at") or 0))

    def due(self, now: float | None = None, *, grace: float = 0.0) -> list[dict]:
        now = time.time() if now is None else now
        return [it for it in self.pending() if float(it.get("at") or 0) <= now + grace]

    def next_at(self, now: float | None = None) -> float | None:
        now = time.time() if now is None else now
        fut = [float(it.get("at") or 0) for it in self.pending()
               if float(it.get("at") or 0) >= now]
        return min(fut) if fut else None

    def mark(self, item_id: str, state: str) -> bool:
        for it in self.items:
            if it.get("id") == item_id:
                it["state"] = state
                it["done_at"] = time.time()
                return True
        return False

    def drop_done(self, older_than: float = 3 * 86400,
                  now: float | None = None) -> None:
        now = time.time() if now is None else now
        self.items = [it for it in self.items
                      if it.get("state") == "pending"
                      or float(it.get("done_at") or 0) >= now - older_than]


@dataclass
class Status:
    """运行状态：判断"上次是被打断的还是干净退出的"."""

    pid: int = 0
    started_at: float = 0.0
    updated_at: float = 0.0
    phase: str = ""
    clean: bool = True
    stop_reason: str = ""

    def to_dict(self) -> dict:
        return {"pid": self.pid, "started_at": self.started_at,
                "updated_at": self.updated_at, "phase": self.phase,
                "clean": self.clean, "stop_reason": self.stop_reason}

    @classmethod
    def from_dict(cls, d: dict | None) -> "Status":
        d = d or {}
        return cls(pid=int(d.get("pid") or 0),
                   started_at=float(d.get("started_at") or 0),
                   updated_at=float(d.get("updated_at") or 0),
                   phase=str(d.get("phase") or ""),
                   clean=bool(d.get("clean", True)),
                   stop_reason=str(d.get("stop_reason") or ""))


class LoopStore:
    """三份文件的读写入口（原子写、容错读）."""

    def __init__(self, root: str | Path | None = None) -> None:
        if root is None:
            root = Path(__file__).resolve().parents[2] / "data" / "loop"
        self.root = Path(root)

    # ---------------------------------------------------------------- 路径
    @property
    def ledger_path(self) -> Path:
        return self.root / "ledger.json"

    @property
    def schedule_path(self) -> Path:
        return self.root / "schedule.json"

    @property
    def status_path(self) -> Path:
        return self.root / "status.json"

    # ---------------------------------------------------------------- 读写
    def load_ledger(self) -> Ledger:
        return Ledger.from_dict(_read(self.ledger_path, {}))

    def save_ledger(self, ledger: Ledger) -> None:
        _atomic_write(self.ledger_path, ledger.to_dict())

    def load_schedule(self) -> Schedule:
        return Schedule.from_dict(_read(self.schedule_path, {}))

    def save_schedule(self, schedule: Schedule) -> None:
        _atomic_write(self.schedule_path, schedule.to_dict())

    def load_status(self) -> Status:
        return Status.from_dict(_read(self.status_path, {}))

    def save_status(self, status: Status) -> None:
        _atomic_write(self.status_path, status.to_dict())

    # ---------------------------------------------------------------- 生命周期
    def begin(self, phase: str = "start") -> Status:
        now = time.time()
        st = Status(pid=os.getpid(), started_at=now, updated_at=now,
                    phase=phase, clean=False)
        self.save_status(st)
        return st

    def beat(self, phase: str | None = None) -> None:
        st = self.load_status()
        st.pid = os.getpid()
        st.updated_at = time.time()
        if phase:
            st.phase = phase
        st.clean = False
        self.save_status(st)

    def end(self, reason: str = "manual") -> None:
        st = self.load_status()
        st.updated_at = time.time()
        st.clean = True
        st.stop_reason = reason
        self.save_status(st)

    def interrupted(self) -> bool:
        """上次是否非正常结束（F12、关窗、重启电脑、崩溃）."""
        st = self.load_status()
        if st.clean:
            return False
        return not pid_alive(st.pid)

    def resume_summary(self, now: float | None = None) -> dict:
        """启动时的"我走之前留下了什么"：给对账用，不直接做动作."""
        now = time.time() if now is None else now
        ledger, sched = self.load_ledger(), self.load_schedule()
        overdue = [it for it in sched.pending() if float(it.get("at") or 0) <= now]
        return {
            "interrupted": self.interrupted(),
            "last_phase": self.load_status().phase,
            "overdue_actions": overdue,
            "working_crafts": ledger.working(),
            "claimable": ledger.claimable(now),
            "open_listings": ledger.open_listings(),
            "spend_1h": ledger.spend_within(3600, now),
            "spend_24h": ledger.spend_within(86400, now),
            "next_at": sched.next_at(now),
        }


def main(argv: list[str] | None = None) -> int:
    """命令行看一眼当前排程/账本（只读，不动游戏）."""
    store = LoopStore()
    summary = store.resume_summary()
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
