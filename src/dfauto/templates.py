"""模板匹配（legacy 兼容壳，阶段 2 起底层入口统一到 perception）。

保留原因：`tools/` 与 `flows.py` 历史上直接构造 `Templates()` 并调用
`match/find/detect_actions`；阶段 2 保留这些 API 不变，但**匹配实现**统一走
`perception.Perception.match_raw`（项目中唯一 cv2.matchTemplate 调用点）。

模板来源：`assets/templates/*.png`（从社区工具/游戏截图里裁出的 UI 按钮与页签）。
尺寸基准：模板按 2560×1440 客户区截取，实际匹配时按 client_width/2560 缩放。

新代码请直接用 `perception.default().templates_matcher()` 或 `Perception.match()`；
本类只作为旧调用方的兼容适配（ADR-0005/ADR-0006）。
"""
from __future__ import annotations

import pathlib
from dataclasses import dataclass

import cv2
import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[2]
TEMPLATE_DIR = ROOT / "assets" / "templates"

# 语义 -> 模板文件（按优先级）；阶段 2 起与 data/templates/index.json 的 semantics 等价
SEMANTIC_TEMPLATES: dict[str, list[str]] = {
    "craft": ["btn_create.png"],            # 生产
    "replenish": ["btn_add.png"],           # 一键补齐
    "abort": ["btn_has_created.png"],       # 中止
    "confirm": ["btn_confirm_exit.png"],    # 确认
    "continue": ["tab_continue.png", "btn_space_continue.png"],  # 继续
    "idle": ["btn_free.png"],               # 空闲中（总览槽位状态）
    "specops_tab": ["tab_teqinchu.png"],    # 大厅顶栏「特勤处」
    "mode_fenghuo": ["tab_fenghuo.png"],    # 烽火地带（大厅模式选择）
}

BASE_WIDTH = 2560  # 模板基准客户区宽度


@dataclass
class Match:
    semantic: str
    score: float
    nx: float          # 归一化中心 x
    ny: float          # 归一化中心 y
    w: float           # 归一化宽
    h: float           # 归一化高


class Templates:
    def __init__(self, directory: str | pathlib.Path | None = None,
                 base_width: int = BASE_WIDTH) -> None:
        self.dir = pathlib.Path(directory) if directory else TEMPLATE_DIR
        self.base_width = base_width
        self._cache: dict[str, np.ndarray] = {}

    def _load(self, name: str) -> np.ndarray | None:
        if name in self._cache:
            return self._cache[name]
        p = self.dir / name
        if not p.exists():
            return None
        img = cv2.imread(str(p), cv2.IMREAD_GRAYSCALE)
        if img is None or img.size == 0:
            return None
        self._cache[name] = img
        return img

    def match(
        self,
        frame: np.ndarray,
        semantic: str,
        *,
        threshold: float = 0.70,
        scale_span: tuple[float, float, float] = (0.85, 1.0, 1.16),
        max_hits: int = 3,
    ) -> list[Match]:
        """在整帧里找某语义的按钮，返回按分数降序的命中（归一化坐标）。"""
        from dfauto import perception as perception_mod

        p = perception_mod.default()
        h, w = frame.shape[:2]
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        base = w / max(self.base_width, 1)
        feats = [s * base for s in scale_span]
        out: list[Match] = []
        for name in SEMANTIC_TEMPLATES.get(semantic, []):
            tpl0 = self._load(name)
            if tpl0 is None:
                continue
            for s in feats:
                tw, th = max(8, int(round(tpl0.shape[1] * s))), max(8, int(round(tpl0.shape[0] * s)))
                if th >= h or tw >= w:
                    continue
                tpl = cv2.resize(tpl0, (tw, th), interpolation=cv2.INTER_AREA)
                hits = p.match_raw(gray, tpl, threshold=threshold, scales=(1.0,))
                if hits:
                    x, y = hits[0]["box"][0], hits[0]["box"][1]
                    out.append(Match(semantic, float(hits[0]["score"]),
                                     (x + tw / 2) / w, (y + th / 2) / h,
                                     tw / w, th / h))
        out.sort(key=lambda m: -m.score)
        return out[:max_hits]

    def find(self, frame: np.ndarray, semantic: str, **kw) -> Match | None:
        hits = self.match(frame, semantic, **kw)
        return hits[0] if hits else None

    def detect_actions(self, frame: np.ndarray, threshold: float = 0.70,
                       semantics: tuple[str, ...] = ("craft", "replenish", "abort", "continue"),
                       ) -> list[Match]:
        """同时找 生产/一键补齐/中止，返回分数最高的几个（供 flows 兜底）.

        ``semantics`` 可裁剪：制造页主按钮只可能是 生产/一键补齐/收货/中止，
        **不能**把「继续」（empty-state 占位图误命中）当成主按钮。
        """
        hits: list[Match] = []
        for sem in semantics:
            hits.extend(self.match(frame, sem, threshold=threshold))
        hits.sort(key=lambda m: -m.score)
        return hits
