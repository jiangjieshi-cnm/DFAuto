#!/usr/bin/env python
"""阶段 6G：用 6F 真实截图离线复验三层判定（不访问游戏/不发送输入）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
LOG = ROOT / "docs" / "audit" / "stage6_logs"

from dfauto.perception import default as pdefault  # noqa: E402
from dfauto.stage6_validation import frame_stability, validate_frame  # noqa: E402

CASES = [
    ("6f_lobby", "6f_specops_before_20261116_003347.png", "lobby",
     ("开始游戏",), ("行前备战",)),
    ("6f_dept", "6f_specops_dept_20261116_003347.png", "specops",
     ("技术中心",), ("进入特勤处",)),
    ("6f_specops_3d_enter2", "6f_specops_specops3d_enter2_20261116_003347.png", "specops_3d",
     ("开始游戏",), ("表情",)),
    ("6f_specops_3d_ro", "6f_specops_ro_before_20261116_003430.png", "specops_3d",
     ("开始游戏",), ("表情",)),
]


def main() -> int:
    p = pdefault()
    frames = []
    stability_states = []
    for name, fn, expected, req, opt in CASES:
        img = cv2.imread(str(LOG / fn))
        if img is None:
            print(f"BLOCKED missing image: {fn}")
            return 2
        lines = p.ocr(img, roi="full", use_cache=False)
        st = p.state(lines=lines)
        v = validate_frame(st, lines, expected_state=expected,
                           required_keywords=req, optional_keywords=opt)
        d = {
            "case": name, "image": str(LOG / fn), "expected": expected,
            "page": {"state": v.page.state, "score": v.page.score,
                     "evidence": list(v.page.evidence), "status": v.page.status},
            "keywords": {
                "required": list(v.keywords.required),
                "optional": list(v.keywords.optional),
                "matched_required": list(v.keywords.matched_required),
                "missing_required": list(v.keywords.missing_required),
                "matched_optional": list(v.keywords.matched_optional),
                "missing_optional": list(v.keywords.missing_optional),
                "status": v.keywords.status, "text_count": v.keywords.text_count,
            },
            "overall": v.overall, "reason": v.reason,
            "texts": [str(x.text) for x in lines],
        }
        frames.append(d)
        stability_states.append(v.page.state)
        print(f"[{v.overall}] {name}: page={v.page.state} keywords={v.keywords.status}")

    stability = frame_stability(stability_states)
    three_d_states = [f["page"]["state"] for f in frames if f["expected"] == "specops_3d"]
    stability_3d = frame_stability(three_d_states)
    result = {
        "at": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
        "tool": "stage6g_revalidate_6f.py",
        "note": "离线复验；不访问游戏、不发送键鼠/总线动作",
        "frames": frames,
        "sequence_stability": stability,
        "stability_3d": stability_3d,
        "stability_note": "sequence_stability 跨 lobby/specops/3D 页面，预期为 false；单页稳定性看 stability_3d 或 tests/test_stage6g_validation.py 的 10 帧用例",
        "result": ("PASS" if all(f["overall"] in ("PASS", "PASS_WITH_WARNINGS") for f in frames)
                   else "FAIL"),
    }
    out = LOG / "6g_6f_revalidation_result.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("证据:", out)
    return 0 if result["result"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
