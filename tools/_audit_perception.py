# -*- coding: utf-8 -*-
"""架构审计：感知层成本（无缓存、分 ROI），以及模板/像素差分成本。"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from dfauto import fastio  # noqa: E402
from dfauto.vision import frame_diff  # noqa: E402


def bench(name: str, fn, n: int = 3) -> None:
    xs = []
    for _ in range(n):
        a = time.time()
        fn()
        xs.append((time.time() - a) * 1000)
    xs.sort()
    print(f"{name:44s} n={n} min={xs[0]:7.0f} med={xs[len(xs)//2]:7.0f} max={xs[-1]:7.0f} ms")


def main() -> int:
    img = cv2.imread(str(ROOT / "_shots" / "final_state_0515.png"))
    print("图:", img.shape)
    # 注意：直接调 _FAST.read（绕过 fastio 的 md5 缓存），保证每次真实推理
    bench("OCR 全帧(959x540, fast cfg)", lambda: fastio._FAST.read(img), 3)
    bench("OCR ROI 网格(0.63-0.99x0.16-0.95) scale2",
          lambda: fastio._FAST.read(img[int(0.16*540):int(0.95*540), int(0.63*959):int(0.99*959)], scale=2.0), 3)
    bench("OCR ROI 顶栏(0-1 x 0-0.14) scale2",
          lambda: fastio._FAST.read(img[:int(0.14*540), :], scale=2.0), 3)
    bench("OCR ROI 小面板(0.53-0.80x0.26-0.69) scale3.2",
          lambda: fastio._FAST.read(img[int(0.26*540):int(0.69*540), int(0.53*959):int(0.80*959)], scale=3.2), 3)
    bench("OCR ROI 表头(0.62-0.98x0.13-0.19) scale3",
          lambda: fastio._FAST.read(img[int(0.13*540):int(0.19*540), int(0.62*959):int(0.98*959)], scale=3.0), 3)

    tpl_color = cv2.imread(str(ROOT / "data" / "templates" / "300BLKTTV_sell.png"))
    tpl = cv2.cvtColor(tpl_color, cv2.COLOR_BGR2GRAY)
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    bench("template 全帧(灰, 17x21 模板)", lambda: cv2.matchTemplate(g, tpl, cv2.TM_CCOEFF_NORMED), 5)
    grid = g[int(0.16*540):int(0.95*540), int(0.63*959):int(0.99*959)]
    bench("template 网格ROI", lambda: cv2.matchTemplate(grid, tpl, cv2.TM_CCOEFF_NORMED), 5)
    cv2.imwrite(str(ROOT / "_shots" / "_audit_tpl.png"), tpl_color)
    bench("frame_diff 全帧", lambda: frame_diff(img, img), 5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
