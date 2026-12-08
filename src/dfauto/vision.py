"""图像工具：ROI 裁剪、模板匹配（多尺度）、帧差、调试落盘."""
from __future__ import annotations

import pathlib
import time
from typing import Sequence

import cv2
import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[2]
SHOTS = ROOT / "_shots"


def crop_norm(img: np.ndarray, roi: Sequence[float]) -> np.ndarray:
    """roi=(x0,y0,x1,y1) 归一化裁剪."""
    h, w = img.shape[:2]
    x0, y0, x1, y1 = roi
    return img[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]


def offset_roi(roi: Sequence[float], parent: Sequence[float]) -> tuple[float, float, float, float]:
    """把 parent 内的归一化 roi 转换成 parent 坐标系内的 roi（仍在 0~1 相对 parent）."""
    px0, py0, px1, py1 = parent
    pw, ph = px1 - px0, py1 - py0
    x0, y0, x1, y1 = roi
    return (px0 + x0 * pw, py0 + y0 * ph, px0 + x1 * pw, py0 + y1 * ph)


def to_gray(img: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img


class Template:
    """多尺度模板匹配器：游戏窗口缩放后模板尺寸不同，按比例搜索."""

    def __init__(self, path: str | pathlib.Path, grayscale: bool = True) -> None:
        img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE if grayscale else cv2.IMREAD_COLOR)
        if img is None:
            raise FileNotFoundError(path)
        self.img = img
        self.grayscale = grayscale
        self.path = str(path)

    def find(
        self,
        screen: np.ndarray,
        scales: Sequence[float] = (0.8, 0.9, 1.0, 1.1, 1.25),
        threshold: float = 0.75,
    ) -> list[tuple[float, float, float, float, float]]:
        """返回 [(score, x0, y0, x1, y1), ...] 按 score 降序（像素坐标）.

        阶段 2：底层匹配统一走 `perception.Perception.match_raw`（唯一入口）。
        """
        from dfauto import perception as perception_mod

        scr = to_gray(screen) if self.grayscale else screen
        out = []
        for s in scales:
            tpl = self.img
            if s != 1.0:
                tpl = cv2.resize(self.img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
            th, tw = tpl.shape[:2]
            if th > scr.shape[0] or tw > scr.shape[1]:
                continue
            hits = perception_mod.default().match_raw(scr, tpl, threshold=threshold,
                                                      scales=(1.0,))
            for h in hits:
                x0, y0, x1, y1 = h["box"]
                out.append((float(h["score"]), x0, y0, x1, y1))
        out.sort(key=lambda t: -t[0])
        return out


def frame_diff(a: np.ndarray, b: np.ndarray, thresh: int = 24) -> float:
    """两帧差异比例 (0~1)."""
    if a is None or b is None or a.shape != b.shape:
        return 1.0
    d = cv2.absdiff(a, b).sum(axis=2) if a.ndim == 3 else cv2.absdiff(a, b)
    return float((d > thresh).mean())


def save_debug(img: np.ndarray, tag: str, extra: str = "") -> pathlib.Path:
    SHOTS.mkdir(parents=True, exist_ok=True)
    name = f"{time.strftime('%H%M%S')}_{tag}{('_' + extra) if extra else ''}.png"
    p = SHOTS / name
    # cv2.imwrite 在 Windows 上遇到非 ASCII 路径会静默失败（返回 False）——
    # 中文物品名的失败现场曾因此一张图都没落盘。改用 imencode + tofile。
    ok, buf = cv2.imencode(".png", img)
    if ok:
        buf.tofile(str(p))
    return p


def draw_lines(img: np.ndarray, lines) -> np.ndarray:
    """把 OCR 结果画到帧上，便于调试."""
    out = img.copy()
    for ln in lines:
        x0, y0, x1, y1 = (int(v) for v in ln.box)
        cv2.rectangle(out, (x0, y0), (x1, y1), (0, 220, 0), 1)
    return out


def hsv_mask(img: np.ndarray, lo, hi) -> np.ndarray:
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    return cv2.inRange(hsv, np.array(lo), np.array(hi))


def mean_brightness(img: np.ndarray) -> float:
    return float(to_gray(img).mean())
