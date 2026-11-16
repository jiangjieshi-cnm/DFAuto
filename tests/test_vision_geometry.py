"""视觉几何工具离线测试：裁剪/ROI 偏移/灰度/帧差/模板/绘制/亮度."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import vision  # noqa: E402
from dfauto.ocr import TextLine  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))


def main() -> int:
    img = np.zeros((100, 200, 3), dtype=np.uint8)
    img[50:, 100:] = (0, 0, 255)
    crop = vision.crop_norm(img, (0.5, 0.5, 1.0, 1.0))
    check("crop_norm 半区尺寸", crop.shape == (50, 100, 3), str(crop.shape))
    check("crop_norm 内容偏移", int(crop[0, 0, 2]) == 255, str(crop[0, 0]))
    sub = vision.offset_roi((0.5, 0.5, 1.0, 1.0), (0.2, 0.2, 0.8, 0.8))
    check("offset_roi 父坐标映射", sub == (0.5, 0.5, 0.8, 0.8), str(sub))
    gray = vision.to_gray(img)
    check("to_gray 单通道", gray.ndim == 2 and gray.shape == (100, 200), str(gray.shape))
    check("frame_diff 同帧为 0", vision.frame_diff(img, img.copy()) == 0.0)
    diff = img.copy()
    diff[0, 0] = (255, 255, 255)
    check("frame_diff 单像素差异 >0", vision.frame_diff(img, diff) > 0)
    check("frame_diff 尺寸不同返回 1", vision.frame_diff(img, np.zeros((10, 10, 3), np.uint8)) == 1.0)
    line = TextLine("x", 1.0, (10, 20, 30, 40))
    before = img.copy()
    drawn = vision.draw_lines(img, [line])
    check("draw_lines 不修改原图", np.array_equal(img, before))
    check("draw_lines 输出尺寸不变", drawn.shape == img.shape)
    check("hsv_mask 输出二值", vision.hsv_mask(img, (0, 0, 0), (180, 255, 255)).shape == (100, 200))
    check("mean_brightness 与灰度均值一致",
          vision.mean_brightness(img) == float(vision.to_gray(img).mean()),
          str(vision.mean_brightness(img)))

    tpl = cv2.imread(str(ROOT / "data" / "templates" / "300BLKTTV.png"), cv2.IMREAD_GRAYSCALE)
    check("模板文件可读", tpl is not None and tpl.size > 0)
    if tpl is not None:
        canvas = np.zeros((300, 400), dtype=np.uint8)
        h, w = tpl.shape
        canvas[100:100 + h, 120:120 + w] = tpl
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            p = Path(td) / "t.png"
            cv2.imwrite(str(p), tpl)
            hits = vision.Template(p).find(cv2.cvtColor(canvas, cv2.COLOR_GRAY2BGR),
                                           scales=(1.0,), threshold=0.95)
        check("Template.find 命中合成目标", bool(hits), str(hits[:1]))
        check("Template.find 坐标合理", bool(hits) and abs(hits[0][1] - 120) <= 2 and
              abs(hits[0][2] - 100) <= 2, str(hits[:1]))
    failed = [c for c in CHECKS if not c[1]]
    print(f"[test_vision_geometry] {len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
