"""RapidOCR 封装：整帧 / ROI 识别，关键词检索，数字与倒计时解析.

设计要点:
  * 模型只加载一次（首次约 0.7s），之后单帧 0.7~1.5s（960x540 实测）。
  * 只识别 ROI 可显著提速；坐标一律返回"相对传入原图"的像素框。
  * 文本检索默认同时尝试原文与去空格/全角归一后的文本, 便于游戏内 "高级燃料" / "高级 燃料" 都能命中。
"""
from __future__ import annotations

import os
import re
import threading
import unicodedata
from dataclasses import dataclass
from typing import Iterable, Sequence

# onnxruntime + openblas 默认会各自开满线程；在长跑里高频调用时偶发原生崩溃
# （2026-11-22 13:10 实跑段错误 exit 139）。进程还没起线程时限制为单线程，
# 既降崩溃风险也更稳（OCR 本身是串行的，多线程收益很小）。
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_k, "1")

import cv2
import numpy as np

__all__ = ["TextLine", "Ocr", "Box", "norm_text", "parse_int", "parse_duration"]

Box = tuple[float, float, float, float]  # x0, y0, x1, y1


def norm_text(s: str) -> str:
    """归一化: 全角->半角, 去空白, 去常见分隔符, 小写."""
    s = unicodedata.normalize("NFKC", s or "")
    s = re.sub(r"\s+", "", s)
    s = s.replace("×", "x").replace("*", "").replace("·", "")
    return s.lower()


def parse_int(text: str | None) -> int | None:
    """从 OCR 文本解析整数金额/数量: '16,369'->16369, '1.2万'->12000, '3w'->30000."""
    if not text:
        return None
    t = unicodedata.normalize("NFKC", text)
    t = t.replace(",", "").replace("，", "").replace(" ", "")
    m = re.search(r"(\d+(?:\.\d+)?)\s*(万|w|W|亿)?", t)
    if not m:
        return None
    val = float(m.group(1))
    unit = m.group(2)
    if unit in ("万", "w", "W"):
        val *= 10_000
    elif unit == "亿":
        val *= 100_000_000
    return int(round(val))


def parse_duration(text: str | None) -> int | None:
    """解析倒计时/耗时: '07:59:50'->28790, '1时18分'->4680, '2分30秒'->150, '1天2小时'->93600."""
    if not text:
        return None
    t = unicodedata.normalize("NFKC", text).strip()
    m = re.search(r"(\d{1,2}):(\d{2}):(\d{2})", t)
    if m:
        h, mi, s = (int(x) for x in m.groups())
        return h * 3600 + mi * 60 + s
    m = re.search(r"(\d{1,2}):(\d{2})", t)
    if m:
        return int(m.group(1)) * 60 + int(m.group(2))
    total = 0
    found = False
    for pat, mult in ((r"(\d+)\s*天", 86400), (r"(\d+)\s*(?:小时|时)", 3600),
                      (r"(\d+)\s*分", 60), (r"(\d+)\s*秒", 1)):
        mm = re.search(pat, t)
        if mm:
            total += int(mm.group(1)) * mult
            found = True
    return total if found else None


@dataclass
class TextLine:
    text: str
    score: float
    box: Box
    raw: str = ""

    @property
    def center(self) -> tuple[float, float]:
        x0, y0, x1, y1 = self.box
        return (x0 + x1) / 2.0, (y0 + y1) / 2.0

    @property
    def height(self) -> float:
        return self.box[3] - self.box[1]

    def nbox(self, width: int, height: int) -> Box:
        x0, y0, x1, y1 = self.box
        return (x0 / width, y0 / height, x1 / width, y1 / height)

    def ncenter(self, width: int, height: int) -> tuple[float, float]:
        cx, cy = self.center
        return cx / width, cy / height

    def __repr__(self) -> str:  # pragma: no cover
        return f"TextLine({self.text!r}, {self.score:.2f}, {self.box})"


class Ocr:
    """RapidOCR 引擎封装（懒加载）."""

    def __init__(self, use_gpu: bool = False) -> None:
        self._engine = None
        self._use_gpu = use_gpu
        # 串行化推理：onnxruntime 的 session 不是线程安全的，多线程并发调用
        # 会偶发原生崩溃；OCR 本来也没有并发的收益。
        self._lock = threading.Lock()

    def _ensure(self):
        if self._engine is None:
            from rapidocr_onnxruntime import RapidOCR
            kw = {}
            if self._use_gpu:
                kw = {"det_use_cuda": True, "cls_use_cuda": True, "rec_use_cuda": True}
            self._engine = RapidOCR(**kw)
        return self._engine

    # ------------------------------------------------------------------ 识别
    def read(
        self,
        img: np.ndarray,
        roi: Sequence[float] | None = None,
        scale: float = 1.0,
        min_score: float = 0.35,
    ) -> list[TextLine]:
        """识别图像（可裁剪 ROI，可缩放）.

        Args:
            img: BGR / GRAY ndarray
            roi: (x0, y0, x1, y1) 归一化 0~1，相对 img
            scale: 放大倍数（提高小字识别率，坐标会自动还原）
            min_score: 过滤低置信度
        Returns:
            TextLine 列表，box 为原图（未缩放、未ROI偏移）像素坐标
        """
        if img is None or getattr(img, "size", 0) == 0:
            return []
        h, w = img.shape[:2]
        ox, oy = 0.0, 0.0
        crop = img
        if roi is not None:
            x0, y0, x1, y1 = roi
            ox, oy = x0 * w, y0 * h
            crop = img[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]
            if crop.size == 0:
                return []
        if scale != 1.0:
            crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        engine = self._ensure()
        with self._lock:
            result, _ = engine(crop)
        lines: list[TextLine] = []
        for item in result or []:
            box, text, score = item[0], item[1], float(item[2])
            if score < min_score or not text.strip():
                continue
            xs = [p[0] / scale + ox for p in box]
            ys = [p[1] / scale + oy for p in box]
            lines.append(TextLine(text=text.strip(), raw=text, score=score,
                                  box=(min(xs), min(ys), max(xs), max(ys))))
        lines.sort(key=lambda ln: (round(ln.box[1] / 12), ln.box[0]))
        return lines

    # ------------------------------------------------------------------ 检索
    @staticmethod
    def find(lines: Iterable[TextLine], pattern: str, min_score: float = 0.45) -> list[TextLine]:
        """按子串/正则检索（原文或归一化文本命中均可）."""
        try:
            rx = re.compile(pattern, re.IGNORECASE)
            use_rx = True
        except re.error:
            use_rx = False
        npat = norm_text(pattern)
        out: list[TextLine] = []
        for ln in lines:
            if ln.score < min_score:
                continue
            hit = bool(rx.search(ln.text)) if use_rx else False
            if not hit:
                hit = npat in norm_text(ln.text) if npat else False
            if hit:
                out.append(ln)
        out.sort(key=lambda x: -x.score)
        return out

    @staticmethod
    def one(lines: Iterable[TextLine], pattern: str, min_score: float = 0.45) -> TextLine | None:
        got = Ocr.find(lines, pattern, min_score)
        return got[0] if got else None

    @staticmethod
    def texts(lines: Iterable[TextLine]) -> list[str]:
        return [ln.text for ln in lines]

    @staticmethod
    def join(lines: Iterable[TextLine]) -> str:
        return " | ".join(ln.text for ln in lines)
