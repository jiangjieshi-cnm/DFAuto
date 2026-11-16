"""OCR 速度/精度基准: 对比 原图 / 2x / ROI / 缩小 的耗时与识别数.

用法: python tools/ocr_bench.py [image]
结果写入 _shots/ocr_bench.json 与 _shots/ocr_text_*.txt (UTF-8)
"""
import json
import sys
import time

import cv2
import numpy as np

sys.path.insert(0, r"D:\DELL\Documents\DFAuto\src")
OUT = r"D:\DELL\Documents\DFAuto\_shots"


def run(engine, img, tag):
    t0 = time.perf_counter()
    result, _ = engine(img)
    dt = time.perf_counter() - t0
    lines = []
    if result:
        for box, text, score in result:
            lines.append({"box": [[round(float(p[0]), 1), round(float(p[1]), 1)] for p in box],
                          "text": text, "score": round(float(score), 3)})
    with open(f"{OUT}\\ocr_text_{tag}.txt", "w", encoding="utf-8") as f:
        for ln in lines:
            f.write(f"{ln['box'][0][0]:6.1f},{ln['box'][0][1]:6.1f}  {ln['score']:.2f}  {ln['text']}\n")
    print(f"[{tag}] {dt * 1000:.0f} ms  n={len(lines)}")
    return dt, lines


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else rf"{OUT}\client.png"
    img = cv2.imread(path)
    print("image", img.shape)
    h, w = img.shape[:2]

    from rapidocr_onnxruntime import RapidOCR
    t0 = time.perf_counter()
    engine = RapidOCR()
    print(f"engine init {(time.perf_counter() - t0) * 1000:.0f} ms")

    variants = {
        "native": img,
        "up2": cv2.resize(img, (w * 2, h * 2), interpolation=cv2.INTER_CUBIC),
        "down075": cv2.resize(img, (int(w * 0.75), int(h * 0.75)), interpolation=cv2.INTER_AREA),
        "roi_panel": img[0:540, int(w * 0.72):w],
        "roi_list": img[80:540, 0:int(w * 0.72)],
    }
    summary = {}
    for tag, im in variants.items():
        # 预热一次, 再测 3 次取均值
        run(engine, im, tag + "_warm")
        times = [run(engine, im, tag)[0] for _ in range(3)]
        summary[tag] = {"ms_mean": round(sum(times) / len(times) * 1000, 1),
                        "shape": list(im.shape)}
    print(json.dumps(summary, indent=2))
    with open(f"{OUT}\\ocr_bench.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
