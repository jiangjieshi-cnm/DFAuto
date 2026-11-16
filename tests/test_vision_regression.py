"""视觉回归测试（阶段 2）：基于 tests/fixtures/screens 的固定样本.

覆盖：
  1. OCR 准确性回归：统一引擎（Perception 非 legacy）vs legacy Ocr 基线文本（Jaccard/召回）；
  2. ROI 坐标映射：命名 ROI OCR 的框必须落在整帧 ROI 内（禁止局部坐标当整帧坐标）；
  3. 页面状态识别：legacy（ui_map）与统一（ui_network）各自与 fixture 基线一致；
  4. 模板注册表完整性（文件存在/校准标记/语义映射）；
  5. 缺失样本页面必须标记 UNKNOWN，不伪造数据。

全部离线，不启动游戏/不发送键鼠。用法: python tests/test_vision_regression.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import perception as P  # noqa: E402
from dfauto.ocr import TextLine, norm_text  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "screens"
CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if (detail and not ok) else ""))


# fixture -> 用于 ROI 映射测试的校准 ROI（来自 data/rois.json）
ROI_BY_FIXTURE = {
    "overview_960": "specops_home.tech",
    "facility_detail_960": "facility_detail.make_btn",
    "production_pharmacy_960": "production.action_roi",
    "production_armory_empty_958": "production.action_roi",
    "production_workbench_empty_960": "production.action_roi",
    "sell_page_0515": "sell.left_panel",
}


def main() -> int:
    idx = json.loads((FIX / "index.json").read_text(encoding="utf-8"))
    p = P.default()
    check("fixtures 索引包含样本", len(idx["screens"]) >= 5, str(len(idx["screens"])))
    check("缺失样本页面已标记 UNKNOWN",
          bool(idx["unknown_pages"]["ui_map_screens_without_fixture"])
          and bool(idx["unknown_pages"]["ui_network_nodes_without_fixture"]))

    total_jaccard = 0.0
    for scr in idx["screens"]:
        name = scr["file"]
        img = cv2.imread(str(FIX / name))
        check(f"[{name}] 样本可读", img is not None)
        if img is None:
            continue
        h, w = img.shape[:2]

        # 1) OCR 准确性回归：统一引擎 vs legacy 基线
        lines = p.ocr(img, roi="full", use_cache=False)
        unified = [norm_text(ln.text) for ln in lines]
        baseline = [norm_text(d["text"]) for d in scr["ocr_baseline"]]
        inter = len(set(unified) & set(baseline))
        union = max(1, len(set(unified) | set(baseline)))
        jac = inter / union
        total_jaccard += jac
        check(f"[{name}] OCR 文本 Jaccard≥0.85", jac >= 0.85, f"jaccard={jac:.3f} "
              f"unified={len(set(unified))} baseline={len(set(baseline))}")
        check(f"[{name}] OCR 行数不显著减少", len(unified) >= 0.85 * len(baseline),
              f"{len(unified)} vs {len(baseline)}")

        # 2) 状态识别：两种分类器各自与基线一致
        u_state = p.state_from_lines(lines).key
        check(f"[{name}] 统一状态识别={scr['perception_state']}",
              u_state == scr["perception_state"], f"{u_state} vs {scr['perception_state']}")
        legacy_lines = p.legacy_read(img)
        l_state = P.Perception(legacy=True).legacy_state(legacy_lines).key
        check(f"[{name}] legacy 状态识别={scr['legacy_state']}",
              l_state == scr["legacy_state"], f"{l_state} vs {scr['legacy_state']}")

        # 3) ROI 坐标映射
        roi_name = ROI_BY_FIXTURE.get(scr["name"])
        if roi_name:
            x0, y0, x1, y1 = p.roi(roi_name)
            roi_lines = p.ocr(img, roi=roi_name, scale=2.0, use_cache=False)
            within = all(
                (x0 * w - 2 <= ln.box[0] <= ln.box[2] <= x1 * w + 2)
                and (y0 * h - 2 <= ln.box[1] <= ln.box[3] <= y1 * h + 2) for ln in roi_lines)
            check(f"[{name}] ROI {roi_name} 框落在整帧 ROI 内", within,
                  f"n={len(roi_lines)} roi={roi_name}")
            # 只有基线中确实存在落在该 ROI 内的文本时，才要求 ROI OCR 非空（不伪造期望）
            expect_text = any(x0 <= d["nx"] <= x1 and y0 <= d["ny"] <= y1
                              for d in scr["ocr_baseline"])
            if expect_text:
                check(f"[{name}] ROI {roi_name} OCR 非空", len(roi_lines) > 0,
                      f"n={len(roi_lines)}")

    check("整体 OCR 文本平均 Jaccard≥0.90",
          total_jaccard / max(1, len(idx["screens"])) >= 0.90,
          f"{total_jaccard / max(1, len(idx['screens'])):.3f}")

    # 4) 模板注册表完整性
    bad = []
    for tname, meta in p.templates.ui.items():
        path = ROOT / str(meta["path"])
        if not path.exists():
            bad.append(f"{tname}: 文件缺失")
        if "calibrated" not in meta:
            bad.append(f"{tname}: 缺 calibrated")
    check("UI 模板注册表全部有文件与校准标记", not bad, "; ".join(bad[:5]))
    check("语义映射非空", bool(p.templates.for_semantic("craft")))

    failed = [c for c in CHECKS if not c[1]]
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    if failed:
        print("FAILED:", [c[0] for c in failed])
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
