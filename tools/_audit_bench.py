# -*- coding: utf-8 -*-
"""架构审计用离线测量脚本（只读：不启动游戏、不点击）。

测量：OCR 初始化/全帧/ROI 成本、_FAST 引擎成本、模板匹配成本、
      live_cli 总线轮询成本、ui_network 节点/边概表。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))


def timed(fn, n: int = 2) -> float:
    xs = []
    for _ in range(n):
        a = time.time()
        fn()
        xs.append((time.time() - a) * 1000)
    return round(sum(xs) / len(xs))


def main() -> int:
    from dfauto.ocr import Ocr
    from dfauto import fastio

    img_path = ROOT / "_shots" / "final_state_0515.png"
    img = cv2.imread(str(img_path))
    print("img", img.shape)

    t0 = time.time()
    ocr = Ocr()
    print(f"Ocr() 初始化: {(time.time()-t0)*1000:.0f} ms")
    print("Ocr.read 全帧 scale1 :", timed(lambda: ocr.read(img)), "ms")
    print("Ocr.read 全帧 scale2 :", timed(lambda: ocr.read(img, scale=2.0), 1), "ms")
    print("Ocr.read ROI 网格 scale2:", timed(lambda: ocr.read(img, roi=(0.63, 0.16, 0.99, 0.95), scale=2.0)), "ms")

    t0 = time.time()
    fastio._FAST._ensure()
    print(f"_FAST 引擎初始化: {(time.time()-t0)*1000:.0f} ms")
    print("_FAST.read 全帧 scale1:", timed(lambda: fastio._FAST.read(img)), "ms")

    tpl = cv2.imread(str(ROOT / "data" / "templates" / "300BLKTTV_sell.png"))
    print("tpl", None if tpl is None else tpl.shape)
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    t2 = cv2.resize(tpl, (24, 21))
    print("matchTemplate 全帧:", timed(lambda: cv2.matchTemplate(g, t2, cv2.TM_CCOEFF_NORMED)), "ms")
    grid = g[int(0.16 * 540):int(0.95 * 540), int(0.63 * 960):int(0.99 * 960)]
    print("matchTemplate 网格 ROI:", timed(lambda: cv2.matchTemplate(grid, t2, cv2.TM_CCOEFF_NORMED)), "ms")

    # live_cli 总线成本
    from live_cli import _next_id
    t0 = time.time()
    rid = _next_id()
    print(f"_next_id(): {(time.time()-t0)*1000:.1f} ms (next={rid})")
    t0 = time.time()
    lines = (ROOT / "_shots" / "live_bus" / "results.jsonl").read_text(encoding="utf-8").splitlines()
    ok = 0
    for raw in lines:
        try:
            json.loads(raw)
            ok += 1
        except Exception:
            pass
    print(f"results 全量读取+解析: {(time.time()-t0)*1000:.1f} ms (行={len(lines)}, ok={ok})")

    # ui_network 概表
    net = json.loads((ROOT / "data" / "ui_network.json").read_text(encoding="utf-8"))
    print("\nnodes", len(net["nodes"]), "edges", len(net["edges"]))
    for name, nd in net["nodes"].items():
        print(f"  {name:20s} L{nd.get('layer')} sig={len(nd.get('signature', []))}"
              f" min_hits={nd.get('min_hits')} prio={nd.get('priority')}"
              f" req={len(nd.get('require', []))} neg={len(nd.get('negative', []))}"
              f" anchors={len(nd.get('anchors', {}))}")
    print()
    for i, e in enumerate(net["edges"]):
        print(f"  E{i:02d} {str(e.get('from')):18s} -> {str(e.get('to')):20s}"
              f" steps={len(e.get('steps', []))} expect_any={len(e.get('expect_any', []))}"
              f" from_any={len(e.get('from_any', []))} require={bool(e.get('require_text'))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
