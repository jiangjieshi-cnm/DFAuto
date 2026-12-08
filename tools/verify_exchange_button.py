# -*- coding: utf-8 -*-
"""只读实机验证：部门详情底部按钮「兑换 / 一键补齐」的 OCR 判据。

不点兑换、不点补齐、不提交，仅：
  进部门 -> 找物品 -> 点开详情 -> 调 GameFlowsExchangeBackend.read_action()
  -> 打印 action/label/raw 并截图存证。
用于确认以物换物的按钮判据在真界面上能读准。
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import config as config_mod  # noqa: E402
from dfauto.session import GameSession  # noqa: E402
from dfauto.flows import GameFlows  # noqa: E402
from dfauto.services.compat import GameFlowsExchangeBackend  # noqa: E402

OUT = ROOT / "docs" / "audit" / f"exchange_button_verify_{datetime.now():%Y%m%d_%H%M%S}"
OUT.mkdir(parents=True, exist_ok=True)
ITEMS = ["钛合金", "高级燃料"]


def main() -> int:
    cfg = config_mod.load()
    s = GameSession(cfg, dry_run=False)
    f = GameFlows(s)
    be = GameFlowsExchangeBackend(f)
    report: dict = {"time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "screen_before": f.screen(), "items": {}}

    # 确保在部门页（当前已在则不重复导航）
    if f.screen() != "department":
        ok = f.open_department("医疗部门", "收集品")
        report["open_department"] = bool(ok)
        time.sleep(1.0)

    for name in ITEMS:
        entry: dict = {}
        hit = f.find_department_item(name)
        entry["found"] = bool(hit)
        if not hit:
            report["items"][name] = entry
            print(f"[WARN] 未找到 {name}")
            continue
        # 不手动点详情——直接验证 read_action(focus=True) 能自包含地点开详情并读按钮
        be._hit = hit
        state = be.read_action(focus=True)
        entry["read_action"] = state
        # 截图存证（详情区底部按钮）
        try:
            shot = f.s.shot()
            img = shot.img
            import cv2
            h, w = img.shape[:2]
            crop = img[int(0.78 * h):int(0.94 * h), int(0.72 * w):int(0.995 * w)]
            cv2.imwrite(str(OUT / f"{name}_button.png"), crop)
            entry["crop"] = f"{name}_button.png"
        except Exception as exc:  # noqa: BLE001
            entry["crop_error"] = repr(exc)
        report["items"][name] = entry
        print(f"[{name}] action={state.get('action')} label={state.get('label')} "
              f"raw={state.get('raw')}")

    (OUT / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("报告:", OUT / "report.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
