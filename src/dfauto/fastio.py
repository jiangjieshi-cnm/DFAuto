# -*- coding: utf-8 -*-
"""FastAgentIO：走提权代理的「快速」IO 层（不依赖重启 agent）.

阶段 1 迁移后：L0（截图/点击/按键/滚轮/前台/健康）统一委托给
`dfauto.controller.fast.FastAgentController`；本类保留原有公共 API 与
OCR/模板/像素等 L1 辅助能力，作为旧 tools 的兼容 facade（见 ADR-0002）。

性能要点（沿用旧实现）：
  - agent 的 cap/shot 命令内部都会做整帧 OCR（~5s/次），而我们本地已经用
    RapidOCR 做 ROI 识别，等于 OCR 做了两遍。
  - 改用 screen_cap（整屏截图、无 OCR，~0.2s）+ 本地按客户区裁剪 + ROI OCR。
  - 点击用 screen_click（不带截图/OCR，human=False 更快）。
"""
from __future__ import annotations

import time
from pathlib import Path

import cv2
import numpy as np

from dfauto.controller.base import ControllerError
from dfauto.controller.fast import FastAgentController

ROOT = Path(__file__).resolve().parents[2]

# 加速版 OCR 配置（intra=8 线程、关闭方向分类 cls）：实测 warm 1200ms → ~980ms
_FAST_CFG = ROOT / "data" / "rapidocr_fast.yaml"


class _FastEngine:
    """legacy 兼容壳：原 fastio 自带 OCR 引擎，阶段 2 起统一委托 perception 单例。"""

    def _ensure(self):
        from dfauto import perception as perception_mod

        return perception_mod._engine()

    def read(self, img, scale: float = 1.0):
        """返回 [(box(x0,y0,x1,y1), text, score)]，坐标为原图坐标（兼容旧调用方）."""
        from dfauto import perception as perception_mod

        lines = perception_mod.default().ocr(img, roi="full", scale=scale, use_cache=False)
        return [(tuple(ln.box), ln.text, float(ln.score)) for ln in lines]


_FAST = _FastEngine()


