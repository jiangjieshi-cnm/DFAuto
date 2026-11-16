"""OCR 探针: 在真实游戏截图上跑 RapidOCR, 输出文本/坐标/置信度/耗时.

用法:
    python tools/ocr_probe.py <image> [scale]
"""
import sys
import time

import cv2
import numpy as np

sys.path.insert(0, r"D:\DELL\Documents\DFAuto\src")


def main() -> None:
    path = sys.argv[1] if len(sys.argv) > 1 else r"D:\DELL\Documents\DFAuto\_shots\client.png"
    scale = float(sys.argv[2]) if len(sys.argv) > 2 else 1.0
    img = cv2.imread(path)
    if img is None:
        print("cannot read", path)
        return
    if scale != 1.0:
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    print("image", img.shape)

    from rapidocr_onnxruntime import RapidOCR

    engine = RapidOCR()
    t0 = time.perf_counter()
    result, elapse = engine(img)
    dt = time.perf_counter() - t0
    print(f"elapsed {dt * 1000:.0f} ms  boxes={len(result) if result else 0}")
    if result:
        for box, text, score in result:
            x0 = min(p[0] for p in box) / scale
            y0 = min(p[1] for p in box) / scale
            x1 = max(p[0] for p in box) / scale
            y1 = max(p[1] for p in box) / scale
            print(f"  ({x0:6.1f},{y0:6.1f})-({x1:6.1f},{y1:6.1f}) {score:.2f} {text}")


if __name__ == "__main__":
    main()
