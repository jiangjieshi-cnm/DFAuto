"""6I-Overnight：制药台/防具台真实页面回归与网络一致性（离线）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
LOG = ROOT / "docs" / "audit" / "overnight_20261116"
NET = ROOT / "data" / "ui_network.json"
CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if (detail and not ok) else ""))


def main() -> int:
    from dfauto.facility_info import read_facility_info
    from dfauto.perception import default as pdefault
    from dfauto.stage6_validation import recognize_page

    p = pdefault()
    net = json.loads(NET.read_text(encoding="utf-8"))
    nodes, edges = net["nodes"], net["edges"]

    cases = [
        ("pharma", LOG / "overnight_pharma_02_detail_20261116_022933.png",
         "facility_pharma", "制药台"),
        ("armor", LOG / "overnight_armor_02_detail_20261116_023030.png",
         "facility_armor", "防具台"),
    ]
    for name, path, expected, display in cases:
        img = cv2.imread(str(path))
        check(f"{name} 真实截图存在", img is not None, str(path))
        if img is None:
            continue
        lines = p.ocr(img, roi="full", use_cache=False)
        title = p.ocr(img, roi="facility_detail.title", use_cache=False)
        title_text = "".join(str(x.text) for x in title)
        r = recognize_page(p, lines, expected_state=expected,
                           optional_keywords=("制造",), title_lines=title,
                           title_roi="facility_detail.title")
        check(f"{name} 识别={expected}", r.state == expected,
              str(r.as_dict()))
        check(f"{name} 标题 ROI={display}", display in title_text, title_text)
        check(f"{name} 状态非 UNKNOWN", r.status in ("PASS", "PASS_WITH_WARNINGS"),
              str(r.as_dict()))
        info = read_facility_info(lines, title_lines=title, product_grid_visible=True)
        check(f"{name} name={display}", info.facility_name == display, info.as_dict())
        check(f"{name} level=Lv.3（满级）", info.facility_level == "Lv.3（满级）", info.as_dict())
        for field in ("production_slots", "production_status", "material_quantities",
                      "remaining_time", "product_names"):
            check(f"{name}.{field}=UNKNOWN", getattr(info, field) == "UNKNOWN", info.as_dict())

    for fac in ("facility_pharma", "facility_armor"):
        check(f"{fac} 网络节点存在", fac in nodes)
        check(f"{fac} verify=fixture", nodes[fac]["recognition"]["verify"] == "fixture",
              str(nodes[fac]["recognition"]))
    pairs = {("specops", "facility_pharma"), ("facility_pharma", "specops"),
             ("specops", "facility_armor"), ("facility_armor", "specops")}
    for f, t in pairs:
        es = [e for e in edges if e.get("from") == f and e.get("to") == t]
        check(f"边 {f}->{t} 存在", bool(es))
        if es:
            e = es[0]
            check(f"边 {f}->{t} verify=fixture", e.get("verify") == "fixture", str(e.get("verify")))
            check(f"边 {f}->{t} retry=0", e.get("retry") == 0, str(e.get("retry")))
            check(f"边 {f}->{t} 无 home", e.get("on_error_next") is None, str(e.get("on_error_next")))

    check("所有导航边 submit=false", all(e.get("submit") is False for e in edges))
    check("网络 0 悬空/0 孤儿/全可达",
          not net["validation"]["dangling"] and not net["validation"]["orphans"]
          and not net["validation"]["unreachable"], str(net["validation"])[:200])

    failed = [c for c in CHECKS if not c[1]]
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    if failed:
        print("FAILED:", [c[0] for c in failed])
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
