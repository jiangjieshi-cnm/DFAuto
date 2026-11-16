# -*- coding: utf-8 -*-
"""文件总线客户端（从 tools/live_cli.py 迁入；行为与旧实现保持一致）。

用途：把"写命令 → 轮询结果"的总线职责从 tools/ 收口到 src/，消除 `src → tools` 的反向依赖。

阶段 1 / M1 约束：
  * 协议格式不变：commands.jsonl / results.jsonl / agent_state.json；
  * 索引与轮询逻辑逐行保持（包括：每次轮询全量读取 results、`seen` 占位、
    20s 无更新 + agent 不在线 → 报"代理未运行"）；
  * 只增加测试接缝（clock/sleep/proc_alive 可注入，默认值等价于原实现），
    性能优化（增量读/长连接）留到阶段 3.5。

对外兼容：
  send(cmd, args, timeout=90.0) -> dict
  next_id() / _next_id() -> int
  agent_alive() / _agent_alive() -> bool
  BUS / CMDS / RESULTS / STATE 常量
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

__all__ = [
    "BusPaths", "BusClient", "send", "next_id", "agent_alive",
    "BUS", "CMDS", "RESULTS", "STATE",
]

# src/dfauto/controller/bus.py -> parents: [0]=controller, [1]=dfauto, [2]=src, [3]=项目根
DEFAULT_ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class BusPaths:
    """总线文件路径集合（可指向任意根目录，便于离线测试）."""

    bus: Path

    @classmethod
    def under(cls, root: Path | str) -> "BusPaths":
        return cls(Path(root) / "_shots" / "live_bus")

    @property
    def commands(self) -> Path:
        return self.bus / "commands.jsonl"

    @property
    def results(self) -> Path:
        return self.bus / "results.jsonl"

    @property
    def state(self) -> Path:
        return self.bus / "agent_state.json"


class BusClient:
    """总线客户端。默认指向项目 `_shots/live_bus`，与旧 live_cli 一致。"""

    def __init__(
        self,
        paths: BusPaths | None = None,
        *,
        poll_interval: float = 0.1,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
        proc_alive: Callable[[int], bool] | None = None,
    ) -> None:
        self.paths = paths or BusPaths.under(DEFAULT_ROOT)
        self.poll_interval = poll_interval
        self._clock = clock
        self._sleep = sleep
        self._proc_alive = proc_alive

    # ---------------------------------------------------------------- 兼容属性
    @property
    def bus_dir(self) -> Path:
        return self.paths.bus

    @property
    def commands(self) -> Path:
        return self.paths.commands

    @property
    def results(self) -> Path:
        return self.paths.results

    @property
    def state(self) -> Path:
        return self.paths.state

    # ---------------------------------------------------------------- 基础查询
    def next_id(self) -> int:
        """下一条命令 id：读取 commands.jsonl 现有最大 id + 1（空/损坏则 1）。"""
        cmds = self.commands
        if not cmds.exists():
            return 1
        ids: list[int] = []
        for raw in cmds.read_text(encoding="utf-8").splitlines():
            try:
                ids.append(int(json.loads(raw)["id"]))
            except Exception:  # noqa: BLE001  损坏行忽略（与旧实现一致）
                pass
        return (max(ids) + 1) if ids else 1

    def _pid_alive(self, pid: int) -> bool:
        if self._proc_alive is not None:
            return bool(self._proc_alive(pid))
        try:
            import ctypes

            handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                return False
            try:
                # OpenProcess can still succeed for a terminated process whose
                # kernel object is retained (e.g. a stale agent PID or a Popen
                # handle). GetExitCodeProcess distinguishes a live process
                # (STILL_ACTIVE=259) from a terminated one.
                from ctypes import wintypes

                exit_code = wintypes.DWORD()
                if not ctypes.windll.kernel32.GetExitCodeProcess(
                        handle, ctypes.byref(exit_code)):
                    return False
                return int(exit_code.value) == 259  # STILL_ACTIVE
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:  # noqa: BLE001  非 Windows / 权限不足
            return False

    def read_state(self) -> dict:
        """读取 agent_state.json（**只读文件，不发送命令**）；缺失/损坏返回 {}。"""
        st = self.state
        if not st.exists():
            return {}
        try:
            data = json.loads(st.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {}
        return data if isinstance(data, dict) else {}

    def state_age(self) -> float | None:
        """agent_state.json 距上次写入的秒数（只读）；文件不存在返回 None。"""
        st = self.state
        if not st.exists():
            return None
        try:
            return self._clock() - st.stat().st_mtime
        except OSError:
            return None

    def agent_alive(self) -> bool:
        """agent_state.json 声明 alive 且 pid 进程存在。"""
        data = self.read_state()
        if not data.get("alive"):
            return False
        try:
            pid = int(data.get("pid") or 0)
        except (TypeError, ValueError):
            return False
        return self._pid_alive(pid) if pid else False

    # ---------------------------------------------------------------- 发送命令
    def send(self, cmd: str, args: dict, timeout: float = 90.0) -> dict:
        """写入一条命令并等待 agent 返回结果（行为与旧 live_cli.send 一致）。"""
        paths = self.paths
        paths.bus.mkdir(parents=True, exist_ok=True)
        paths.commands.touch(exist_ok=True)
        paths.results.touch(exist_ok=True)
        rid = self.next_id()
        rec = {"id": rid, "ts": self._clock(), "cmd": cmd, "args": args}
        with open(paths.commands, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

        deadline = self._clock() + timeout
        seen = 0  # 与旧实现一致占位；增量读优化留到阶段 3.5
        while self._clock() < deadline:
            try:
                lines = paths.results.read_text(encoding="utf-8").splitlines()
            except Exception:  # noqa: BLE001
                lines = []
            for i, raw in enumerate(lines):
                if i < seen:
                    continue
                try:
                    res = json.loads(raw)
                except Exception:  # noqa: BLE001
                    continue
                if int(res.get("id", -1)) == rid:
                    return res
            te = paths.results.stat().st_mtime if paths.results.exists() else 0
            if self._clock() - te > 20 and not self.agent_alive():
                return {"ok": False, "error": "代理未运行（先启动提权代理 live_agent.py）"}
            self._sleep(self.poll_interval)
        return {"ok": False, "error": "等待代理结果超时"}


# ---------------------------------------------------------------- 默认实例（模块级函数）
_DEFAULT = BusClient()
BUS: Path = _DEFAULT.bus_dir
CMDS: Path = _DEFAULT.commands
RESULTS: Path = _DEFAULT.results
STATE: Path = _DEFAULT.state


def send(cmd: str, args: dict, timeout: float = 90.0) -> dict:
    return _DEFAULT.send(cmd, args, timeout=timeout)


def next_id() -> int:
    return _DEFAULT.next_id()


def agent_alive() -> bool:
    return _DEFAULT.agent_alive()


# 与旧 tools/live_cli.py 私有名兼容
_next_id = next_id
_agent_alive = agent_alive
