"""感知层兼容性测试（阶段 2）.

覆盖：
  1. 旧接口签名/返回格式保持：fastio._FAST.read、FastAgentIO.ocr（dict 格式）、
     templates.Templates（多尺度匹配）、uinav.AgentIO.cap（归一化行）；
  2. legacy 回退：session.GameSession 使用 perception.legacy_ocr 单例、ui_map.classify 不变；
  3. 数据迁移一致性：tools/perception_migrate.py --check 通过；
  4. 单例：Perception.default / OCR 引擎（旧 _FAST._ensure 与 perception._engine 同一实例）；
  5. UI 网络/ROI/模板数据完整性（坐标合法、路径存在、校准标记存在）。

全部离线。用法: python tests/test_perception_compat.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import perception as P  # noqa: E402
from dfauto import ui_map  # noqa: E402
from dfauto.controller.fake import FakeController  # noqa: E402
from dfauto.fastio import FastAgentIO, _FAST  # noqa: E402
from dfauto.session import GameSession  # noqa: E402
from dfauto.templates import Templates  # noqa: E402
from dfauto.uinav import AgentIO  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "screens"
CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if (detail and not ok) else ""))


def main() -> int:
    img = cv2.imread(str(FIX / "production_pharmacy_960.png"))
    assert img is not None

    # ---------------- 单例
    check("Perception.default 单例", P.default() is P.default())
    check("OCR 引擎单例", _FAST._ensure() is P._engine())
    check("legacy Ocr 单例", P.legacy_ocr() is P.legacy_ocr())

    # ---------------- fastio 旧格式
    io = FastAgentIO(controller=FakeController(frames=[img.copy()]))
    got_img = io.shot()
    rows = io.ocr(got_img, roi=(0.70, 0.79, 0.995, 0.94), scale=2.0)
    check("FastAgentIO.ocr 返回 dict 列表（旧格式）",
          isinstance(rows, list) and all({"text", "score", "x", "y", "w", "h"} <= set(z) for z in rows),
          str(rows[:2]))
    check("FastAgentIO.ocr 归一化坐标在 [0,1]",
          all(0.0 <= z["x"] <= 1.0 and 0.0 <= z["y"] <= 1.0 for z in rows))
    tuples = _FAST.read(img, scale=1.0)
    check("_FAST.read 兼容审计脚本（tuple 三元组）",
          isinstance(tuples, list) and all(len(t) == 3 and len(t[0]) == 4 for t in tuples),
          str(tuples[:1]))

    # ---------------- uinav.AgentIO.cap（注入假 _send，不触真实总线）
    with tempfile.TemporaryDirectory() as td:
        shot = Path(td) / "nav.png"
        cv2.imwrite(str(shot), img)
        nav_io = AgentIO()
        nav_io._send = lambda cmd, args, timeout=0: {"ok": True, "shot": str(shot)}  # type: ignore[assignment]
        lines, shot_path = nav_io.cap("compat")
        check("AgentIO.cap 返回归一化文本行", bool(lines) and shot_path == str(shot),
              str(lines[:2]))
        check("AgentIO.cap 行字段 {text,score,x,y}",
              all({"text", "score", "x", "y"} <= set(z) for z in lines))
        check("AgentIO.cap 按 y,x 排序",
              lines == sorted(lines, key=lambda z: (z["y"], z["x"])))

    # ---------------- templates.Templates 旧 API（合成画布）
    canvas = np.zeros((540, 960, 3), dtype=np.uint8)
    canvas[:] = (20, 20, 20)
    tpl = cv2.imread(str(ROOT / "assets/templates/btn_create.png"))
    s = 960 / 2560
    tw, th = int(tpl.shape[1] * s), int(tpl.shape[0] * s)
    tpl_s = cv2.resize(tpl, (tw, th), interpolation=cv2.INTER_AREA)
    cx, cy = int(0.68 * 960), int(0.82 * 540)
    canvas[cy - th // 2:cy - th // 2 + th, cx - tw // 2:cx - tw // 2 + tw] = tpl_s
    m = Templates().find(canvas, "craft", threshold=0.6)
    check("templates.Templates.find 旧 API 可用", m is not None and m.semantic == "craft",
          "未命中" if m is None else f"score={m.score:.2f}")

    # ---------------- legacy 兼容：ui_map / session
    key, score = ui_map.classify(["开始行动", "行前备战", "特勤处"])
    check("ui_map.classify legacy 适配不变", key == "lobby" and score > 0, f"{key} {score}")
    cfg = {"automation": {"dry_run": True}, "game": {}}
    sess = GameSession(cfg, dry_run=True)
    check("GameSession 使用 legacy Ocr 单例", sess.ocr is P.legacy_ocr())
    check("GameSession 仍加载 legacy screens", len(sess.screens) >= 11)

    # ---------------- 数据迁移一致性（只读检查）
    probe = subprocess.run([sys.executable, str(ROOT / "tools" / "perception_migrate.py"), "--check"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=120)
    check("data/rois|anchors|state_screens|templates 与源同步",
          probe.returncode == 0 and "PASS" in (probe.stdout or ""),
          (probe.stdout + probe.stderr)[-300:])

    # ---------------- 数据完整性
    rois = json.loads((ROOT / "data/rois.json").read_text(encoding="utf-8"))["rois"]
    bad = [n for n, v in rois.items() if n != "full" and not (
        0 <= v["roi"][0] < v["roi"][2] <= 1 and 0 <= v["roi"][1] < v["roi"][3] <= 1)]
    check("rois.json 全部坐标合法", not bad, str(bad))
    check("rois.json 全部带 calibrated/source",
          all("calibrated" in v and "source" in v for v in rois.values()))
    anchors = json.loads((ROOT / "data/anchors.json").read_text(encoding="utf-8"))["scenes"]
    bad_pts = [f"{s}.{k}" for s, v in anchors.items() for k, pt in v["points"].items()
               if not (0 <= pt["x"] <= 1 and 0 <= pt["y"] <= 1 and "calibrated" in pt)]
    check("anchors.json 坐标合法且带校准标记", not bad_pts, str(bad_pts[:5]))
    tpl_idx = json.loads((ROOT / "data/templates/index.json").read_text(encoding="utf-8"))
    check("templates/index.json 含 item/ui/语义三段",
          {"item_templates", "ui_templates", "semantics"} <= set(tpl_idx))
    state_screens = json.loads((ROOT / "data/state_screens.json").read_text(encoding="utf-8"))
    check("state_screens.json 为 legacy 快照（≥11 页）", len(state_screens["screens"]) >= 11)

    failed = [c for c in CHECKS if not c[1]]
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    if failed:
        print("FAILED:", [c[0] for c in failed])
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
