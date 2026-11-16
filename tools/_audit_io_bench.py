# -*- coding: utf-8 -*-
"""架构审计：截图/编解码成本离线分解（只截桌面，不启动/操作游戏）。"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]


def timed(fn, n: int = 3) -> float:
    xs = []
    for _ in range(n):
        a = time.time()
        fn()
        xs.append((time.time() - a) * 1000)
    return round(sum(xs) / len(xs), 1)


def main() -> int:
    from PIL import ImageGrab
    import numpy as np

    print("== 桌面截图/编码成本（不含游戏，仅用于分解 agent 侧成本） ==")
    img = ImageGrab.grab(all_screens=True)
    print("全屏尺寸:", img.size)
    print("ImageGrab.grab(all_screens) :", timed(lambda: ImageGrab.grab(all_screens=True)), "ms")
    p = ROOT / "_shots" / "_audit_screen.png"
    print("PNG 保存:", timed(lambda: img.save(str(p))), "ms")
    print("cv2.imread(PNG):", timed(lambda: cv2.imread(str(p))), "ms")
    w = img.size[0]
    print("假设 960x540 客户区 PNG 保存:", timed(lambda: img.crop((0, 0, 960, 540)).save(str(p))), "ms")

    print("\n== 单条命令客户端侧成本 ==")
    sys.path.insert(0, str(ROOT / "tools"))
    from live_cli import _next_id
    print("_next_id (1090 条命令):", timed(lambda: _next_id()), "ms")
    rp = ROOT / "_shots" / "live_bus" / "results.jsonl"
    raw_lines = rp.read_text(encoding="utf-8").splitlines()

    def parse_one_poll() -> None:
        for raw in raw_lines:
            try:
                json.loads(raw)
            except Exception:
                pass

    print(f"单次结果轮询全量解析({len(raw_lines)} 行):", timed(parse_one_poll, 2), "ms")
    print(f"\n> 假设一次命令等待 400ms ≈ 4 次轮询 → 轮询解析成本 ≈ "
          f"{round(timed(parse_one_poll, 2) * 4, 1)} ms（随 results.jsonl 增长线性上升）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
