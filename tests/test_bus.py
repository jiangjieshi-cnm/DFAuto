"""文件总线客户端离线单测（阶段 1 / M1）.

覆盖：路径解析、序号单调、损坏行容错、结果匹配、超时、agent 未运行检测、
旧 tools/live_cli 公共接口兼容（同对象），全部基于临时目录，不触碰真实总线/游戏。

用法: python tests/test_bus.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from dfauto.controller import bus as bus_mod  # noqa: E402
from dfauto.controller.bus import BusClient, BusPaths  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if (detail and not ok) else ""))


def _write(path: Path, lines: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for rec in lines:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _start_responder(client: BusClient, result: dict, *, wait_cmd: str | None = None) -> threading.Thread:
    """后台线程：等待命令出现后把结果追加到 results.jsonl."""

    def run() -> None:
        deadline = time.time() + 5.0
        while time.time() < deadline:
            try:
                if client.commands.exists():
                    lines = [json.loads(x) for x in client.commands.read_text(encoding="utf-8").splitlines() if x.strip()]
                    if lines and (wait_cmd is None or lines[-1].get("cmd") == wait_cmd):
                        rec = dict(result)
                        rec.setdefault("id", lines[-1]["id"])
                        with open(client.results, "a", encoding="utf-8") as f:
                            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                        return
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.02)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def test_paths(tmp: Path) -> None:
    p = BusPaths.under(tmp)
    check("BusPaths.under 目录结构", p.bus == tmp / "_shots" / "live_bus", str(p.bus))
    check("BusPaths 文件路径", p.commands.name == "commands.jsonl" and p.results.name == "results.jsonl"
          and p.state.name == "agent_state.json")


def test_next_id(tmp: Path) -> None:
    c = BusClient(BusPaths.under(tmp))
    check("next_id 空目录返回 1", c.next_id() == 1)
    _write(c.commands, [{"id": 1, "cmd": "a"}, {"id": 3, "cmd": "b"}])
    check("next_id 取最大 id+1", c.next_id() == 4, str(c.next_id()))
    _write(c.commands, [{"id": 2}, {"cmd": "no-id"}, "{bad json", {"id": "7"}])
    check("next_id 损坏行/缺 id 容错", c.next_id() == 8, str(c.next_id()))


def test_roundtrip(tmp: Path) -> None:
    c = BusClient(BusPaths.under(tmp), poll_interval=0.02)
    _start_responder(c, {"ok": True, "value": 42}, wait_cmd="status")
    res = c.send("status", {"tag": "t1"}, timeout=5.0)
    check("send 结果匹配", res.get("ok") is True and res.get("value") == 42, str(res))
    lines = [json.loads(x) for x in c.commands.read_text(encoding="utf-8").splitlines()]
    rec = lines[-1]
    check("send 命令记录字段", rec.get("cmd") == "status" and rec.get("args") == {"tag": "t1"}
          and isinstance(rec.get("id"), int) and isinstance(rec.get("ts"), float), str(rec))
    check("send 结果带同一 id", int(res.get("id", -1)) == rec["id"], f"{res.get('id')} vs {rec['id']}")


def test_timeout(tmp: Path) -> None:
    c = BusClient(BusPaths.under(tmp), poll_interval=0.02)
    t0 = time.time()
    res = c.send("status", {}, timeout=0.25)
    dt = time.time() - t0
    check("send 超时返回 ok=False", res.get("ok") is False and "超时" in str(res.get("error")), str(res))
    check("send 超时遵守 timeout", dt < 2.0, f"{dt:.2f}s")


def test_agent_not_running(tmp: Path) -> None:
    c = BusClient(BusPaths.under(tmp), poll_interval=0.0, clock=lambda: time.time() + 30,
                  sleep=lambda _s: None)
    res = c.send("status", {}, timeout=3.0)
    check("send agent 未运行检测", res.get("ok") is False and "代理未运行" in str(res.get("error")), str(res))


def test_agent_alive(tmp: Path) -> None:
    c = BusClient(BusPaths.under(tmp))
    check("agent_alive 无状态文件=False", c.agent_alive() is False)
    _write(c.state, [{"alive": True, "pid": os.getpid()}])
    check("agent_alive 本进程=True", c.agent_alive() is True, str(c.state))
    _write(c.state, [{"alive": False, "pid": os.getpid()}])
    check("agent_alive alive=False", c.agent_alive() is False)
    _write(c.state, [{"alive": True, "pid": 999999}])
    check("agent_alive 进程不存在=False", c.agent_alive() is False)
    c.state.write_text("{bad json", encoding="utf-8")
    check("agent_alive 损坏 json=False", c.agent_alive() is False)


def test_isolation(tmp: Path) -> None:
    a = BusClient(BusPaths.under(tmp / "a"))
    b = BusClient(BusPaths.under(tmp / "b"))
    _write(a.commands, [{"id": 10}])
    check("不同总线目录互不影响", a.next_id() == 11 and b.next_id() == 1)


def test_legacy_compat() -> None:
    import live_cli  # noqa: E402  tools/live_cli.py 薄壳

    check("live_cli.send 即 controller.bus.send", live_cli.send is bus_mod.send)
    check("live_cli._next_id 即 controller.bus.next_id", live_cli._next_id is bus_mod.next_id)
    check("live_cli._agent_alive 即 controller.bus.agent_alive", live_cli._agent_alive is bus_mod.agent_alive)
    check("live_cli 总线常量兼容", live_cli.BUS == bus_mod.BUS and live_cli.CMDS == bus_mod.CMDS
          and live_cli.RESULTS == bus_mod.RESULTS)
    check("live_cli 保留 CLI main", callable(live_cli.main) and callable(live_cli._print_res))


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        test_paths(root / "paths")
        test_next_id(root / "id")
        test_roundtrip(root / "rt")
        test_timeout(root / "to")
        test_agent_not_running(root / "nr")
        test_agent_alive(root / "alive")
        test_isolation(root / "iso")
    test_legacy_compat()
    failed = [c for c in CHECKS if not c[1]]
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    if failed:
        print("FAILED:", [c[0] for c in failed])
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
