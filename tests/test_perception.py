"""Perception 感知层单测（阶段 2）.

覆盖：ROI 注册/校准策略、锚点校准策略、模板注册与合成匹配、Frame/单帧截图、
ROI OCR 坐标映射、内容寻址缓存、显式整帧计数、legacy=True 回退、状态识别、
metrics 结构、错误处理。全部离线（FakeController/本地 fixture），不碰游戏/Agent。

用法: python tests/test_perception.py
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import perception as P  # noqa: E402
from dfauto.controller.fake import FakeController  # noqa: E402
from dfauto.ocr import TextLine, norm_text  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "screens"
CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if (detail and not ok) else ""))


def load(name: str) -> np.ndarray:
    img = cv2.imread(str(FIX / name))
    assert img is not None, name
    return img


def main() -> int:
    p = P.default()

    # ---------------- ROI 注册表与校准策略
    rep = p.rois.calibration_report()
    check("ROI 注册表已加载（calibrated>0）", len(rep["calibrated"]) > 0, str(rep)[:200])
    check("ROI full 可用", p.roi("full") == (0.0, 0.0, 1.0, 1.0))
    check("ROI production.list 与 anchors.py 一致",
          p.roi("production.list") == (0.03, 0.13, 0.32, 0.96), str(p.roi("production.list")))
    check("ROI 校准报告可用",
          isinstance(rep.get("calibrated"), list) and isinstance(rep.get("uncalibrated"), list),
          str(rep)[:120])
    # 2026-11-18：交易行已全部实机标定（calibrated=42 / uncalibrated=0），
    # 「未校准拒绝」改为注入临时项验证策略本身，不再依赖某段真实数据没标定。
    check("market.list 已校准可读",
          p.roi("market.list") == (0.04, 0.20, 0.46, 0.94), str(p.roi("market.list")))
    p.rois.data["__probe_uncal__"] = {"roi": [0.1, 0.1, 0.2, 0.2], "calibrated": False}
    try:
        check("未校准 ROI 默认拒绝",
              _raises(lambda: p.roi("__probe_uncal__"), P.PerceptionError))
        check("未校准 ROI 可显式放行",
              p.roi("__probe_uncal__", allow_uncalibrated=True) == (0.1, 0.1, 0.2, 0.2))
    finally:
        p.rois.data.pop("__probe_uncal__", None)
    check("未知 ROI 报错", _raises(lambda: p.roi("no.such.roi"), P.PerceptionError))
    check("非法 ROI 元组报错", _raises(lambda: p.roi((0.5, 0.5, 0.2, 0.8)), P.PerceptionError))

    # ---------------- 锚点校准策略
    check("已校准锚点可读", p.anchor("specops_home", "tech") == (0.1435, 0.3956))
    # 锚点数据每次从 anchors() 取，用 monkeypatch 注入一条未校准的验证拒绝逻辑
    _orig_anchors = p.rois.anchors
    p.rois.anchors = lambda scene=None: {  # type: ignore[assignment]
        "market": {"points": {"search": {"x": 0.125, "y": 0.163, "calibrated": False}}}
    }
    try:
        check("未校准锚点默认拒绝",
              _raises(lambda: p.anchor("market", "search"), P.PerceptionError))
        check("未校准锚点可显式放行",
              p.anchor("market", "search", allow_uncalibrated=True) == (0.125, 0.163))
    finally:
        p.rois.anchors = _orig_anchors  # type: ignore[assignment]

    # ---------------- 模板注册表
    names = p.templates.names()
    check("模板注册表包含 UI 按钮", "ui.btn_create" in names and "ui.btn_free" in names,
          str(names[:6]))
    entry = p.templates.resolve("ui.btn_create")
    check("模板条目含路径/基准宽/校准标记",
          Path(str(entry["path"])).exists() and entry["base_width"] == 2560 and entry["calibrated"])
    check("语义映射 craft->ui.btn_create", p.templates.for_semantic("craft") == ["ui.btn_create"])
    check("未注册模板报错", _raises(lambda: p.templates.resolve("nope.png"), P.PerceptionError))

    # ---------------- Frame / 单帧截图（capture 只调用一次 Controller）
    img = load("production_pharmacy_960.png")
    fake = FakeController(frames=[img.copy()])
    frame = p.capture(fake)
    check("capture 返回 Frame", isinstance(frame, P.Frame) and frame.size == (960, 540))
    check("capture 只调用一次 Controller.capture", fake.metrics()["captures"] == 1)

    # ---------------- ROI OCR 坐标映射（整帧坐标，不是局部坐标）
    img = load("production_pharmacy_960.png")
    roi = p.roi("production.action_roi")
    x0, y0, x1, y1 = roi
    h, w = img.shape[:2]
    lines = p.ocr(img, roi="production.action_roi", scale=2.0, use_cache=False)
    check("ROI OCR 有结果", len(lines) > 0, f"roi={roi}")
    inside = all(
        (x0 * w - 2 <= ln.box[0] <= ln.box[2] <= x1 * w + 2)
        and (y0 * h - 2 <= ln.box[1] <= ln.box[3] <= y1 * h + 2) for ln in lines)
    check("ROI OCR 框坐标映射到整帧且落在 ROI 内", inside,
          str([tuple(round(v, 1) for v in ln.box) for ln in lines[:3]]))
    check("ROI OCR 中心不是局部坐标",
          all(ln.ncenter(w, h)[0] >= x0 - 0.01 for ln in lines))

    # ---------------- 内容寻址缓存（同内容复用；无过期缓存）
    p2 = P.Perception()
    a = p2.ocr(img, roi="production.action_roi", scale=2.0)
    calls_after_first = p2.metrics()["ocr_calls"]
    b = p2.ocr(img, roi="production.action_roi", scale=2.0)
    m = p2.metrics()
    check("相同内容第二次命中缓存", m["cache_hits"] >= 1 and m["ocr_calls"] == calls_after_first,
          str(m))
    check("缓存结果与首次一致", [ln.text for ln in a] == [ln.text for ln in b])
    p2.ocr(img, roi="production.action_roi", scale=2.0, use_cache=False)
    check("测量模式可关闭缓存", p2.metrics()["ocr_calls"] == calls_after_first + 1,
          str(p2.metrics()))

    # ---------------- 显式整帧计数
    p3 = P.Perception()
    p3.ocr(img, roi="production.top_probe", scale=2.0)
    check("命名 ROI 不增加整帧计数", p3.metrics()["full_frame_calls"] == 0,
          str(p3.metrics()))
    p3.ocr(img, roi="full")
    check("显式 roi='full' 记为整帧识别", p3.metrics()["full_frame_calls"] == 1,
          str(p3.metrics()))

    # ---------------- legacy=True 回退（与旧 Ocr 完全一致）
    legacy = P.legacy_ocr()
    legacy_lines = legacy.read(img, roi=(0.70, 0.79, 0.995, 0.94), scale=2.0)
    legacy_out = P.Perception(legacy=True).ocr(img, roi=(0.70, 0.79, 0.995, 0.94), scale=2.0)
    same = ([ln.text for ln in legacy_lines] == [ln.text for ln in legacy_out]
            and all(abs(a.box[0] - b.box[0]) < 0.01 for a, b in zip(legacy_lines, legacy_out)))
    check("legacy=True 路径与旧 Ocr.read 一致", same,
          f"{len(legacy_lines)} vs {len(legacy_out)}")
    check("legacy_ocr 单例", P.legacy_ocr() is legacy)

    # ---------------- 状态识别（ui_network 唯一事实源）
    import json

    idx = json.loads((FIX / "index.json").read_text(encoding="utf-8"))
    scr = next(s for s in idx["screens"] if s["name"] == "sell_page_0515")
    base_lines = [TextLine(text=ln["text"], score=ln["score"], box=(0, 0, 0, 0))
                  for ln in scr["ocr_baseline"]]
    res = p.state_from_lines(base_lines)
    check("状态识别命中 ui_network 节点", res.key == scr["perception_state"] == "tradehall_sell",
          f"{res.key} vs {scr['perception_state']}")
    leg = P.Perception(legacy=True).legacy_state(base_lines)
    check("legacy 状态识别 = ui_map 分类", leg.key == scr["legacy_state"] == "market",
          f"{leg.key} vs {scr['legacy_state']}")
    check("状态识别未知时返回 None", p.state_from_lines([]).key is None)

    # ---------------- 模板匹配（合成画布，验证注册名+尺度+整帧坐标）
    canvas = np.zeros((540, 960, 3), dtype=np.uint8)
    canvas[:] = (18, 18, 18)
    tpl = cv2.imread(str(ROOT / "assets/templates/btn_create.png"))
    s = 960 / 2560 * 1.0
    tw, th = int(tpl.shape[1] * s), int(tpl.shape[0] * s)
    tpl_s = cv2.resize(tpl, (tw, th), interpolation=cv2.INTER_AREA)
    cx, cy = int(0.68 * 960), int(0.82 * 540)
    x, y = cx - tw // 2, cy - th // 2
    canvas[y:y + th, x:x + tw] = tpl_s
    match = p.match(canvas, "ui.btn_create", threshold=0.6)
    ok = match is not None and abs(match.ncenter[0] - 0.68) < 0.03 and abs(match.ncenter[1] - 0.82) < 0.03
    check("模板注册名匹配（合成画布，归一化坐标）", ok,
          "未命中" if match is None else f"{match.ncenter} score={match.score:.2f}")
    roi_match = p.match(canvas, "ui.btn_create", roi=(0.5, 0.7, 0.9, 0.95), threshold=0.6)
    check("模板匹配支持 ROI 且坐标映射回整帧",
          roi_match is not None and abs(roi_match.ncenter[1] - 0.82) < 0.03,
          "未命中" if roi_match is None else str(roi_match.ncenter))

    # ---------------- 错误处理 / metrics
    check("空图像报错", _raises(lambda: P.Frame(np.zeros((0, 0, 3), dtype=np.uint8)), P.PerceptionError))
    m = p.metrics()
    check("metrics 字段齐全",
          {"ocr_calls", "cache_hits", "full_frame_calls", "roi_ocr_calls",
           "template_calls", "template_raw_calls", "ocr_p50_ms"} <= set(m), str(set(m)))

    failed = [c for c in CHECKS if not c[1]]
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    if failed:
        print("FAILED:", [c[0] for c in failed])
        return 1
    return 0


def _raises(fn, exc) -> bool:
    try:
        fn()
    except exc:
        return True
    except Exception:  # noqa: BLE001
        return False
    return False


if __name__ == "__main__":
    raise SystemExit(main())
