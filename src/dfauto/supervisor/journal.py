"""阶段 5A：基础 JSONL 事件记录（显式非安全持久化）。

**重要边界**：本模块只做 append + ``flush()``，用于 5A 的事件可回放与验收：
* 不保证 fsync/掉电安全；
* 没有 CRC/hash chain/快照/崩溃恢复/跨重启幂等；
* 这些是 5B 的内容，5A 报告不得宣称已具备。

设计保持为串行单写者（线程锁内 append），文件格式为一行一个 Event JSON。
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Iterator

from .events import SCHEMA_VERSION, Event, EventValidationError, new_event_id

__all__ = ["JournalError", "EventJournal", "NullJournal"]


class JournalError(RuntimeError):
    """事件记录写入/读取失败。"""


class EventJournal:
    """基础 JSONL 事件日志（5A）。"""

    def __init__(
        self,
        path: str | Path,
        run_id: str,
        *,
        mode: str = "dry_run",
        clock=time.time,
        id_factory=new_event_id,
    ) -> None:
        if not run_id:
            raise JournalError("run_id 不能为空")
        self.path = Path(path)
        self.run_id = run_id
        self.mode = mode
        self._clock = clock
        self._id_factory = id_factory
        self._lock = threading.RLock()
        self._seq = 0
        self._events: list[Event] = []
        self._fp = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._fp = self.path.open("a", encoding="utf-8")
        except OSError as exc:
            raise JournalError(f"无法打开事件文件 {self.path}: {exc}") from exc

    # ------------------------------------------------------------------ 写入
    def append(self, event_type: str, *, module: str, **kwargs: Any) -> Event:
        with self._lock:
            if self._fp is None:
                raise JournalError("事件日志已关闭")
            self._seq += 1
            ev = Event.create(
                seq=self._seq,
                run_id=self.run_id,
                event_type=event_type,
                module=module,
                event_id=self._id_factory(),
                timestamp_epoch=self._clock(),
                mode=kwargs.pop("mode", self.mode),
                **kwargs,
            )
            line = json.dumps(ev.to_dict(), ensure_ascii=False, sort_keys=True)
            try:
                self._fp.write(line + "\n")
                self._fp.flush()
            except OSError as exc:
                raise JournalError(f"事件写入失败: {exc}") from exc
            self._events.append(ev)
            return ev

    # ------------------------------------------------------------------ 读取
    @property
    def seq(self) -> int:
        return self._seq

    @property
    def events(self) -> list[Event]:
        with self._lock:
            return list(self._events)

    def replay(self) -> list[Event]:
        """从文件重读事件（基础回放；不做崩溃恢复/去重保证）。"""
        out: list[Event] = []
        if not self.path.exists():
            return out
        try:
            with self.path.open("r", encoding="utf-8") as fh:
                for lineno, line in enumerate(fh, start=1):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        out.append(Event.from_dict(json.loads(line)))
                    except (json.JSONDecodeError, EventValidationError) as exc:
                        raise JournalError(
                            f"事件文件第 {lineno} 行非法: {exc}") from exc
        except OSError as exc:
            raise JournalError(f"事件文件读取失败: {exc}") from exc
        return out

    def close(self) -> None:
        with self._lock:
            if self._fp is not None:
                try:
                    self._fp.close()
                finally:
                    self._fp = None

    def __iter__(self) -> Iterator[Event]:
        return iter(self.events)

    def __enter__(self) -> "EventJournal":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


class NullJournal:
    """无落盘 journal（仅用于纯模型/状态机测试，不提供文件证据）。"""

    def __init__(self, run_id: str = "run_null", mode: str = "dry_run") -> None:
        self.run_id = run_id
        self.mode = mode
        self._seq = 0
        self._events: list[Event] = []

    def append(self, event_type: str, *, module: str, **kwargs: Any) -> Event:
        self._seq += 1
        ev = Event.create(seq=self._seq, run_id=self.run_id,
                          event_type=event_type, module=module,
                          mode=kwargs.pop("mode", self.mode), **kwargs)
        self._events.append(ev)
        return ev

    @property
    def seq(self) -> int:
        return self._seq

    @property
    def events(self) -> list[Event]:
        return list(self._events)

    def replay(self) -> list[Event]:
        return self.events

    def close(self) -> None:
        return None
