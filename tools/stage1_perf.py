# -*- coding: utf-8 -*-
"""阶段 1 离线性能代理测量（Controller 抽象开销 & 导入成本）.

说明：真实截图/点击端到端延迟必须经过提权 Agent 与游戏窗口，本次任务禁止启动
游戏/发送真实输入命令，因此**真实延迟未测量（BLOCKED）**。本脚本测量的是
Controller 抽象层在 Python 侧的附加开销：
  1) 点击：FastAgentController.click 与"手写 bus.send + 坐标换算"的每调用耗时；
  2) 截图：FastAgentController.capture 与"手写 screen_cap + imread + 裁剪"；
  3) 导入：import dfauto.controller.fast / dfauto.fastio / dfauto.uinav 冷启动耗时；
  4) 命令序列：确认 Controller 发出的命令与旧 fastio 语义一致（不新增总线往返）。

用法: python tools/stage1_perf.py [--iter 300]
输出: docs/audit/stage1_logs/perf_stage1.json + 标准输出
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from dfauto.controller import FakeBus  # noqa: E402
from dfauto.controller.fast import FastAgentController  # noqa: E402


def _bench(fn, n: int) -> dict:
    xs = []
    for _ in range(n):
        t0 = time.perf_counter()
        fn()
        xs.append((time.perf_counter() - t0) * 1e6)
    xs.sort()
    return {"n": n, "min_us": round(xs[0], 1), "med_us": round(xs[len(xs) // 2], 1),
            "max_us": round(xs[-1], 1)}


def _make_fake(tmp: Path):
    bus = FakeBus()
    img = np.zeros((120, 160, 3), dtype=np.uint8)
    path = tmp / "cap.png"

    def _screen_cap(rec):
        cv2.imwrite(str(path), img)
        return {"ok": True, "shot": str(path)}

    bus.respond("screen_cap", responder=_screen_cap)
    bus.respond("status", {"ok": True, "game": {"client": [0, 0, 160, 120], "foreground": True}})
    bus.respond("screen_click", {"ok": True})
    return bus, path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--iter", type=int, default=300)
    ap.add_argument("--out", default=str(ROOT / "docs/audit/stage1_logs/perf_stage1.json"))
    ns = ap.parse_args()
    n = max(50, ns.iter)

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        bus, cap_path = _make_fake(tmp)
        ctl = FastAgentController(bus, window_probe=lambda: {"alive": True, "foreground": True,
                                                             "client": (0, 0, 160, 120)},
                                  capture_path=cap_path)
        ctl.ensure_rect()

        def direct_click() -> None:
            rect = ctl.rect
            l, t, r, b = rect
            x = int(round(l + 0.5 * (r - l)))
            y = int(round(t + 0.5 * (b - t)))
            bus.send("screen_click", {"x": x, "y": y, "wait": 0, "human": False}, timeout=30)

        direct_click()
        ctl.click(0.5, 0.5, wait=0.0)
        click_direct = _bench(direct_click, n)
        click_ctl = _bench(lambda: ctl.click(0.5, 0.5, wait=0.0), n)

        def direct_capture() -> None:
            bus.send("screen_cap", {"path": str(cap_path)}, timeout=60)
            full = cv2.imread(str(cap_path))
            l, t, r, b = ctl.rect
            _ = full[t:b, l:r].copy()

        direct_capture()
        ctl.capture()
        cap_direct = _bench(direct_capture, n)
        cap_ctl = _bench(lambda: ctl.capture(), n)

    # 命令序列：Controller 不应新增总线往返（旧 fastio: screen_cap / screen_click / key / wheel）
    bus, _ = _make_fake(Path(tempfile.mkdtemp()))
    seq_ctl = FastAgentController(bus, window_probe=lambda: {"alive": True, "foreground": True,
                                                             "client": (0, 0, 160, 120)})
    seq_ctl.ensure_rect()
    bus.commands.clear()
    seq_ctl.capture()
    seq_ctl.click(0.5, 0.5, wait=0.0)
    seq_ctl.key("esc", wait=0.0)
    seq_ctl.wheel(-3, None, wait=0.0)
    seq = [c["cmd"] for c in bus.commands]

    # 导入耗时（子进程 Python，取 3 次最小值）
    def import_ms(mod: str) -> float:
        code = ("import time,sys; sys.path.insert(0, r'%s'); t=time.perf_counter(); "
                "import %s; print(round((time.perf_counter()-t)*1000,1))" % (str(ROOT / "src"), mod))
        vals = []
        for _ in range(3):
            out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
            if out.returncode == 0 and out.stdout.strip():
                vals.append(float(out.stdout.strip().splitlines()[-1]))
        return min(vals) if vals else -1.0

    imports = {
        "dfauto.controller.fast": import_ms("dfauto.controller.fast"),
        "dfauto.fastio": import_ms("dfauto.fastio"),
        "dfauto.uinav": import_ms("dfauto.uinav"),
    }

    click_overhead_pct = round((click_ctl["med_us"] / max(click_direct["med_us"], 1) - 1) * 100, 1)
    click_overhead_us = round(click_ctl["med_us"] - click_direct["med_us"], 1)
    cap_overhead_pct = round((cap_ctl["med_us"] / max(cap_direct["med_us"], 1) - 1) * 100, 1)
    # 判定口径：点击是 ~us 级 Python 开销，真实链路是 ~100ms 级总线/Agent 延迟，
    # 因此用"绝对开销 ≤ 2ms"而不是相对百分比（µs 级相对值噪声大）；截图用相对 ≤50%。
    result = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "real_agent_latency": "BLOCKED（需游戏窗口/提权 Agent，本次禁止发送真实输入）",
        "method": "FakeBus 离线代理：同一 Python 进程内对比“手写 bus.send 路径”与 Controller 调用",
        "click": {"direct": click_direct, "controller": click_ctl,
                  "overhead_pct": click_overhead_pct, "overhead_us": click_overhead_us},
        "capture": {"direct": cap_direct, "controller": cap_ctl, "overhead_pct": cap_overhead_pct},
        "command_sequence": seq,
        "command_sequence_ok": seq == ["screen_cap", "screen_click", "key", "wheel"],
        "import_ms_min_of_3": imports,
        "pass": bool(abs(click_overhead_us) <= 2000 and cap_overhead_pct <= 50
                     and seq == ["screen_cap", "screen_click", "key", "wheel"]),
    }
    Path(ns.out).parent.mkdir(parents=True, exist_ok=True)
    Path(ns.out).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"click : direct med={click_direct['med_us']}us controller med={click_ctl['med_us']}us "
          f"overhead={click_overhead_pct}% ({click_overhead_us}us)")
    print(f"capture: direct med={cap_direct['med_us']}us controller med={cap_ctl['med_us']}us "
          f"overhead={cap_overhead_pct}%")
    print(f"command sequence: {seq} (ok={result['command_sequence_ok']})")
    print(f"import ms: {imports}")
    print(f"真实 Agent 截图/点击延迟: {result['real_agent_latency']}")
    print("PASS" if result["pass"] else "FAIL")
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
