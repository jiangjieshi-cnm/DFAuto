"""Debug Console GUI smoke tests with a fake capture; no game/OCR/real input."""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.debug_console.model import RoiOverlay, TemplateHit, make_snapshot  # noqa: E402
from dfauto.debug_console.ui import DebugConsole  # noqa: E402
from dfauto.ocr import TextLine  # noqa: E402
from dfauto.perception import Perception  # noqa: E402
from dfauto.stage6_validation import recognize_page  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))


class FakeCapture:
    def __init__(self, snap):
        self.snap = snap
        self.calls = 0
        self.template_calls = 0

    def capture_once(self, **kwargs):
        self.calls += 1
        return self.snap

    def scan_templates(self, image, semantic):
        self.template_calls += 1
        return [TemplateHit(semantic, "ui.btn_create", 0.88, (650, 420, 720, 470))]


def wait_until(app, pred, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        app.update()
        if pred():
            return True
        time.sleep(0.05)
    return False


def main() -> int:
    img = np.zeros((540, 960, 3), dtype=np.uint8)
    p = Perception(cache=False)
    lines = [TextLine("技术中心", 1.0, (10, 20, 100, 40)),
             TextLine("制造", 1.0, (110, 20, 160, 40))]
    st = recognize_page(p, lines)
    snap = make_snapshot(img, lines, st,
                         rois=[RoiOverlay("facility_detail.title", (0.6, 0.08, 0.95, 0.26), True)],
                         capture_ms=5, ocr_ms=6, state_ms=1)
    cap = FakeCapture(snap)
    app = None
    try:
        app = DebugConsole({"automation": {"dry_run": True}}, capture=cap)
        app.update()
        check("窗口创建", bool(app.winfo_exists()))
        check("标题", app.title().startswith("DFAuto Debug Console"))
        check("工具栏按钮已布局",
              all(app.btn_capture.winfo_manager() and app.btn_live.winfo_manager()
                  and app.btn_save.winfo_manager() for _ in [0]))
        check("只读无业务按钮", not hasattr(app, "btn_buy") and not hasattr(app, "btn_sell"))
        app.on_capture()
        check("截图请求入后台", app._busy is True)
        check("异步快照到达", wait_until(app, lambda: app.snapshot is not None))
        check("状态面板含 facility_tech", "facility_tech" in app.state_text.get("1.0", "end"))
        check("OCR 行显示", len(app.ocr_tree.get_children()) == 2,
              str(len(app.ocr_tree.get_children())))
        check("ROI 列表显示", len(app.roi_tree.get_children()) == 1)
        check("单次截图调用", cap.calls == 1, str(cap.calls))

        # manual ROI: apply valid, reject invalid, reset
        app._selected_roi = "facility_detail.title"
        for var, val in zip(app.roi_vars, ("0.10", "0.20", "0.30", "0.40")):
            var.set(val)
        app.on_apply_roi()
        check("手动 ROI 内存生效", app._draft_rois.get("facility_detail.title") ==
              (0.1, 0.2, 0.3, 0.4), str(app._draft_rois))
        app.roi_vars[0].set("-0.1")
        app.on_apply_roi()
        check("非法 ROI 不被接受", app._draft_rois["facility_detail.title"] ==
              (0.1, 0.2, 0.3, 0.4))
        app.on_reset_roi()
        check("ROI 恢复", "facility_detail.title" not in app._draft_rois)

        app.on_template_scan()
        check("模板扫描完成", wait_until(app, lambda: len(app.template_tree.get_children()) == 1))
        check("模板命中显示", len(app.template_tree.get_children()) == 1)
        check("模板扫描调用一次", cap.template_calls == 1, str(cap.template_calls))
        check("日志非空", len(app.log_text.get("1.0", "end").strip()) > 0)
        check("干跑配置未被修改", app.cfg["automation"]["dry_run"] is True)
        app.on_close()
        check("关闭标志", app._closing is True)
    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("GUI 冒烟异常", False, f"{type(exc).__name__}: {exc}")
    finally:
        if app is not None and not getattr(app, "_closing", False):
            try:
                app.on_close()
            except Exception:  # noqa: BLE001
                pass

    failed = [c for c in CHECKS if not c[1]]
    print(f"[test_debug_console_gui] {len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
