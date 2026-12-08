# -*- coding: utf-8 -*-
"""跨进程独占锁 + 提交幂等日志.

存在意义（2026-11-22 用户场景）：程序要能"关掉再开、开着被打断、崩溃后自愈"，
而游戏内的制造还在走。要做到这一点，必须先解决两个会直接亏钱的问题：

1. **两个进程同时点界面** —— GUI 的手动按钮、常驻循环、看护进程拉起的重启版，
   只要有两个在点同一个窗口，就是"抢焦点 → 点击落空 → 重复提交"。
   → :class:`OwnerLock`：``data/loop/owner.json`` 里的 owner + pid + 心跳，
   拿不到锁的一方只能只读等待。

2. **同一笔提交被重放** —— 进程在"点了上架但还没确认"时被杀，重启后如果不加
   判断地再点一次，就是重复挂单/重复买入。
   → :class:`CommitLog`：提交前先把"我要做什么"落盘（写前日志），重启时能区分
   "停在提交前"和"停在提交后"。

状态机::

    doing ──确认成功──> done        （同 key 不再执行）
      │
      ├──确认失败───> failed        （可以安全重试）
      │
      └──进程死了───> unknown       （提交结果不明，**禁止自动重放**，只等对账）

键（key）由调用方决定，惯例 ``动作:目标:数量:业务日期``：
"每天买一次"是不同 key（按日期），"重启后重放同一笔"是同一个 key（会被拦下）。
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .duty import _atomic_write, _read, pid_alive

# ------------------------------------------------------------------ 独占锁


@dataclass
class Holder:
    """锁的持有者."""

    owner: str = ""
    pid: int = 0
    since: float = 0.0
    updated_at: float = 0.0
    note: str = ""

    def to_dict(self) -> dict:
        return {"owner": self.owner, "pid": self.pid, "since": self.since,
                "updated_at": self.updated_at, "note": self.note}

    @classmethod
    def from_dict(cls, d: dict | None) -> "Holder":
        d = d or {}
        return cls(owner=str(d.get("owner") or ""), pid=int(d.get("pid") or 0),
                   since=float(d.get("since") or 0),
                   updated_at=float(d.get("updated_at") or 0),
                   note=str(d.get("note") or ""))

    @property
    def alive(self) -> bool:
        return pid_alive(self.pid)

    def describe(self) -> str:
        age = max(0.0, time.time() - self.updated_at)
        return (f"{self.owner or '?'} pid={self.pid} "
                f"最近心跳 {age:.0f}s 前{('（' + self.note + '）') if self.note else ''}")


class OwnerLock:
    """``data/loop/owner.json``：同一时刻只允许一个"会点界面"的进程.

    判活三条：pid 还活着、心跳没超 ttl、owner 名一致。任一条不满足即可抢占，
    并在 ``note`` 里留下"从谁手里接过来的"痕迹，便于事后追。
    """

    def __init__(self, root: str | Path | None = None) -> None:
        if root is None:
            root = Path(__file__).resolve().parents[2] / "data" / "loop"
        self.root = Path(root)
        self.path = self.root / "owner.json"

    # ------------------------------------------------------------ 读
    def holder(self) -> Holder | None:
        d = _read(self.path, None)
        if not isinstance(d, dict) or not d:
            return None
        h = Holder.from_dict(d)
        return h if h.owner else None

    def describe(self) -> str:
        h = self.holder()
        return h.describe() if h else "空闲"

    # ------------------------------------------------------------ 写
    def _write(self, owner: str, note: str = "") -> Holder:
        now = time.time()
        h = Holder(owner=owner, pid=os.getpid(), since=now,
                   updated_at=now, note=note)
        _atomic_write(self.path, h.to_dict())
        return h

    def acquire(self, owner: str, *, ttl: float = 90.0, wait: float = 0.0,
                note: str = "") -> tuple[bool, str]:
        """拿锁。返回 ``(是否拿到, 说明)``；拿不到时说明里带当前持有者.

        ``wait`` 秒内每 2 秒重试一次。**不做无限等待**——宁可能让调用方明确失败，
        也不要两个进程默默僵持。
        """
        deadline = time.time() + max(0.0, float(wait))
        while True:
            h = self.holder()
            now = time.time()
            if h is None:
                self._write(owner, note)
                return True, "acquired"
            if h.owner == owner and h.pid == os.getpid():
                self.beat(owner)
                return True, "reentrant"
            stale = (not h.alive) or (now - h.updated_at > ttl)
            if stale:
                why = "进程已退出" if not h.alive else f"心跳停了 {now - h.updated_at:.0f}s"
                self._write(owner, f"接管自 {h.owner} pid={h.pid}（{why}）{('；' + note) if note else ''}")
                return True, f"took_over_from:{h.owner}"
            if now >= deadline:
                return False, h.describe()
            time.sleep(min(2.0, max(0.2, deadline - now)))

    def beat(self, owner: str | None = None) -> None:
        """刷新心跳（只有持有者自己刷得动）."""
        h = self.holder()
        if h is None or h.pid != os.getpid():
            return
        if owner and h.owner != owner:
            return
        h.updated_at = time.time()
        _atomic_write(self.path, h.to_dict())

    def release(self) -> None:
        """释放（只清自己的，不误删别人刚接手的锁）."""
        h = self.holder()
        if h is not None and h.pid == os.getpid():
            try:
                self.path.unlink()
            except OSError:
                pass


# ------------------------------------------------------------------ 提交幂等


#: 提交账本的"短期防抖"有效期（秒）。2026-12-04 18:20 用户口径：
#: 使用场景是"即开即关、随时启停"，账本只该负责**点完按钮到界面刷新那几秒**
#: 的防重复；超过这个窗口还没结果，就必须以界面为准，不能再拦着不动。
#: 旧设计把它当长期记忆（永久 unknown + 人工清账），结果是任务线永久停摆。
DOING_TTL = 180.0


@dataclass
class Commit:
    op_id: str = ""
    action: str = ""
    key: str = ""
    state: str = "doing"          # doing / done / failed / unknown
    detail: dict = field(default_factory=dict)
    pid: int = 0
    created_at: float = 0.0
    updated_at: float = 0.0
    result: str = ""
    #: 这条记录的有效截止时刻（0=按 updated_at + DOING_TTL 推算）
    expires_at: float = 0.0

    def to_dict(self) -> dict:
        return {"op_id": self.op_id, "action": self.action, "key": self.key,
                "state": self.state, "detail": self.detail, "pid": self.pid,
                "created_at": self.created_at, "updated_at": self.updated_at,
                "result": self.result, "expires_at": self.expires_at}

    @classmethod
    def from_dict(cls, d: dict | None) -> "Commit":
        d = d or {}
        return cls(op_id=str(d.get("op_id") or ""), action=str(d.get("action") or ""),
                   key=str(d.get("key") or ""), state=str(d.get("state") or "doing"),
                   detail=dict(d.get("detail") or {}), pid=int(d.get("pid") or 0),
                   created_at=float(d.get("created_at") or 0),
                   updated_at=float(d.get("updated_at") or 0),
                   result=str(d.get("result") or ""),
                   expires_at=float(d.get("expires_at") or 0))


class CommitLog:
    """``data/loop/commit.json``：提交写前日志（幂等 + 断点识别）."""

    def __init__(self, root: str | Path | None = None,
                 ttl: float = DOING_TTL) -> None:
        if root is None:
            root = Path(__file__).resolve().parents[2] / "data" / "loop"
        self.root = Path(root)
        self.path = self.root / "commit.json"
        self.ttl = float(ttl)

    # ------------------------------------------------------------ 读写
    def load(self) -> list[Commit]:
        d = _read(self.path, {})
        raw = d.get("ops") if isinstance(d, dict) else None
        return [Commit.from_dict(x) for x in (raw or [])]

    def save(self, ops: list[Commit]) -> None:
        _atomic_write(self.path, {"ops": [c.to_dict() for c in ops]})

    # ------------------------------------------------------------ 键
    @staticmethod
    def key_of(action: str, **fields: Any) -> str:
        """稳定键：字段排序后取短哈希，人眼可读前缀保留动作名."""
        blob = json.dumps(fields, ensure_ascii=False, sort_keys=True, default=str)
        h = hashlib.sha1(blob.encode("utf-8")).hexdigest()[:10]
        return f"{action}:{h}"

    # ------------------------------------------------------------ 生命周期
    def expired(self, c: Commit, now: float | None = None) -> bool:
        """这条记录是否已过防抖窗口（过了就以界面为准，不再拦着）."""
        now = time.time() if now is None else now
        stamp = float(getattr(c, "expires_at", 0.0) or 0.0)
        if stamp <= 0:
            stamp = float(c.updated_at or c.created_at or 0.0) + self.ttl
        return now > stamp

    def begin(self, action: str, key: str,
              detail: dict | None = None) -> tuple[Commit | None, str]:
        """登记一次提交意图.

        返回 ``(op, reason)``：``op is None`` 表示**不要执行**，``reason`` 给出原因：

        * ``duplicate`` —— 同 key 已确认完成（幂等拦截）
        * ``unknown``   —— 同 key 上一次还在**防抖窗口内**没结果（几秒级，不是永久）
        * ``busy``      —— 另一个活着的进程正在提交同一笔

        2026-12-04 18:20 用户口径：账本只做"短期防抖"。超出 ``DOING_TTL`` 的
        未决记录一律按未完成放行，由调用方以界面为准重试。旧实现会对 unknown
        **永久**拒绝，于是任何一次"提交到一半进程没了"都会让该项永远不动，
        只能人工清账——与"即开即关、随时启停"的使用场景直接冲突。
        """
        ops = self.load()
        now = time.time()
        for c in ops:
            if c.key != key:
                continue
            if c.state == "done":
                return None, "duplicate"
            if c.state in ("unknown", "doing"):
                if self.expired(c, now):
                    c.state = "failed"
                    c.updated_at = now
                    c.result = (c.result or "超时未确认") + "｜已过防抖窗口，按未完成处理"
                    self.save(ops)
                    continue          # 放行，继续往下（可能新建一条）
                if c.state == "unknown":
                    return None, "unknown"
                if c.pid == os.getpid():
                    # 本进程内的重入：把旧记录判为不明，避免同一笔被计两次
                    c.state, c.updated_at = "unknown", now
                    self.save(ops)
                    return None, "unknown"
                if pid_alive(c.pid):
                    return None, "busy"
                c.state, c.updated_at = "unknown", now      # 死进程留下的 doing
                self.save(ops)
                return None, "unknown"
            # failed → 允许重试，继续往下找
        op = Commit(op_id=f"op{int(now * 1000)}", action=action, key=key,
                    state="doing", detail=dict(detail or {}), pid=os.getpid(),
                    created_at=now, updated_at=now, expires_at=now + self.ttl)
        ops.append(op)
        self.save(ops)
        return op, "begun"

    def finish(self, op_id: str, state: str, result: str = "") -> Commit | None:
        """收尾。``state`` 只能给 done / failed / unknown."""
        if state not in ("done", "failed", "unknown"):
            raise ValueError(f"非法提交状态：{state}")
        ops = self.load()
        for c in ops:
            if c.op_id == op_id:
                c.state, c.result, c.updated_at = state, result, time.time()
                self.save(ops)
                return c
        return None

    def resolve(self, op_id: str, state: str = "done", note: str = "") -> Commit | None:
        """对账确认后清账（把 unknown 变成 done/failed）."""
        return self.finish(op_id, state, note or "reconcile")

    # ------------------------------------------------------------ 查询
    def get(self, key: str) -> Commit | None:
        for c in reversed(self.load()):
            if c.key == key:
                return c
        return None

    def unknown(self) -> list[Commit]:
        """仍在**防抖窗口内**的未决提交.

        过了窗口的记录不再返回——它们已经不能拦任何事（begin 会放行），
        继续报出来只会让日志和界面显示"永远有一笔不明"。
        """
        now = time.time()
        return [c for c in self.load()
                if c.state == "unknown" and not self.expired(c, now)]

    def doing(self) -> list[Commit]:
        return [c for c in self.load() if c.state == "doing"]

    def migrate_stale(self) -> list[Commit]:
        """启动时调用：收敛"上个进程留下的 doing"，**不再制造永久欠账**.

        两个分支，按防抖窗口分：
        * 还在窗口内 → ``unknown``（本进程也不该立刻重放，等界面刷新）
        * 已过窗口   → ``failed``（结果以界面为准，允许本进程重试）

        返回被改写的条目，调用方据此打日志。
        """
        ops = self.load()
        moved: list[Commit] = []
        now = time.time()
        for c in ops:
            if c.state != "doing":
                continue
            if c.pid == os.getpid() or pid_alive(c.pid):
                continue
            stale = self.expired(c, now)
            c.state = "failed" if stale else "unknown"
            c.updated_at = now
            if stale:
                c.result = ((c.result or "进程退出时未确认")
                            + "｜已过防抖窗口，按未完成处理")
            moved.append(c)
        if moved:
            self.save(ops)
        return moved

    def prune(self, keep_seconds: float = 7 * 86400,
              now: float | None = None) -> None:
        """只留 7 天，且不动 unknown（那是待对账的账，不能删）."""
        now = time.time() if now is None else now
        cut = now - keep_seconds
        ops = [c for c in self.load()
               if c.state == "unknown" or float(c.created_at or 0) >= cut]
        self.save(ops)


def main(argv: list[str] | None = None) -> int:
    """命令行看一眼锁与提交日志（只读，不动游戏）."""
    lock, log = OwnerLock(), CommitLog()
    print(json.dumps({
        "owner": lock.describe(),
        "unknown_commits": [c.to_dict() for c in log.unknown()],
        "doing_commits": [c.to_dict() for c in log.doing()],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
