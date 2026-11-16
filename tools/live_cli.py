# -*- coding: utf-8 -*-
"""实机操作代理的客户端（普通权限即可）：发一条命令，等结果，打印 OCR + 截图路径.

阶段 1 / M1：本文件已改为**薄壳**——总线实现迁入 `src/dfauto/controller/bus.py`，
这里只保留 CLI 解析与结果打印；公共名 `send / _next_id / _agent_alive / BUS / CMDS / RESULTS`
全部从新位置重新导出，旧工具（`from live_cli import send`）无需改动。

用法：
  python tools/live_cli.py status
  python tools/live_cli.py cap  --tag look
  python tools/live_cli.py click 0.4375 0.0507 --tag specops
  python tools/live_cli.py clicktext 特勤处
  python tools/live_cli.py key esc
  python tools/live_cli.py wheel -3 --at 0.18 0.55
  python tools/live_cli.py stop
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from dfauto.submit_guard import BypassBlocked, guard_bus_action  # noqa: E402
from dfauto.controller.bus import (  # noqa: E402
    BUS,
    CMDS,
    RESULTS,
    _agent_alive,
    _next_id,
    send,
)


def _print_res(res: dict, ocr_limit: int = 40) -> None:
    print(json.dumps({k: v for k, v in res.items() if k != "ocr"}, ensure_ascii=False))
    if res.get("shot"):
        print(f"截图: {res['shot']}")
    for ln in (res.get("ocr") or [])[:ocr_limit]:
        c = ln.get("center") or [0, 0]
        print(f"  {c[0]:.3f},{c[1]:.3f}  {ln.get('score', 0):.2f}  {ln.get('text', '')}")
    if len(res.get("ocr") or []) > ocr_limit:
        print(f"  … 共 {len(res['ocr'])} 行，已截断")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["status", "cap", "shot", "click", "clicktext", "key", "wheel", "stop",
                                    "screen_click", "screen_cap", "wegame_ensure", "wegame_launch",
                                    "wait_game"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--tag", default="")
    ap.add_argument("--at", nargs=2, type=float, default=None)
    ap.add_argument("--wait", type=float, default=0.9)
    ap.add_argument("--timeout", type=float, default=90.0)
    ns = ap.parse_args(argv)
    if ns.cmd == "click":
        args = {"nx": float(ns.args[0]), "ny": float(ns.args[1]), "tag": ns.tag or "click",
                "wait": ns.wait}
    elif ns.cmd == "clicktext":
        args = {"text": ns.args[0], "tag": ns.tag or "clicktext", "wait": ns.wait}
    elif ns.cmd == "key":
        args = {"key": ns.args[0], "tag": ns.tag or f"key_{ns.args[0]}"}
    elif ns.cmd == "wheel":
        args = {"n": int(ns.args[0]), "at": ns.at, "tag": ns.tag or f"wheel_{ns.args[0]}"}
    elif ns.cmd == "screen_click":
        args = {"x": int(ns.args[0]), "y": int(ns.args[1]), "wait": ns.wait,
                "tag": ns.tag or "screen_click"}
    elif ns.cmd == "screen_cap":
        args = {"path": ns.args[0] if ns.args else ""}
    elif ns.cmd == "wegame_launch":
        args = {"tries": int(ns.args[0]) if ns.args else 6}
    elif ns.cmd == "wait_game":
        args = {"timeout": float(ns.args[0]) if ns.args else 420}
    else:
        args = {"tag": ns.tag or ns.cmd}
    if ns.cmd not in ("status", "cap", "shot", "stop", "screen_cap", "wait_game"):
        try:
            guard_bus_action(ns.cmd)
        except BypassBlocked as exc:
            print(f"[blocked] 总线动作被安全守卫拒绝: {exc}")
            return 3
    res = send(ns.cmd, args, timeout=ns.timeout)
    _print_res(res)
    return 0 if res.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
