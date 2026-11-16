"""Pure data model for the Debug Console; no Tk/OCR/window dependencies."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np

from dfauto.facility_info import FacilityInfo
from dfauto.ocr import TextLine
from dfauto.stage6_validation import RecognitionResult


@dataclass(frozen=True)
class RoiOverlay:
    name: str
    box: tuple[float, float, float, float]
    calibrated: bool


@dataclass(frozen=True)
class TemplateHit:
    semantic: str
    template: str
    score: float
    box: tuple[float, float, float, float]

    @property
    def center(self) -> tuple[float, float]:
        x0, y0, x1, y1 = self.box
        return ((x0 + x1) / 2, (y0 + y1) / 2)


@dataclass
class DebugSnapshot:
    """One read-only observation of the game."""

    image: np.ndarray
    ts: float = field(default_factory=time.time)
    frame_id: str = ""
    lines: list[TextLine] = field(default_factory=list)
    state: RecognitionResult | None = None
    rois: list[RoiOverlay] = field(default_factory=list)
    template_hits: list[TemplateHit] = field(default_factory=list)
    facility: FacilityInfo | None = None
    capture_ms: float = 0.0
    ocr_ms: float = 0.0
    state_ms: float = 0.0
    source: str = "DebugCapture"

    # ---------------------------------------------------------------- view helpers
    @property
    def shape(self) -> tuple[int, int]:
        if self.image is None:
            return (0, 0)
        return (int(self.image.shape[1]), int(self.image.shape[0]))

    @property
    def state_name(self) -> str:
        return str(getattr(self.state, "state", None) or "UNKNOWN")

    @property
    def confidence(self) -> float:
        return float(getattr(self.state, "confidence", 0.0) or 0.0)

    @property
    def unknown_reasons(self) -> list[str]:
        out = list(getattr(self.state, "unknown_reasons", ()) or ())
        if self.facility is not None:
            out += [f"facility.{x}=UNKNOWN" for x in (self.facility.unknown_fields or [])]
        return out

    @property
    def warnings(self) -> list[str]:
        return list(getattr(self.state, "warnings", ()) or ())

    def ocr_rows(self) -> list[dict[str, Any]]:
        out = []
        for ln in self.lines:
            x0, y0, x1, y1 = (float(v) for v in ln.box)
            out.append({"text": str(ln.text), "score": float(ln.score),
                        "box": [x0, y0, x1, y1],
                        "center_norm": [round((x0 + x1) / 2 / max(1, self.shape[0]), 4),
                                        round((y0 + y1) / 2 / max(1, self.shape[1]), 4)]})
        return out

    def to_dict(self, *, include_lines: bool = True) -> dict[str, Any]:
        d: dict[str, Any] = {
            "ts": self.ts,
            "frame_id": self.frame_id,
            "shape": list(self.shape),
            "state": self.state.as_dict() if self.state is not None else None,
            "state_name": self.state_name,
            "confidence": self.confidence,
            "unknown_reasons": self.unknown_reasons,
            "warnings": self.warnings,
            "facility": self.facility.as_dict() if self.facility is not None else None,
            "rois": [{"name": r.name, "box": list(r.box), "calibrated": r.calibrated}
                     for r in self.rois],
            "template_hits": [{"semantic": t.semantic, "template": t.template,
                               "score": t.score, "box": list(t.box),
                               "center": list(t.center)}
                              for t in self.template_hits],
            "metrics": {"capture_ms": round(self.capture_ms, 1),
                        "ocr_ms": round(self.ocr_ms, 1),
                        "state_ms": round(self.state_ms, 1)},
            "source": self.source,
        }
        if include_lines:
            d["lines"] = self.ocr_rows()
        return d

    def save(self, out_dir: str | Path, *, prefix: str = "debug") -> tuple[Path, Path]:
        """Save PNG + JSON evidence; never touches config/production ROIs."""
        import cv2

        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        base = out / f"{prefix}_{stamp}"
        png = base.with_suffix(".png")
        js = base.with_suffix(".json")
        if self.image is not None:
            cv2.imwrite(str(png), self.image)
        js.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
                      encoding="utf-8")
        return png, js


def _box_tuple(box: Sequence[float]) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = (float(v) for v in box)
    return (x0, y0, x1, y1)


def make_snapshot(image: np.ndarray, lines: Iterable[TextLine],
                  state: RecognitionResult | None, *,
                  rois: Iterable[RoiOverlay] = (),
                  templates: Iterable[TemplateHit] = (),
                  facility: FacilityInfo | None = None,
                  capture_ms: float = 0.0, ocr_ms: float = 0.0,
                  state_ms: float = 0.0, frame_id: str = "",
                  source: str = "DebugCapture") -> DebugSnapshot:
    return DebugSnapshot(
        image=image, ts=time.time(), frame_id=frame_id, lines=list(lines),
        state=state, rois=list(rois), template_hits=list(templates), facility=facility,
        capture_ms=capture_ms, ocr_ms=ocr_ms, state_ms=state_ms, source=source,
    )
