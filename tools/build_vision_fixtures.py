# -*- coding: utf-8 -*-
"""阶段 2 视觉测试样本库构建脚本（不启动游戏、不产生任何游戏内操作）.

做法：
  * 从已有实机截图 `_shots/real/*.png` 与 `_shots/final_state_0515.png` **复制**到
    `tests/fixtures/screens/`（源文件保持不动，索引记录源路径与 SHA256）；
  * 对每张样本生成**基线**：legacy `Ocr`（默认配置，准确率基线）的全帧文本行、
    `ui_map.classify` 的 legacy 页面状态、`ui_network` 状态图识别结果；
  * 缺少样本的页面（ui_map screen / ui_network 节点）写入 `unknown_pages`，标记 UNKNOWN，
    **不伪造**测试数据。

用法: python tools/build_vision_fixtures.py [--force]
输出: tests/fixtures/screens/*.png + tests/fixtures/screens/index.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

FIX = ROOT / "tests" / "fixtures" / "screens"

# 源截图 -> fixture 名（仅使用已存在的实机截图）
SOURCES = {
    "_shots/real/overview_960.png": "overview_960.png",
    "_shots/real/facility_detail_960.png": "facility_detail_960.png",
    "_shots/real/production_pharmacy_960.png": "production_pharmacy_960.png",
    "_shots/real/production_armory_empty_958.png": "production_armory_empty_958.png",
    "_shots/real/production_workbench_empty_960.png": "production_workbench_empty_960.png",
    "_shots/final_state_0515.png": "sell_page_0515.png",
}


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest().upper()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="覆盖已存在的 fixture")
    ns = ap.parse_args()
    FIX.mkdir(parents=True, exist_ok=True)

    import cv2
    from dfauto import perception as perception_mod
    from dfauto import ui_map
    from dfauto.ocr import TextLine

    legacy = perception_mod.legacy_ocr()
    p = perception_mod.default()
    copy_map: dict[str, str] = {}
    screens = []
    for rel, name in SOURCES.items():
        src = ROOT / rel
        if not src.exists():
            print(f"SKIP 缺少源截图: {rel}")
            continue
        out = FIX / name
        if not out.exists() or ns.force:
            shutil.copy2(src, out)
        copy_map[name] = rel
        img = cv2.imread(str(out))
        h, w = img.shape[:2]
        t0 = time.time()
        legacy_lines = legacy.read(img)
        lines = [TextLine(text=ln.text, score=float(ln.score),
                          box=tuple(float(v) for v in ln.box)) for ln in legacy_lines]
        leg_key, leg_score = ui_map.classify([ln.text for ln in lines])
        per_state = p.state_from_lines(lines)
        screens.append({
            "name": name.replace(".png", ""),
            "file": name,
            "source_path": rel,
            "sha256": sha256(out),
            "size": [w, h],
            "legacy_ocr_seconds": round(time.time() - t0, 2),
            "legacy_state": leg_key,
            "legacy_state_score": round(float(leg_score), 2),
            "perception_state": per_state.key,
            "perception_score": per_state.score,
            "ocr_baseline": [{"text": ln.text, "score": round(float(ln.score), 2),
                              "nx": round((ln.box[0] + ln.box[2]) / 2 / w, 4),
                              "ny": round((ln.box[1] + ln.box[3]) / 2 / h, 4)} for ln in lines],
        })
        print(f"fixture {name}: {w}x{h} legacy_lines={len(lines)} legacy_state={leg_key} "
              f"perception_state={per_state.key}")

    covered_legacy = {s["legacy_state"] for s in screens}
    covered_perception = {s["perception_state"] for s in screens if s["perception_state"]}
    unknown = {
        "ui_map_screens_without_fixture": [sc.key for sc in ui_map.SCREENS
                                           if sc.key not in covered_legacy],
        "ui_network_nodes_without_fixture": [k for k in p._state_graph.nodes
                                             if k not in covered_perception],
    }
    index = {
        "version": 1,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "purpose": "阶段 2 视觉回归样本（来自已有实机截图，未启动游戏）",
        "baseline_engine": "legacy Ocr（默认 RapidOCR 配置，准确率基线）",
        "sources": copy_map,
        "screens": screens,
        "unknown_pages": unknown,
        "notes": [
            "基线由 legacy Ocr 生成，仅代表当前识别能力快照，不是人工标注 ground truth；",
            "缺少样本的页面标记 UNKNOWN，禁止伪造测试数据；后续有实机截图时补充并重新生成本索引。",
        ],
    }
    (FIX / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1) + "\n",
                                    encoding="utf-8")
    print(f"wrote {FIX / 'index.json'}  screens={len(screens)}")
    print("UNKNOWN ui_map:", unknown["ui_map_screens_without_fixture"])
    print("UNKNOWN ui_network:", unknown["ui_network_nodes_without_fixture"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
