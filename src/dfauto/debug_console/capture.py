"""Read-only capture adapter for the Debug Console.

Reuses GameSession.shot / Perception.ocr / StateGraph / recognize_page. It never
calls click/key/wheel and is safe to inject with a fake frame provider in tests.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Iterable

import numpy as np

from dfauto import config as config_mod
from dfauto.facility_info import read_facility_info
from dfauto.ocr import TextLine
from dfauto.perception import Perception, default as default_perception
from dfauto.stage6_validation import recognize_page

from .model import DebugSnapshot, RoiOverlay, TemplateHit


class DebugCapture:
    def __init__(self, cfg: dict | None = None, *, perception: Perception | None = None,
                 session: Any = None, frame_provider: Callable[[], np.ndarray] | None = None):
        self.cfg = cfg or config_mod.load()
        self.perception = perception or default_perception()
        self.session = session
        self.frame_provider = frame_provider

    # ---------------------------------------------------------------- frames
    def _frame(self) -> np.ndarray:
        if self.frame_provider is not None:
            img = self.frame_provider()
        else:
            if self.session is None:
                from dfauto.session import GameSession

                self.session = GameSession(self.cfg, dry_run=True)
            if not self.session.ensure_window():
                raise RuntimeError("未找到《三角洲行动》游戏窗口；请保持窗口化并置于桌面内")
            frame = self.session.shot()
            img = frame.img
        if img is None or getattr(img, "size", 0) == 0:
            raise RuntimeError("截图失败：空帧")
        return img

    def _rois(self) -> list[RoiOverlay]:
        out: list[RoiOverlay] = []
        for name in self.perception.rois.names():
            try:
                box = self.perception.rois.get(name, allow_uncalibrated=True)
                out.append(RoiOverlay(name, tuple(box), self.perception.rois.is_calibrated(name)))
            except Exception:  # noqa: BLE001
                continue
        return out

    def scan_templates(self, image: np.ndarray, semantic: str) -> list[TemplateHit]:
        """Read-only single semantic template scan; returns zero or one hit."""
        try:
            hits = self.perception.templates_matcher().match(image, semantic)
        except Exception:  # noqa: BLE001
            return []
        return [TemplateHit(semantic=semantic, template=str(h.template),
                            score=float(h.score), box=tuple(h.box))
                for h in (hits or [])]

    # ---------------------------------------------------------------- capture
    def capture_once(self, *, roi: str = "full",
                     template_semantic: str | None = None) -> DebugSnapshot:
        t0 = time.time()
        image = self._frame()
        capture_ms = (time.time() - t0) * 1000

        t1 = time.time()
        lines: list[TextLine] = list(self.perception.ocr(image, roi=roi, use_cache=False))
        ocr_ms = (time.time() - t1) * 1000

        t2 = time.time()
        state = recognize_page(self.perception, lines)
        state_ms = (time.time() - t2) * 1000

        facility = None
        if str(getattr(state, "state", "") or "").startswith("facility_"):
            title_lines: list[TextLine] = []
            try:
                title_lines = list(self.perception.ocr(
                    image, roi="facility_detail.title", use_cache=False))
            except Exception:  # noqa: BLE001
                pass
            facility = read_facility_info(lines, title_lines=title_lines)

        templates: list[TemplateHit] = []
        if template_semantic:
            templates = self.scan_templates(image, template_semantic)

        return DebugSnapshot(
            image=image, lines=lines, state=state, rois=self._rois(),
            template_hits=templates, facility=facility,
            capture_ms=capture_ms, ocr_ms=ocr_ms, state_ms=state_ms,
            frame_id=time.strftime("%H%M%S"),
        )