class FastAgentIO:
    def __init__(self, tag: str = "fast", controller: FastAgentController | None = None) -> None:
        self.tag = tag
        self._ctl = controller if controller is not None else FastAgentController(tag=tag)
        self.last_shot: str | None = None
        self._cache: dict[str, list[dict]] = {}
        self._last_img: np.ndarray | None = None
        self.timings: list[dict] = []

    # ---------------------------------------------------------------- 兼容属性
    @property
    def controller(self) -> FastAgentController:
        return self._ctl

    @property
    def rect(self) -> tuple[int, int, int, int] | None:
        return self._ctl.rect

    @property
    def rect_ts(self) -> float:
        return self._ctl.rect_ts

    # ---------------------------------------------------------------- 基础
    def _timed(self, name: str, t0: float) -> None:
        self.timings.append({"op": name, "ms": round((time.time() - t0) * 1000)})

    def refresh_rect(self) -> tuple[int, int, int, int] | None:
        t0 = time.time()
        rect = self._ctl.refresh_rect()
        self._timed("status", t0)
        return rect

    def ensure_rect(self, max_age: float = 8.0) -> tuple[int, int, int, int] | None:
        return self._ctl.ensure_rect(max_age)

    def is_foreground(self) -> bool:
        return self._ctl.is_foreground()

    def force_foreground(self) -> None:
        self._ctl.force_foreground()

    def ensure_foreground(self) -> bool:
        return self._ctl.foreground()

    def shot(self, save: bool = False) -> np.ndarray | None:
        """整屏截图 → 裁客户区（无 OCR）；失败返回 None（与旧行为一致）。"""
        t0 = time.time()
        try:
            img = self._ctl.capture()
        except ControllerError:
            self._timed("screen_cap", t0)
            return None
        self._timed("screen_cap", t0)
        self._last_img = img
        if save:
            out = ROOT / "_shots" / "fast" / f"{int(time.time()*1000)}.png"
            out.parent.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(out), img)
            self.last_shot = str(out)
        return img

    # ---------------------------------------------------------------- OCR
    def ocr(self, img: np.ndarray | None = None, roi: tuple[float, float, float, float] | None = None,
            scale: float | None = None) -> list[dict]:
        """把画面（或 ROI）OCR 成归一化坐标文本行（阶段 2：统一走 perception）.

        `roi=None` 等价于显式 `roi="full"`（整帧识别只有这一个合法入口）；
        内容寻址缓存由 perception 单例负责（同像素内容复用，无过期缓存）。
        """
        if img is None:
            img = self._last_img
        if img is None:
            img = self.shot()
        if img is None:
            return []
        from dfauto import perception as perception_mod

        h, w = img.shape[:2]
        x0, y0, x1, y1 = roi or (0.0, 0.0, 1.0, 1.0)
        crop_w = int(x1 * w) - int(x0 * w)
        if crop_w <= 0:
            return []
        if scale is None:
            # 小区域放大更多；大区域 2.0 已够
            scale = 4.0 if crop_w < 400 else (3.0 if crop_w < 700 else 2.0)
        t0 = time.time()
        lines = perception_mod.default().ocr(img, roi="full" if roi is None else tuple(roi),
                                             scale=scale)
        self._timed(f"ocr(scale={scale})", t0)
        out = []
        for ln in lines:
            bx0, by0, bx1, by1 = ln.box
            out.append({"text": ln.text, "score": round(float(ln.score), 2),
                        "x": round((bx0 + bx1) / 2 / w, 4),
                        "y": round((by0 + by1) / 2 / h, 4),
                        "w": round((bx1 - bx0) / w, 4),
                        "h": round((by1 - by0) / h, 4)})
        return out

    # ---------------------------------------------------------------- 输入（委托 Controller）
    def _to_screen(self, nx: float, ny: float) -> tuple[int, int]:
        return self._ctl._to_screen(nx, ny)

    def click(self, nx: float, ny: float, wait: float = 0.35, human: bool = False) -> None:
        t0 = time.time()
        self._ctl.click(nx, ny, wait=wait, human=human)
        self._timed("click", t0)

    def key(self, k: str, wait: float = 0.35) -> None:
        t0 = time.time()
        self._ctl.key(k, wait=wait)
        self._timed("key", t0)

    def wheel(self, n: int, at: list[float], wait: float = 0.4) -> None:
        t0 = time.time()
        self._ctl.wheel(n, at, wait=wait)
        self._timed("wheel", t0)

    # ---------------------------------------------------------------- Controller 协议（facade）
    def capture(self) -> np.ndarray:
        return self._ctl.capture()

    def foreground(self) -> bool:
        return self._ctl.foreground()

    def health(self) -> dict:
        return self._ctl.health()

    def metrics(self) -> dict:
        m = dict(self._ctl.metrics())
        m["timings"] = self.summary()
        return m

    # ---------------------------------------------------------------- 像素/模板（毫秒级，用于状态判断）
    @staticmethod
    def pixel(img: np.ndarray, nx: float, ny: float) -> tuple[int, int, int]:
        h, w = img.shape[:2]
        b, g, r = img[int(ny * h), int(nx * w)]
        return int(r), int(g), int(b)

    @staticmethod
    def region_color(img: np.ndarray, roi: tuple[float, float, float, float]) -> dict:
        h, w = img.shape[:2]
        x0, y0, x1, y1 = roi
        crop = img[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]
        if crop.size == 0:
            return {"mean_bgr": (0, 0, 0), "sat": 0.0, "bright": 0.0}
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        return {"mean_bgr": tuple(int(v) for v in crop.reshape(-1, 3).mean(axis=0)),
                "sat": round(float(hsv[:, :, 1].mean()), 1),
                "bright": round(float(hsv[:, :, 2].mean()), 1)}

    @staticmethod
    def diff_region(a: np.ndarray, b: np.ndarray,
                    roi: tuple[float, float, float, float] | None = None) -> float:
        if a is None or b is None:
            return 255.0
        if a.shape != b.shape:
            return 255.0
        if roi:
            h, w = a.shape[:2]
            x0, y0, x1, y1 = roi
            a = a[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]
            b = b[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]
        if a.size == 0:
            return 255.0
        return float(np.mean(np.abs(a.astype(np.int16) - b.astype(np.int16))))

    @staticmethod
    def find_template(img: np.ndarray, tpl_path: str,
                      roi: tuple[float, float, float, float] | None = None,
                      thresh: float = 0.80) -> tuple[float, tuple[float, float]] | None:
        """模板匹配（状态/按钮识别，毫秒级）；返回 (score, 命中中心归一化坐标)."""
        from dfauto import perception as perception_mod

        tpl = cv2.imread(tpl_path)
        if tpl is None or img is None:
            return None
        h, w = img.shape[:2]
        x0, y0, x1, y1 = roi or (0.0, 0.0, 1.0, 1.0)
        crop = img[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]
        if crop.size == 0 or tpl.shape[0] > crop.shape[0] or tpl.shape[1] > crop.shape[1]:
            return None
        hits = perception_mod.default().match_raw(crop, tpl, threshold=thresh, scales=(1.0,))
        if not hits:
            return None
        bx0, by0, bx1, by1 = hits[0]["box"]
        cx = (bx0 + bx1) / 2 / crop.shape[1]
        cy = (by0 + by1) / 2 / crop.shape[0]
        return float(hits[0]["score"]), (round(x0 + cx * (x1 - x0), 4),
                                         round(y0 + cy * (y1 - y0), 4))

    # ---------------------------------------------------------------- 稳定性
    def settle(self, timeout: float = 2.5, interval: float = 0.12, thresh: float = 1.5,
               roi: tuple[float, float, float, float] | None = None) -> bool:
        """等画面稳定（连续两帧平均像素差 < thresh）."""
        prev = self.shot()
        if prev is None:
            return False
        h, w = prev.shape[:2]
        if roi:
            x0, y0, x1, y1 = roi
            prev = prev[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]
        t_end = time.time() + timeout
        while time.time() < t_end:
            time.sleep(interval)
            cur = self.shot()
            if cur is None:
                continue
            if roi:
                cur = cur[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]
            diff = float(np.mean(np.abs(cur.astype(np.int16) - prev.astype(np.int16))))
            if diff < thresh:
                return True
            prev = cur
        return False

    def summary(self) -> dict:
        agg: dict[str, dict] = {}
        for t in self.timings:
            a = agg.setdefault(t["op"], {"n": 0, "ms": 0})
            a["n"] += 1
            a["ms"] += t["ms"]
        return {k: {"n": v["n"], "avg_ms": round(v["ms"] / v["n"])} for k, v in agg.items()}
