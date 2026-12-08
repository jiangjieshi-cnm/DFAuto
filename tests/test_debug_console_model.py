"""Debug Console pure model/capture tests (no GUI, no real game)."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.debug_console.capture import DebugCapture  # noqa: E402
from dfauto.debug_console.model import (  # noqa: E402
    DebugSnapshot, RoiOverlay, TemplateHit, make_snapshot,
)
from dfauto.ocr import TextLine  # noqa: E402
from dfauto.perception import Perception  # noqa: E402
from dfauto.stage6_validation import recognize_page  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))


def line(text: str, box=(10, 20, 100, 40)) -> TextLine:
    return TextLine(text, 1.0, box)


def main() -> int:
    img = np.zeros((540, 960, 3), dtype=np.uint8)
    p = Perception(cache=False)
    lines = [line("技术中心"), line("制造")]
    state = recognize_page(p, lines)
    rois = [RoiOverlay("facility_detail.title", (0.6, 0.08, 0.95, 0.26), True)]
    tpl = [TemplateHit("craft", "ui.btn_create", 0.91, (650, 420, 720, 470))]
    snap = make_snapshot(img, lines, state, rois=rois, templates=tpl,
                         capture_ms=12.5, ocr_ms=34.5, state_ms=1.2, frame_id="f1")
    check("snapshot 形状", snap.shape == (960, 540), str(snap.shape))
    check("state_name", snap.state_name == "facility_tech", snap.state_name)
    check("confidence 数值", isinstance(snap.confidence, float))
    check("OCR 行数", len(snap.ocr_rows()) == 2)
    check("OCR 坐标归一化", 0 <= snap.ocr_rows()[0]["center_norm"][0] <= 1,
          str(snap.ocr_rows()[0]))
    check("ROI 映射保留", snap.rois[0].name == "facility_detail.title" and snap.rois[0].calibrated)
    check("模板中心", snap.template_hits[0].center == (685.0, 445.0), str(snap.template_hits[0].center))
    d = snap.to_dict()
    check("to_dict 无 numpy 图片", "image" not in d and d["shape"] == [960, 540])
    check("to_dict lines 可序列化", json.dumps(d, ensure_ascii=False) != "")
    check("to_dict metrics", d["metrics"]["capture_ms"] == 12.5)

    unknown = make_snapshot(img, [], recognize_page(p, []))
    check("无文本 UNKNOWN", unknown.state_name == "UNKNOWN" and bool(unknown.unknown_reasons),
          unknown.state_name)
    check("unknown_reasons 非空", any("OCR" in x or "状态" in x or "文本" in x
                                     for x in unknown.unknown_reasons),
          str(unknown.unknown_reasons))

    class FakeP(Perception):
        def __init__(self):
            super().__init__(cache=False)
            self.fake_lines = lines

        def ocr(self, frame_or_img, roi="full", scale=None, **kw):
            return list(self.fake_lines)

    fp = FakeP()
    cap = DebugCapture({"automation": {"dry_run": True}}, perception=fp,
                       frame_provider=lambda: img)
    cs = cap.capture_once()
    check("DebugCapture 帧/状态", cs.state_name == "facility_tech" and cs.shape == (960, 540),
          cs.state_name)
    # 断言「采集覆盖了注册表里的全部 ROI」，不写死数量（实机每加一个 ROI 就会变）
    want_rois = len(p.rois.names())
    check("DebugCapture ROI 列表", len(cs.rois) == want_rois,
          f"{len(cs.rois)} vs {want_rois}")
    check("DebugCapture 模板无命中安全", cap.scan_templates(img, "craft") == [])
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        png, js = cs.save(Path(td))
        check("保存 PNG", png.exists() and png.stat().st_size > 0)
        check("保存 JSON", js.exists() and json.loads(js.read_text(encoding="utf-8"))["shape"] == [960, 540])

    failed = [c for c in CHECKS if not c[1]]
    print(f"[test_debug_console_model] {len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
