#!/usr/bin/env python
"""阶段 6H：离线页面识别/设施信息证据（真实截图；不访问游戏、不发输入）。"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
LOG = ROOT / "docs" / "audit" / "stage6_logs"

from dfauto.facility_info import read_facility_info  # noqa: E402
from dfauto.perception import default as pdefault  # noqa: E402
from dfauto.stage6_validation import recognize_page  # noqa: E402

CASES = [
    ("lobby", LOG / "6g_tech_00_lobby_before_20261116_010306.png", "lobby", False),
    ("specops", LOG / "6g_tech_01_specops_after_20261116_010306.png", "specops", False),
    ("specops_3d", LOG / "6f_specops_specops3d_enter2_20261116_003347.png", "specops_3d", False),
    ("facility_tech_6g", LOG / "6g_tech_02_detail_after_20261116_010306.png", "facility_tech", True),
    ("facility_tech_fixture", ROOT / "tests/fixtures/screens/facility_detail_960.png", "facility_tech", True),
    ("facility_bullets", ROOT / "tests/fixtures/nav_frames/facility_bullets__06.png", "facility_bullets", True),
]


def main() -> int:
    p = pdefault()
    out = {"at": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
           "note": "离线真实截图回归；不访问游戏、不发送键鼠/总线动作",
           "cases": []}
    for name, path, expected, facility in CASES:
        img = cv2.imread(str(path))
        if img is None:
            out["cases"].append({"case": name, "result": "BLOCKED", "reason": "missing image"})
            continue
        lines = p.ocr(img, roi="full", use_cache=False)
        title = p.ocr(img, roi="facility_detail.title", use_cache=False) if facility else []
        r = recognize_page(p, lines, expected_state=expected,
                           optional_keywords=("制造",), title_lines=title,
                           title_roi="facility_detail.title" if facility else None)
        item = {
            "case": name, "path": str(path), "expected": expected,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest().upper(),
            "recognition": r.as_dict(),
            "texts": [str(x.text) for x in lines],
            "title_roi": "".join(str(x.text) for x in title),
        }
        if facility:
            item["facility_info"] = read_facility_info(
                lines, title_lines=title, product_grid_visible=True).as_dict()
        out["cases"].append(item)
    net = json.loads((ROOT / "data" / "ui_network.json").read_text(encoding="utf-8"))
    out["network"] = {
        "nodes": len(net["nodes"]), "edges": len(net["edges"]),
        "facility_tech": net["nodes"].get("facility_tech"),
        "facility_bullets": net["nodes"].get("facility_bullets"),
        "facility_edges": [e for e in net["edges"]
                           if e.get("from") in ("specops", "facility_tech", "facility_bullets")
                           and e.get("to") in ("facility_tech", "facility_bullets", "specops", "lobby")],
    }
    out["result"] = "PASS" if all(
        c.get("recognition", {}).get("state") == c.get("expected")
        for c in out["cases"] if c.get("recognition")) else "FAIL"
    result_path = LOG / "6h_offline_evidence.json"
    result_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("result:", out["result"], "evidence:", result_path)
    return 0 if out["result"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
