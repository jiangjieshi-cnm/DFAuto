"""模板匹配单测：合成画布上贴按钮模板，验证多尺度匹配与坐标归一化.

用法: python tests/test_templates.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from dfauto.templates import TEMPLATE_DIR, Templates  # noqa: E402


def make_canvas(w: int, h: int, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    base = rng.integers(10, 30, size=(h, w, 3), dtype=np.uint8)
    # 加一点平滑的背景纹理，避免纯噪声干扰
    return cv2.GaussianBlur(base, (7, 7), 0)


def paste_template(canvas: np.ndarray, name: str, scale: float, cx: float, cy: float) -> tuple[int, int]:
    tpl = cv2.imread(str(TEMPLATE_DIR / name))
    assert tpl is not None, name
    tw, th = int(tpl.shape[1] * scale), int(tpl.shape[0] * scale)
    tpl = cv2.resize(tpl, (tw, th), interpolation=cv2.INTER_AREA)
    h, w = canvas.shape[:2]
    x = int(cx * w) - tw // 2
    y = int(cy * h) - th // 2
    canvas[y:y + th, x:x + tw] = tpl
    return x + tw // 2, y + th // 2


def main() -> int:
    eng = Templates()
    passed = failed = 0

    # 1) 960 宽画布：生产按钮应能被找到（模板 2560 基准 -> scale≈0.375*1.0）
    for w, h in [(960, 540), (1920, 1080)]:
        canvas = make_canvas(w, h)
        want_x, want_y = paste_template(canvas, "btn_create.png", w / 2560 * 1.0, 0.68, 0.82)
        m = eng.find(canvas, "craft", threshold=0.65)
        ok = m is not None and abs(m.nx * w - want_x) < w * 0.03 and abs(m.ny * h - want_y) < h * 0.03
        print(f"{'PASS' if ok else 'FAIL'} {w}x{h} craft 匹配"
              + (f" score={m.score:.2f} at ({m.nx:.3f},{m.ny:.3f})" if m else " 未命中"))
        passed += ok
        failed += not ok

    # 2) 一键补齐 / 中止 也能区分
    canvas = make_canvas(960, 540, seed=1)
    paste_template(canvas, "btn_add.png", 0.375, 0.85, 0.86)
    m = eng.find(canvas, "replenish", threshold=0.65)
    ok = m is not None
    print(f"{'PASS' if ok else 'FAIL'} replenish 命中" + (f" score={m.score:.2f}" if m else ""))
    passed += ok
    failed += not ok

    # 3) 空画布不应误报
    blank = np.full((540, 960, 3), 12, dtype=np.uint8)
    hits = eng.detect_actions(blank, threshold=0.70)
    ok = len(hits) == 0
    print(f"{'PASS' if ok else 'FAIL'} 空画布无误报（hits={len(hits)}）")
    passed += ok
    failed += not ok

    # 4) 大厅「特勤处」页签
    canvas = make_canvas(960, 540, seed=2)
    paste_template(canvas, "tab_teqinchu.png", 0.375, 0.44, 0.05)
    m = eng.find(canvas, "specops_tab", threshold=0.60)
    ok = m is not None and abs(m.ny - 0.05) < 0.03
    print(f"{'PASS' if ok else 'FAIL'} specops_tab 命中" + (f" score={m.score:.2f} ny={m.ny:.3f}" if m else ""))
    passed += ok
    failed += not ok

    print(f"\n{passed}/{passed + failed} passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
