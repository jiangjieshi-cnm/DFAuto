# -*- coding: utf-8 -*-
"""阶段 2 性能/准确性对比（可重复执行，离线）.

对比口径：
  * 基线：阶段 0 `_audit_perception.py` 的整帧 OCR 中位数（1423ms，文件见
    `docs/audit/stage0_logs/_audit_perception.py.log`；如文件缺失则使用内置常量并标注）；
  * 当前实现：Perception 命名 ROI 识别（典型"页面状态探针 + 按钮区"两个小 ROI），
    关闭内容缓存测量真实推理耗时；
  * 指标：P50/P95 耗时、OCR 调用次数、整帧识别次数、模板匹配耗时；
  * 准确性：统一引擎整帧 OCR 文本与 fixture baseline（legacy Ocr）的 Jaccard/召回、
    页面状态识别一致性。

不允许通过跳过识别/过期缓存/降低准确性获得性能提升：本脚本 `use_cache=False`
并单独输出准确性指标；真实截图/点击延迟需游戏窗口，标记 BLOCKED。

用法: python tools/stage2_perf.py
输出: docs/audit/stage2_logs/perf_stage2.json
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from dfauto import perception as P  # noqa: E402
from dfauto.ocr import norm_text  # noqa: E402

STAGE0_LOG = ROOT / "docs" / "audit" / "stage0_logs" / "_audit_perception.py.log"
FIX = ROOT / "tests" / "fixtures" / "screens"
OUT = ROOT / "docs" / "audit" / "stage2_logs" / "perf_stage2.json"
FALLBACK_FULL_MS = 1423.0

# 典型识别场景：两个已校准小 ROI（页面按钮/探针区），替代整帧 OCR
SCENARIO_ROI = ("sell.form", 1.5)
N_RUNS = 5


def stage0_baseline() -> tuple[float, str]:
    if STAGE0_LOG.exists():
        text = STAGE0_LOG.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"OCR 全帧.*?med=\s*([\d.]+)", text)
        if m:
            return float(m.group(1)), str(STAGE0_LOG.relative_to(ROOT))
    return FALLBACK_FULL_MS, "fallback-常量（阶段0日志缺失）"


def pct(xs: list[float], q: float) -> float:
    s = sorted(xs)
    return s[min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))]


def main() -> int:
    baseline_ms, baseline_src = stage0_baseline()
    idx = json.loads((FIX / "index.json").read_text(encoding="utf-8"))
    img = cv2.imread(str(FIX / "sell_page_0515.png"))
    assert img is not None

    p = P.default()
    # 预热引擎（避免把首次模型加载计入 ROI 耗时）
    p.ocr(img, roi="sell.form", scale=1.5, use_cache=False)

    # 典型识别任务：读取出售表单面板（ROI OCR）+ 一次模板校验，替代整帧 OCR
    tpl_probe = cv2.imread(str(ROOT / "assets/templates/btn_create.png"))
    roi_ms: list[float] = []
    counts = {"ocr_calls": 0, "full_frame_calls": 0, "roi_ocr_calls": 0}
    for _ in range(N_RUNS):
        t0 = time.perf_counter()
        p.ocr(img, roi=SCENARIO_ROI[0], scale=SCENARIO_ROI[1], use_cache=False)
        p.match_raw(img, tpl_probe, threshold=0.99, scales=(960 / 2560,))
        roi_ms.append((time.perf_counter() - t0) * 1000)
    m = p.metrics()
    counts = {"ocr_calls": m["ocr_calls"], "full_frame_calls": m["full_frame_calls"],
              "roi_ocr_calls": m["roi_ocr_calls"]}
    med = pct(roi_ms, 0.5)
    p95 = pct(roi_ms, 0.95)
    reduction = 1 - med / baseline_ms

    # 当前整帧识别参考值（同一实现）
    p.reset_metrics()
    t0 = time.perf_counter()
    p.ocr(img, roi="full", use_cache=False)
    cur_full_ms = (time.perf_counter() - t0) * 1000
    cur_full_counts = p.metrics()

    # 模板匹配耗时（合成画布，10 次）
    tpl = cv2.imread(str(ROOT / "assets/templates/btn_create.png"))
    canvas = np.zeros((540, 960, 3), dtype=np.uint8)
    canvas[:] = (18, 18, 18)
    s = 960 / 2560
    tw, th = int(tpl.shape[1] * s), int(tpl.shape[0] * s)
    canvas[400:400 + th, 500:500 + tw] = cv2.resize(tpl, (tw, th), interpolation=cv2.INTER_AREA)
    tpl_ms = []
    for _ in range(10):
        t0 = time.perf_counter()
        p.match_raw(canvas, tpl, threshold=0.6, scales=(s,))
        tpl_ms.append((time.perf_counter() - t0) * 1000)

    # 准确性：fixture 全帧 OCR vs legacy baseline
    acc = []
    for scr in idx["screens"]:
        im = cv2.imread(str(FIX / scr["file"]))
        lines = p.ocr(im, roi="full", use_cache=False)
        unified = [norm_text(ln.text) for ln in lines]
        baseline = [norm_text(d["text"]) for d in scr["ocr_baseline"]]
        inter = len(set(unified) & set(baseline))
        union = max(1, len(set(unified) | set(baseline)))
        state = p.state_from_lines(lines).key
        acc.append({"fixture": scr["file"], "jaccard": round(inter / union, 3),
                    "recall": round(inter / max(1, len(set(baseline))), 3),
                    "lines": len(unified), "baseline_lines": len(baseline),
                    "state": state, "baseline_state": scr["perception_state"],
                    "state_ok": state == scr["perception_state"]})
    avg_jac = sum(a["jaccard"] for a in acc) / max(1, len(acc))
    avg_recall = sum(a["recall"] for a in acc) / max(1, len(acc))
    states_ok = all(a["state_ok"] for a in acc)

    result = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "method": "Perception 命名 ROI（出售表单面板 OCR + 模板校验）vs 阶段 0 整帧 OCR 中位数；use_cache=False",
        "baseline_full_frame_ms": baseline_ms,
        "baseline_source": baseline_src,
        "current_roi_ms": {"p50": round(med, 1), "p95": round(p95, 1),
                           "runs": [round(x, 1) for x in roi_ms]},
        "reduction_pct": round(reduction * 100, 1),
        "counts": counts,
        "current_full_frame": {"ms": round(cur_full_ms, 1),
                               "full_frame_calls": cur_full_counts["full_frame_calls"]},
        "template_match_ms": {"p50": round(pct(tpl_ms, 0.5), 2),
                              "p95": round(pct(tpl_ms, 0.95), 2)},
        "accuracy": {"avg_jaccard": round(avg_jac, 3), "avg_recall": round(avg_recall, 3),
                     "states_ok": states_ok, "per_fixture": acc},
        "real_agent_capture_click_latency": "BLOCKED（需游戏窗口/真实 Agent，本阶段禁止）",
        "pass": bool(reduction >= 0.30 and counts["full_frame_calls"] == 0
                     and avg_jac >= 0.85 and states_ok),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"baseline(阶段0 整帧): {baseline_ms:.0f} ms  [{baseline_src}]")
    print(f"当前 ROI 场景: P50={med:.0f} ms P95={p95:.0f} ms  降幅={reduction*100:.1f}%")
    print(f"调用计数: {counts}（整帧识别必须为 0）")
    print(f"当前整帧参考: {cur_full_ms:.0f} ms（单独显式 roi='full'）")
    print(f"模板匹配: P50={pct(tpl_ms,0.5):.2f} ms P95={pct(tpl_ms,0.95):.2f} ms")
    print(f"准确性: Jaccard={avg_jac:.3f} 召回={avg_recall:.3f} 状态一致={states_ok}")
    print(f"真实 Agent 截图/点击延迟: {result['real_agent_capture_click_latency']}")
    print("PASS" if result["pass"] else "FAIL")
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

