# -*- coding: utf-8 -*-
"""性能基准：对比旧 AgentIO（agent cap/click 带 OCR）与新 FastAgentIO."""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from dfauto.fastio import FastAgentIO  # noqa: E402
from dfauto.uinav import AgentIO  # noqa: E402


def bench_old() -> dict:
    io = AgentIO()
    t0 = time.time()
    lines, _ = io.cap("bench_old_cap")
    dt_cap = (time.time() - t0) * 1000
    t0 = time.time()
    io.click(0.5, 0.5, 0.35)
    dt_click = (time.time() - t0) * 1000
    return {"cap_ms": round(dt_cap), "click_ms": round(dt_click), "lines": len(lines)}


def bench_fast() -> dict:
    io = FastAgentIO()
    io.refresh_rect()
    t0 = time.time()
    img = io.shot()
    dt_shot = (time.time() - t0) * 1000
    t0 = time.time()
    lines = io.ocr(img, roi=(0.0, 0.0, 1.0, 0.12))
    dt_ocr = (time.time() - t0) * 1000
    t0 = time.time()
    io.click(0.5, 0.5, 0.2)
    dt_click = (time.time() - t0) * 1000
    return {"shot_ms": round(dt_shot), "ocr_roi_ms": round(dt_ocr),
            "click_ms": round(dt_click), "lines": len(lines)}


def main() -> int:
    print("== 旧路径（agent cap 带整帧 OCR）==")
    print(bench_old())
    print("== 新路径（screen_cap + 本地 ROI OCR）==")
    r = bench_fast()
    print(r)
    print("== 一次完整“截图+识别”对比 ==")
    print(f"旧: {bench_old()['cap_ms']} ms  新: {r['shot_ms'] + r['ocr_roi_ms']} ms")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
