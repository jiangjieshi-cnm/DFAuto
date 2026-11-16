"""BusClient.agent_alive dead-process regression (AGENT-01).

Windows keeps a process handle/object briefly after exit; OpenProcess can still
succeed for the stale PID. agent_alive must inspect the exit code, not merely
whether OpenProcess returned a handle.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.controller.bus import BusClient, BusPaths  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))


def main() -> int:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        c = BusClient(BusPaths.under(Path(td)))
        c.state.parent.mkdir(parents=True, exist_ok=True)
        # A Popen object retains the process object after exit; this reproduces
        # the stale-PID false positive without relying on a particular machine.
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        c.state.write_text(json.dumps({"alive": True, "pid": p.pid}), encoding="utf-8")
        check("已退出 PID 的 agent_alive=False", c.agent_alive() is False,
              f"pid={p.pid}, poll={p.poll()}")
        c.state.write_text(json.dumps({"alive": True, "pid": os.getpid()}), encoding="utf-8")
        check("当前存活的 agent_alive=True", c.agent_alive() is True)
        c.state.write_text(json.dumps({"alive": False, "pid": os.getpid()}), encoding="utf-8")
        check("alive=false 仍为 False", c.agent_alive() is False)
    failed = [c for c in CHECKS if not c[1]]
    print(f"[test_bus_agent_health] {len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
