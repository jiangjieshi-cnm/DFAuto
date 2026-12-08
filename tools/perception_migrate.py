# -*- coding: utf-8 -*-
"""阶段 2 数据迁移脚本：生成感知层统一数据文件.

来源（只读聚合，不修改旧数据）：
  * `src/dfauto/anchors.py`       -> data/rois.json（ROI）、data/anchors.json（锚点）
  * `data/ui_click_map.json`      -> data/anchors.json（sell_page/specops 等实测锚点）
  * `data/sell_page_model.json`   -> data/rois.json（sell.grid 等实测 ROI）
  * `src/dfauto/ui_map.py`        -> data/state_screens.json（legacy 状态词典快照）
  * `assets/templates/*.png` + `data/templates/*.png` + 既有 index.json -> data/templates/index.json

标注规则：
  * 每个 ROI/锚点/模板都带 `calibrated` 与 `source`（来源文件/行号）；
  * anchors.py 中明确注释「待校准」的坐标（lobby.department_entry / lobby.market_entry /
    market.* 全部占位值）标记 calibrated=false，感知层默认拒绝用于识别/可靠点击；
  * 模板默认 calibrated=true（均来自实机截图裁切），但 `data/templates` 物品模板
    只在 sell 页验证过，note 中注明适用范围。

用法：
  python tools/perception_migrate.py          # 写入 data/ 下四个文件
  python tools/perception_migrate.py --check  # 只检查数据是否与源同步（不写文件）
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

DATA = ROOT / "data"
ASSETS_TPL = ROOT / "assets" / "templates"
DATA_TPL = DATA / "templates"

# 明确「待校准」的锚点（依据 anchors.py 注释）
# 2026-11-18：market 已在 1600x900 窗口实机逐项标定（购买页 + 出售页 + 上架表单），
# 整场景移出未校准集合；只剩账号不会触发的购买确认弹窗两点仍未实测。
UNCALIBRATED_SCENES: set[str] = set()
UNCALIBRATED_POINTS = {
    ("lobby", "department_entry"), ("lobby", "market_entry"),
    ("market", "confirm"), ("market", "cancel"),
}

# 旧 templates.SEMANTIC_TEMPLATES -> ui_templates 语义
UI_SEMANTICS = {
    "btn_create.png": ["craft"],
    "btn_add.png": ["replenish"],
    "btn_has_created.png": ["abort"],
    "btn_confirm_exit.png": ["confirm"],
    "tab_continue.png": ["continue"],
    "btn_space_continue.png": ["continue"],
    "btn_free.png": ["idle"],
    "tab_teqinchu.png": ["specops_tab"],
    "tab_fenghuo.png": ["mode_fenghuo"],
    "btn_wegame_start.png": [],
    "tab_upgrade_dept.png": [],
}


def _norm_roi(roi) -> list[float]:
    x0, y0, x1, y1 = (round(float(v), 4) for v in roi)
    return [x0, y0, x1, y1]


def _norm_point(pt) -> list[float]:
    return [round(float(pt[0]), 4), round(float(pt[1]), 4)]


def _find_anchor_line(name: str, source: str) -> int:
    for i, line in enumerate(source.splitlines(), 1):
        if re.search(rf'["\']{re.escape(name)}["\']\s*:', line):
            return i
    return 0


def build_rois(anchors_src: str, click_map: dict, sell_model: dict) -> dict:
    import dfauto.anchors as A

    rois: dict[str, dict] = {
        "full": {"roi": [0.0, 0.0, 1.0, 1.0], "calibrated": True,
                 "source": "perception.py（显式整帧入口）", "note": "唯一允许的整帧识别 ROI"},
    }
    for scene, node in A.ANCHORS.items():
        for name, roi in (node.get("rois") or {}).items():
            key = f"{scene}.{name}"
            uncal = scene in UNCALIBRATED_SCENES
            rois[key] = {
                "roi": _norm_roi(roi),
                "calibrated": not uncal,
                "source": f"anchors.py:{_find_anchor_line(name, anchors_src) or '?'}",
                "note": ("anchors.py 注释标明为待校准占位值" if uncal
                         else f"{scene} 页面实测 ROI"),
            }
    # 交易行出售页：ui_click_map.json 实测格子几何
    sell = (click_map.get("screens") or {}).get("sell_page") or {}
    grid = sell.get("grid") or (sell_model.get("grid") or {})
    if grid:
        x0, y0 = float(grid["x0"]), float(grid["y0"])
        cw, ch = float(grid["cw"]), float(grid["ch"])
        cols = int(grid.get("cols", 9))
        rows = 13  # 行数动态 ≤13，取最大覆盖
        rois["sell.grid"] = {
            "roi": _norm_roi([x0, y0, min(1.0, x0 + cw * cols), min(1.0, y0 + ch * rows)]),
            "calibrated": True,
            "source": "ui_click_map.json:screens.sell_page.grid",
            "note": f"{cols} 列；行数动态（实测最多 13 行）；格子 cw={cw} ch={ch}",
        }
    # 出售页实测区域（sellflow.py 使用且经 13:08 实机上架验证）
    for key, roi, note in (
        ("sell.header", (0.0, 0.0, 1.0, 0.13), "出售页顶部标题/页签区（sellflow.py 实测）"),
        ("sell.left_panel", (0.0, 0.10, 0.60, 0.95), "左侧上架数量/卡片区（sellflow.py 实测）"),
        ("sell.form", (0.53, 0.26, 0.80, 0.69), "出售表单面板（sellflow.py 实测）"),
        ("sell.price_panel", (0.50, 0.26, 0.95, 0.40), "价格输入区（sellflow.py 实测）"),
    ):
        rois[key] = {"roi": _norm_roi(roi), "calibrated": True,
                     "source": "sellflow.py", "note": note}
    return {"version": 1, "client_size": [960, 540],
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "sources": ["src/dfauto/anchors.py", "data/ui_click_map.json",
                        "data/sell_page_model.json", "src/dfauto/sellflow.py"],
            "rois": rois}


def _flatten_points(points: dict, prefix: str = "") -> dict[str, list[float]]:
    out: dict[str, list[float]] = {}
    for name, val in points.items():
        key = f"{prefix}{name}"
        if isinstance(val, dict):
            out.update(_flatten_points(val, prefix=f"{key}."))
        else:
            out[key] = _norm_point(val)
    return out


def build_anchors(anchors_src: str, click_map: dict) -> dict:
    import dfauto.anchors as A

    scenes: dict[str, dict] = {}
    for scene, node in A.ANCHORS.items():
        points: dict[str, dict] = {}
        for name, pt in _flatten_points(node.get("points") or {}).items():
            calibrated = not (scene in UNCALIBRATED_SCENES or (scene, name) in UNCALIBRATED_POINTS)
            points[name] = {"x": pt[0], "y": pt[1], "calibrated": calibrated,
                            "source": f"anchors.py:{_find_anchor_line(name.split('.')[-1], anchors_src) or '?'}",
                            "note": "" if calibrated else "anchors.py 注释标明为待校准占位值"}
        scenes[scene] = {
            "probe": list(node.get("probe") or []),
            "points": points,
            "rois": sorted((node.get("rois") or {})),
            "source": "anchors.py",
        }
    # ui_click_map 中实机验证过的锚点（出售页/特勤处总览/购买详情）
    screens = click_map.get("screens") or {}
    for scene, src_name in (("sell_page", "sell_page"), ("specops", "specops"),
                            ("market_item_detail", "market_item_detail")):
        node = screens.get(src_name) or {}
        anchors = node.get("anchors") or {}
        if not anchors:
            continue
        cur = scenes.setdefault(scene, {"probe": [], "points": {}, "rois": [], "source": "ui_click_map.json"})
        for name, pt in anchors.items():
            cur["points"][name] = {"x": round(float(pt[0]), 4), "y": round(float(pt[1]), 4),
                                   "calibrated": True,
                                   "source": f"ui_click_map.json:screens.{src_name}.anchors",
                                   "note": "实机采集"}
        cur["source"] = "ui_click_map.json"
    # 设施名 / 主按钮语义（旧代码常量，供上层读取）
    return {"version": 1, "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "facility_names": dict(A.FACILITY_NAMES),
            "action_text": dict(A.ACTION_TEXT),
            "scenes": scenes}


def build_state_screens() -> dict:
    from dfauto import ui_map

    screens = []
    for sc in ui_map.SCREENS:
        screens.append({"key": sc.key, "name": sc.name, "keywords": list(sc.keywords),
                        "strong": list(sc.strong), "must_not": list(sc.must_not),
                        "rois": {k: list(v) for k, v in sc.rois.items()}})
    return {"version": 1, "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "source": "src/dfauto/ui_map.py SCREENS（legacy 兼容快照；新代码用 ui_network）",
            "screens": screens}


def build_templates() -> dict:
    item_templates: dict[str, dict] = {}
    existing_path = DATA_TPL / "index.json"
    if existing_path.exists():
        old = json.loads(existing_path.read_text(encoding="utf-8"))
        if isinstance(old.get("item_templates"), dict):
            item_templates = old["item_templates"]
        elif not old.get("ui_templates"):
            item_templates = {k: v for k, v in old.items() if isinstance(v, dict)}
    for name, meta in item_templates.items():
        meta.setdefault("calibrated", True)
        meta.setdefault("source", "data/templates")
        meta.setdefault("note", "物品图标模板（出售页 13:08 实机验证；其它页面未验证）")

    ui_templates: dict[str, dict] = {}
    for p in sorted(ASSETS_TPL.glob("*.png")):
        key = f"ui.{p.stem}"
        ui_templates[key] = {
            "path": p.relative_to(ROOT).as_posix(),
            "base_width": 2560,
            "calibrated": True,
            "source": "assets/templates",
            "semantics": UI_SEMANTICS.get(p.name, []),
            "note": "2560 基准宽度的 UI 按钮/页签裁切图",
        }
    semantics: dict[str, list[str]] = {}
    for key, meta in ui_templates.items():
        for sem in meta["semantics"]:
            semantics.setdefault(sem, []).append(key)
    return {"version": 2, "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "client_size": [960, 540],
            "sources": ["assets/templates/*.png", "data/templates/*.png",
                        "src/dfauto/templates.py SEMANTIC_TEMPLATES"],
            "item_templates": item_templates,
            "ui_templates": ui_templates,
            "semantics": {k: sorted(v) for k, v in sorted(semantics.items())}}


def build_all() -> dict[str, dict]:
    anchors_src = (ROOT / "src" / "dfauto" / "anchors.py").read_text(encoding="utf-8")
    click_map = json.loads((DATA / "ui_click_map.json").read_text(encoding="utf-8"))
    sell_model = json.loads((DATA / "sell_page_model.json").read_text(encoding="utf-8"))
    return {
        "data/rois.json": build_rois(anchors_src, click_map, sell_model),
        "data/anchors.json": build_anchors(anchors_src, click_map),
        "data/state_screens.json": build_state_screens(),
        "data/templates/index.json": build_templates(),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只校验数据是否与源同步，不写文件")
    ns = ap.parse_args()
    built = build_all()
    if ns.check:
        bad = []
        for rel, payload in built.items():
            p = ROOT / rel
            if not p.exists():
                bad.append(f"{rel}: 缺失")
                continue
            cur = json.loads(p.read_text(encoding="utf-8"))
            for key in ("rois", "scenes", "screens", "item_templates", "ui_templates", "semantics"):
                if key in payload and cur.get(key) != payload[key]:
                    bad.append(f"{rel}: {key} 与源不同步（请重跑 perception_migrate.py）")
        if bad:
            print("\n".join(bad))
            print("CHECK FAIL")
            return 1
        print("数据与源同步：PASS")
        return 0
    for rel, payload in built.items():
        out = ROOT / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"wrote {rel} ({out.stat().st_size} B)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
