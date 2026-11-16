"""DFAuto Debug Console: read-only visual debugger for the existing perception stack.

This package is intentionally independent from ``gui.py`` and does not import the
automation/control path. It only observes:
  GameSession.shot -> Perception.ocr/state_from_lines -> recognize_page
  -> ROI registry / template matches / facility info.
"""
from .model import DebugSnapshot, RoiOverlay, TemplateHit
from .capture import DebugCapture

__all__ = ["DebugSnapshot", "RoiOverlay", "TemplateHit", "DebugCapture"]
