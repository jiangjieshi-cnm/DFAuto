# -*- coding: utf-8 -*-
"""统一感知层（L1，阶段 2）：Frame / OCR 单例 / ROI / 模板 / 状态识别。

设计（审计 §3.4 / §7 / §9 阶段 2）：
  * 一帧只截图一次：`Frame` 持有 ndarray，后续 OCR/模板/差分的所有调用复用同一帧；
  * OCR 引擎进程内单例（`RapidOCR` + `data/rapidocr_fast.yaml`，与旧 fastio 一致），
    不再出现多份引擎实例；`legacy=True` 时走旧 `ocr.Ocr`（默认配置）路径，保证旧栈行为不变；
  * ROI 用**语义名**从 `data/rois.json` 解析（`"production.list"`），
    `roi="full"` 是唯一允许的整帧识别入口；未校准 ROI 默认拒绝（不得用于可靠点击）；
  * 模板用注册名从 `data/templates/index.json` 解析，统一多尺度/灰度匹配入口；
  * 坐标：所有返回的 `TextLine.box` / `Match.box` 都是**整帧像素坐标**，
    同时提供 `nbox/ncenter`（归一化）；ROI 偏移在感知层内完成并测试覆盖，
    业务层不得把局部坐标当整帧坐标使用；
  * 状态识别：`data/ui_network.json` 为唯一事实源（require/negative/signature/min_hits/priority）；
    `ui_map.SCREENS` 仅保留为 legacy 兼容适配（`legacy=True`）；
  * 缓存：**内容寻址**（md5(crop)+scale+min_score）的 LRU，不按时间过期——
    同一像素内容结果确定，跨帧不会产生"过期缓存"；测量模式可关闭（`use_cache=False`）；
  * 计数：ocr_calls / cache_hits / full_frame_calls / template_calls 等，
    供性能验收与"整帧识别次数"证据。

兼容：
  * `legacy_ocr()` 返回旧 `Ocr` 单例（session/gui/app 使用）；
  * `templates.Templates` 保留旧 API，内部模板匹配入口统一走本模块；
  * `fastio.FastAgentIO` / `uinav.AgentIO` 的公开签名不变，内部改为调用本模块。
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

import cv2
import numpy as np

from dfauto.ocr import TextLine, norm_text

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"

__all__ = [
    "Frame", "Match", "StateResult", "PerceptionError", "Perception",
    "default", "legacy_ocr", "legacy_templates", "reset_default",
    "roi_names", "template_names",
]


class PerceptionError(RuntimeError):
    """感知层错误（ROI/模板未注册、未校准、图像无效等）。"""


# ---------------------------------------------------------------- 数据模型
@dataclass
class Frame:
    """一帧画面：截图只发生一次，OCR/模板/差分复用同一 ndarray。"""

    img: np.ndarray
    ts: float = field(default_factory=time.time)
    seq: int = 0
    source: str = ""

    @property
    def size(self) -> tuple[int, int]:
        h, w = self.img.shape[:2]
        return w, h

    @property
    def shape(self) -> tuple[int, int, int]:
        return self.img.shape  # type: ignore[return-value]

    def __post_init__(self) -> None:
        if self.img is None or getattr(self.img, "size", 0) == 0:
            raise PerceptionError("Frame 图像为空")


@dataclass
class Match:
    """模板命中：box 为整帧像素坐标；同时提供整帧归一化坐标。"""

    name: str
    score: float
    box: tuple[float, float, float, float]
    frame_size: tuple[int, int]

    @property
    def ncenter(self) -> tuple[float, float]:
        x0, y0, x1, y1 = self.box
        w, h = self.frame_size
        return (x0 + x1) / 2 / w, (y0 + y1) / 2 / h

    @property
    def nbox(self) -> tuple[float, float, float, float]:
        x0, y0, x1, y1 = self.box
        w, h = self.frame_size
        return x0 / w, y0 / h, x1 / w, y1 / h


@dataclass
class StateResult:
    """页面状态识别结果（key=None 表示无法判定）。"""

    key: str | None
    score: float
    confidence: float
    evidence: list[str] = field(default_factory=list)
    source: str = "ui_network"

    def __bool__(self) -> bool:
        return self.key is not None


# ---------------------------------------------------------------- 引擎单例
_ENGINE = None
_ENGINE_LOCK = threading.Lock()
_LEGACY_OCR = None
_LEGACY_LOCK = threading.Lock()


def _engine():
    """统一 OCR 引擎：进程内单例（fast 配置，与旧 fastio 相同）。"""
    global _ENGINE
    if _ENGINE is None:
        with _ENGINE_LOCK:
            if _ENGINE is None:
                from rapidocr_onnxruntime import RapidOCR

                cfg = DATA / "rapidocr_fast.yaml"
                try:
                    _ENGINE = RapidOCR(config_path=str(cfg)) if cfg.exists() else RapidOCR()
                except Exception:  # noqa: BLE001
                    _ENGINE = RapidOCR()
    return _ENGINE


def legacy_ocr():
    """旧 `ocr.Ocr` 单例（legacy 路径/旧 GUI 兼容使用）。"""
    global _LEGACY_OCR
    if _LEGACY_OCR is None:
        with _LEGACY_LOCK:
            if _LEGACY_OCR is None:
                from dfauto.ocr import Ocr

                _LEGACY_OCR = Ocr()
    return _LEGACY_OCR


# ---------------------------------------------------------------- ROI 注册表
class RoiRegistry:
    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else DATA / "rois.json"
        self.data: dict[str, dict] = {}
        if self.path.exists():
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            self.data = payload.get("rois", payload)

    def names(self) -> list[str]:
        return sorted(self.data)

    def get(self, name: str, *, allow_uncalibrated: bool = False) -> tuple[float, float, float, float]:
        if name == "full":
            return (0.0, 0.0, 1.0, 1.0)
        item = self.data.get(name)
        if item is None:
            raise PerceptionError(f"未注册的 ROI: {name!r}（data/rois.json）")
        roi = tuple(float(v) for v in item["roi"])
        if len(roi) != 4 or not (0.0 <= roi[0] < roi[2] <= 1.0 and 0.0 <= roi[1] < roi[3] <= 1.0):
            raise PerceptionError(f"ROI 非法: {name!r} -> {roi}")
        if not item.get("calibrated", False) and not allow_uncalibrated:
            raise PerceptionError(f"ROI 未校准，禁止用于识别/可靠点击: {name!r}")
        return roi  # type: ignore[return-value]

    def is_calibrated(self, name: str) -> bool:
        if name == "full":
            return True
        return bool(self.data.get(name, {}).get("calibrated", False))

    def calibration_report(self) -> dict[str, list[str]]:
        cal = [n for n, v in self.data.items() if v.get("calibrated")]
        unc = [n for n, v in self.data.items() if not v.get("calibrated")]
        return {"calibrated": sorted(cal), "uncalibrated": sorted(unc), "full": ["full"]}

    def anchors(self, scene: str | None = None) -> dict:
        """读 data/anchors.json；scene 为空返回全部。"""
        p = DATA / "anchors.json"
        if not p.exists():
            return {}
        payload = json.loads(p.read_text(encoding="utf-8"))
        scenes = payload.get("scenes", {})
        return scenes if scene is None else scenes.get(scene, {})


# ---------------------------------------------------------------- 模板注册表
class TemplateRegistry:
    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else DATA / "templates" / "index.json"
        self.items: dict[str, dict] = {}
        self.ui: dict[str, dict] = {}
        self.semantics: dict[str, list[str]] = {}
        if self.path.exists():
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            self.items = payload.get("item_templates", {})
            self.ui = payload.get("ui_templates", {})
            self.semantics = payload.get("semantics", {})

    def names(self) -> list[str]:
        return sorted(self.ui)

    def resolve(self, name: str) -> dict:
        """返回 {path, base_width, calibrated, kind, semantics}；支持注册名/相对路径/绝对路径。"""
        if name in self.ui:
            return dict(self.ui[name], kind="ui")
        if name in self.items:
            item = self.items[name]
            path = item.get("native")
            return {"path": path, "base_width": None, "calibrated": bool(item.get("calibrated", True)),
                    "kind": "item", "semantics": item.get("semantics", [])}
        p = Path(name)
        if not p.is_absolute():
            p = ROOT / p
        if p.exists():
            return {"path": str(p), "base_width": None, "calibrated": True,
                    "kind": "file", "semantics": []}
        raise PerceptionError(f"未注册的模板: {name!r}（data/templates/index.json）")

    def for_semantic(self, semantic: str) -> list[str]:
        return list(self.semantics.get(semantic, []))


# ---------------------------------------------------------------- 状态图（ui_network）
class StateGraph:
    def __init__(self, path: Path | None = None, nodes: dict | None = None) -> None:
        self.path = Path(path) if path else DATA / "ui_network.json"
        self.nodes: dict[str, dict] = {}
        if nodes is not None:
            self.nodes = nodes
        elif self.path.exists():
            self.nodes = json.loads(self.path.read_text(encoding="utf-8")).get("nodes", {})

    def classify(self, lines: Iterable[TextLine]) -> StateResult:
        blob = "".join(norm_text(ln.text) for ln in lines)
        best_key: tuple[int, int] = (-1, -1)
        best: StateResult | None = None
        for name, node in self.nodes.items():
            req = [norm_text(t) for t in node.get("require", [])]
            if req and not all(t and t in blob for t in req):
                continue
            neg = [norm_text(t) for t in node.get("negative", [])]
            if neg and any(t and t in blob for t in neg):
                continue
            toks = [norm_text(t) for t in node.get("signature", [])]
            if not toks:
                continue
            hits = sum(1 for t in toks if t and t in blob)
            if hits < int(node.get("min_hits", 1)):
                continue
            key = (hits, int(node.get("priority", 0)))
            if key > best_key:
                best_key = key
                ev = [t for t in toks if t and t in blob]
                best = StateResult(name, float(hits), min(1.0, hits / max(1, len(toks))), ev)
        return best or StateResult(None, 0.0, 0.0, [])


# ---------------------------------------------------------------- 模板匹配器（旧 API 兼容）
class TemplateMatcher:
    """与旧 `templates.Templates` 兼容的匹配器；实际匹配入口统一在 Perception.match_raw。"""

    def __init__(self, perception: "Perception") -> None:
        self._p = perception

    def match(self, frame: np.ndarray, semantic: str, *, threshold: float = 0.70,
              scale_span: tuple[float, float, float] = (0.85, 1.0, 1.16),
              max_hits: int = 3) -> list[Match]:
        hits: list[Match] = []
        for name in self._p.templates.for_semantic(semantic):
            entry = self._p.templates.resolve(name)
            base = entry.get("base_width") or 2560
            factor = frame.shape[1] / max(base, 1)
            scales = tuple(s * factor for s in scale_span)
            hit = self._p.match(frame, name, roi="full", threshold=threshold, scales=scales,
                                _raw_entry=entry)
            if hit is not None:
                hits.append(hit)
        hits.sort(key=lambda m: -m.score)
        return hits[:max_hits]

    def find(self, frame: np.ndarray, semantic: str, **kw) -> Match | None:
        hits = self.match(frame, semantic, **kw)
        return hits[0] if hits else None

    def detect_actions(self, frame: np.ndarray, threshold: float = 0.70,
                       semantics: tuple[str, ...] = ("craft", "replenish", "abort", "continue"),
                       ) -> list[Match]:
        hits: list[Match] = []
        for sem in semantics:
            hits.extend(self.match(frame, sem, threshold=threshold))
        hits.sort(key=lambda m: -m.score)
        return hits


# ---------------------------------------------------------------- Perception
def _as_image(frame_or_img) -> np.ndarray:
    if isinstance(frame_or_img, Frame):
        return frame_or_img.img
    if isinstance(frame_or_img, np.ndarray):
        return frame_or_img
    raise PerceptionError(f"需要 Frame 或 ndarray，收到 {type(frame_or_img)!r}")


class Perception:
    def __init__(self, *, legacy: bool = False, cache: bool = True, cache_size: int = 64,
                 roi_path: Path | None = None, template_index: Path | None = None,
                 state_path: Path | None = None) -> None:
        self.legacy = bool(legacy)
        self.cache_enabled = bool(cache)
        self.cache_size = max(1, int(cache_size))
        self.rois = RoiRegistry(roi_path)
        self.templates = TemplateRegistry(template_index)
        self._state_graph = StateGraph(state_path)
        self._cache: OrderedDict[str, list[TextLine]] = OrderedDict()
        self._matcher = TemplateMatcher(self)
        self.reset_metrics()

    # ------------------------------------------------------------ 计数器
    def reset_metrics(self) -> None:
        self._m = {
            "ocr_calls": 0, "cache_hits": 0, "cache_misses": 0,
            "full_frame_calls": 0, "roi_ocr_calls": 0, "legacy_ocr_calls": 0,
            "template_calls": 0, "template_raw_calls": 0,
            "ocr_ms": [], "template_ms": [],
        }

    def metrics(self) -> dict[str, Any]:
        m = self._m
        ocr_ms = m["ocr_ms"]
        tpl_ms = m["template_ms"]

        def _pct(xs: list[float], q: float) -> float | None:
            if not xs:
                return None
            xs2 = sorted(xs)
            idx = min(len(xs2) - 1, max(0, int(round(q * (len(xs2) - 1)))))
            return round(xs2[idx], 1)

        return {
            "ocr_calls": m["ocr_calls"], "cache_hits": m["cache_hits"],
            "cache_misses": m["cache_misses"],
            "full_frame_calls": m["full_frame_calls"], "roi_ocr_calls": m["roi_ocr_calls"],
            "legacy_ocr_calls": m["legacy_ocr_calls"],
            "template_calls": m["template_calls"], "template_raw_calls": m["template_raw_calls"],
            "ocr_p50_ms": _pct(ocr_ms, 0.5), "ocr_p95_ms": _pct(ocr_ms, 0.95),
            "template_p50_ms": _pct(tpl_ms, 0.5),
            "cache_enabled": self.cache_enabled, "legacy": self.legacy,
        }

    # ------------------------------------------------------------ Frame
    def frame(self, img: np.ndarray, *, source: str = "") -> Frame:
        return Frame(img=img, source=source)

    def capture(self, controller) -> Frame:
        """从 Controller 抓一帧（整个感知流程只调用一次 capture）。"""
        img = controller.capture()
        fr = Frame(img=img, source="controller")
        return fr

    # ------------------------------------------------------------ ROI
    def roi(self, ref: str | Sequence[float], *, allow_uncalibrated: bool = False):
        if isinstance(ref, str):
            return self.rois.get(ref, allow_uncalibrated=allow_uncalibrated)
        if isinstance(ref, (tuple, list)) and len(ref) == 4:
            roi = tuple(float(v) for v in ref)
            if not (0.0 <= roi[0] < roi[2] <= 1.0 and 0.0 <= roi[1] < roi[3] <= 1.0):
                raise PerceptionError(f"ROI 非法: {roi}")
            return roi
        raise PerceptionError(f"ROI 需要名称或 (x0,y0,x1,y1)，收到 {ref!r}")

    def crop(self, frame_or_img, roi="full", *, allow_uncalibrated: bool = False):
        """返回 (crop, norm_roi, (ox, oy))；ox/oy 为整帧像素偏移。"""
        img = _as_image(frame_or_img)
        norm = self.roi(roi, allow_uncalibrated=allow_uncalibrated)
        h, w = img.shape[:2]
        x0, y0, x1, y1 = norm
        px0, py0, px1, py1 = int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h)
        crop = img[py0:py1, px0:px1]
        if crop.size == 0:
            raise PerceptionError(f"ROI 裁剪为空: {roi} -> {norm}")
        return crop, norm, (px0, py0)

    def anchor(self, scene: str, point: str, *, allow_uncalibrated: bool = False) -> tuple[float, float]:
        """按 scene/point 从 data/anchors.json 取归一化锚点；未校准默认拒绝。"""
        scenes = self.rois.anchors()
        node = (scenes.get(scene) or {}).get("points", {}).get(point)
        if node is None:
            raise PerceptionError(f"未注册的锚点: {scene}.{point}")
        if not node.get("calibrated", False) and not allow_uncalibrated:
            raise PerceptionError(f"锚点未校准，禁止用于可靠点击: {scene}.{point}")
        return float(node["x"]), float(node["y"])

    # ------------------------------------------------------------ OCR
    def _cache_key(self, crop: np.ndarray, scale: float, min_score: float) -> str:
        raw = crop.tobytes() + f"|{scale}|{min_score}".encode()
        return hashlib.md5(raw).hexdigest()

    def ocr(self, frame_or_img, roi: str | Sequence[float] = "full", scale: float | None = None,
            min_score: float = 0.35, *, use_cache: bool | None = None,
            allow_uncalibrated: bool = False, legacy: bool | None = None) -> list[TextLine]:
        """ROI OCR；返回整帧像素坐标 TextLine（默认 roi='full' 为**显式**整帧）。"""
        use_legacy = self.legacy if legacy is None else legacy
        if use_legacy:
            return self.legacy_read(frame_or_img, roi=None if roi == "full" else roi,
                                    scale=scale or 1.0, min_score=min_score)
        img = _as_image(frame_or_img)
        crop, _norm, (ox, oy) = self.crop(img, roi, allow_uncalibrated=allow_uncalibrated)
        s = 1.0 if scale is None else float(scale)
        cache_on = self.cache_enabled if use_cache is None else bool(use_cache)
        key = self._cache_key(crop, s, min_score)
        if cache_on and key in self._cache:
            self._m["cache_hits"] += 1
            return list(self._cache[key])
        self._m["cache_misses"] += 1
        t0 = time.time()
        eng = _engine()
        src = crop
        if s != 1.0:
            src = cv2.resize(crop, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC)
        res, _ = eng(src)
        lines: list[TextLine] = []
        for item in res or []:
            box, text, score = item[0], item[1], float(item[2])
            if score < min_score or not str(text).strip():
                continue
            xs = [p[0] / s + ox for p in box]
            ys = [p[1] / s + oy for p in box]
            lines.append(TextLine(text=str(text).strip(), raw=str(text), score=score,
                                  box=(min(xs), min(ys), max(xs), max(ys))))
        lines.sort(key=lambda ln: (round(ln.box[1] / 12), ln.box[0]))
        self._m["ocr_calls"] += 1
        self._m["ocr_ms"].append((time.time() - t0) * 1000)
        if isinstance(roi, str) and roi == "full":
            self._m["full_frame_calls"] += 1
        else:
            self._m["roi_ocr_calls"] += 1
        if cache_on:
            self._cache[key] = list(lines)
            while len(self._cache) > self.cache_size:
                self._cache.popitem(last=False)
        return lines

    def legacy_read(self, frame_or_img, roi=None, scale: float = 1.0,
                    min_score: float = 0.35) -> list[TextLine]:
        """legacy=True 回退路径：与旧 `Ocr.read` 完全一致（默认引擎、无内容缓存）。"""
        img = _as_image(frame_or_img)
        self._m["legacy_ocr_calls"] += 1
        self._m["ocr_calls"] += 1
        return legacy_ocr().read(img, roi=roi, scale=scale, min_score=min_score)

    def texts(self, lines: Iterable[TextLine]) -> list[str]:
        return [ln.text for ln in lines]

    def ocr_dicts(self, frame_or_img, roi: str | Sequence[float] = "full",
                  scale: float | None = None, min_score: float = 0.35, *,
                  use_cache: bool | None = None) -> list[dict]:
        """OCR 并以旧 `fastio.ocr()` 的 dict 格式返回（整帧归一化坐标）。

        供旧业务调用方（sellflow 等）在迁移期使用：识别仍由 Perception 统一执行，
        调用方只消费 dict，避免局部坐标被误用（x/y/w/h 均为整帧归一化值）。
        """
        img = _as_image(frame_or_img)
        h, w = img.shape[:2]
        got = self.ocr(img, roi=roi, scale=scale, min_score=min_score, use_cache=use_cache)
        out = []
        for ln in got:
            bx0, by0, bx1, by1 = ln.box
            out.append({"text": ln.text, "score": round(float(ln.score), 2),
                        "x": round((bx0 + bx1) / 2 / w, 4),
                        "y": round((by0 + by1) / 2 / h, 4),
                        "w": round((bx1 - bx0) / w, 4),
                        "h": round((by1 - by0) / h, 4)})
        return out

    def blob(self, lines: Iterable[TextLine]) -> str:
        return "".join(norm_text(ln.text) for ln in lines)

    # ------------------------------------------------------------ 模板
    def match_raw(self, img: np.ndarray, tpl, *, threshold: float = 0.75,
                  scales: Sequence[float] = (1.0,), max_hits: int = 1) -> list[dict]:
        """模板匹配唯一底层入口：返回 [{score, box:(x0,y0,x1,y1)}]（img 像素坐标，降序）。

        max_hits=1（默认）取每尺度最佳位置；max_hits>1 时收集所有 ≥threshold 的峰，
        供出售页网格滑窗等需要多命中的旧调用方使用（统一入口，避免业务层直接 matchTemplate）。
        """
        if img is None or getattr(img, "size", 0) == 0:
            return []
        if isinstance(tpl, (str, Path)):
            tpl_img = cv2.imread(str(tpl), cv2.IMREAD_GRAYSCALE)
        else:
            tpl_img = tpl
        if tpl_img is None or getattr(tpl_img, "size", 0) == 0:
            return []
        if tpl_img.ndim == 3:
            tpl_img = cv2.cvtColor(tpl_img, cv2.COLOR_BGR2GRAY)
        scr = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
        self._m["template_raw_calls"] += 1
        out: list[dict] = []
        for s in scales:
            t = tpl_img
            if s != 1.0:
                w = max(1, int(round(tpl_img.shape[1] * s)))
                h = max(1, int(round(tpl_img.shape[0] * s)))
                t = cv2.resize(tpl_img, (w, h), interpolation=cv2.INTER_AREA)
            th, tw = t.shape[:2]
            if th > scr.shape[0] or tw > scr.shape[1]:
                continue
            res = cv2.matchTemplate(scr, t, cv2.TM_CCOEFF_NORMED)
            if max_hits == 1:
                _, maxv, _, maxloc = cv2.minMaxLoc(res)
                if maxv >= threshold:
                    x, y = maxloc
                    out.append({"score": float(maxv),
                                "box": (float(x), float(y), float(x + tw), float(y + th))})
            else:
                ys, xs = np.where(res >= threshold)
                for yy, xx in zip(ys.tolist(), xs.tolist()):
                    out.append({"score": float(res[yy, xx]),
                                "box": (float(xx), float(yy), float(xx + tw), float(yy + th))})
        out.sort(key=lambda d: -d["score"])
        return out[:max_hits] if max_hits > 0 else out

    def match(self, frame_or_img, template: str, *, roi: str | Sequence[float] = "full",
              threshold: float = 0.75, scales: Sequence[float] | None = None,
              allow_uncalibrated: bool = False, _raw_entry: dict | None = None) -> Match | None:
        img = _as_image(frame_or_img)
        entry = _raw_entry or self.templates.resolve(template)
        if not entry.get("calibrated", True) and not allow_uncalibrated:
            raise PerceptionError(f"模板未校准，禁止使用: {template!r}")
        path = entry["path"]
        if not Path(str(path)).is_absolute():
            path = ROOT / str(path)
        if not Path(str(path)).exists():
            return None
        crop, _norm, (ox, oy) = self.crop(img, roi, allow_uncalibrated=allow_uncalibrated)
        if scales is None:
            base = entry.get("base_width")
            if base:
                # 基准宽度按**整帧**宽度换算（ROI 只缩小搜索范围，不改变模板尺度）
                factor = img.shape[1] / max(float(base), 1.0)
                scales = tuple(f * factor for f in (0.85, 1.0, 1.16))
            else:
                scales = (1.0,)
        t0 = time.time()
        hits = self.match_raw(crop, path, threshold=threshold, scales=scales)
        self._m["template_calls"] += 1
        self._m["template_ms"].append((time.time() - t0) * 1000)
        if not hits:
            return None
        best = hits[0]
        x0, y0, x1, y1 = best["box"]
        return Match(template, best["score"], (x0 + ox, y0 + oy, x1 + ox, y1 + oy), img.shape[1::-1])

    def find(self, frame_or_img, template: str, **kw) -> Match | None:
        return self.match(frame_or_img, template, **kw)

    def templates_matcher(self) -> TemplateMatcher:
        return self._matcher

    # ------------------------------------------------------------ 状态
    def state_from_lines(self, lines: Iterable[TextLine], *,
                         graph: StateGraph | None = None) -> StateResult:
        g = graph or self._state_graph
        return g.classify(lines)

    def legacy_state(self, lines: Iterable[TextLine]) -> StateResult:
        """ui_map.SCREENS 兼容分类（legacy=True 时使用）。"""
        from dfauto import ui_map

        key, score = ui_map.classify([ln.text for ln in lines])
        return StateResult(key if key != "unknown" else None, float(score),
                           min(1.0, float(score) / 3.0), [], source="ui_map_legacy")

    def state(self, frame_or_img=None, *, lines: Iterable[TextLine] | None = None,
              roi: str | Sequence[float] = "full", scale: float | None = None) -> StateResult:
        if lines is not None:
            return self.legacy_state(lines) if self.legacy else self.state_from_lines(lines)
        img = _as_image(frame_or_img)
        got = self.ocr(img, roi=roi, scale=scale)
        return self.legacy_state(got) if self.legacy else self.state_from_lines(got)


# ---------------------------------------------------------------- 单例入口
_DEFAULT: Perception | None = None
_DEFAULT_LOCK = threading.Lock()


def default() -> Perception:
    global _DEFAULT
    if _DEFAULT is None:
        with _DEFAULT_LOCK:
            if _DEFAULT is None:
                _DEFAULT = Perception()
    return _DEFAULT


def reset_default() -> None:
    """仅测试用：重建默认单例。"""
    global _DEFAULT
    with _DEFAULT_LOCK:
        _DEFAULT = None


def legacy_templates():
    """旧 `templates.Templates` 的等价入口（内部统一走 Perception.match_raw）。"""
    from dfauto.templates import Templates

    return Templates()


def roi_names() -> list[str]:
    return default().rois.names()


def template_names() -> list[str]:
    return default().templates.names()
