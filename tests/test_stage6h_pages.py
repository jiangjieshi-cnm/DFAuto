"""阶段 6H：页面识别统一、设施分类与 UI Network 回归（离线，真实截图/无游戏输入）。

覆盖：
* 真实截图：lobby/specops/specops_3d/技术中心/工作台；
* 技术中心不得误识别为工作台；工作台正向；
* 非必要 OCR 缺失、ROI 缺失、低置信度、证据冲突、未知页面；
* 设施信息只读字段与 UNKNOWN；
* UI Network：facility_tech、facility_bullets 收窄、真实边、retry=0/无 home。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.facility_info import read_facility_info  # noqa: E402
from dfauto.ocr import TextLine  # noqa: E402
from dfauto.perception import StateResult, default as pdefault  # noqa: E402
from dfauto.stage6_validation import recognize_page  # noqa: E402

LOG = ROOT / "docs" / "audit" / "stage6_logs"
NET = ROOT / "data" / "ui_network.json"
CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if (detail and not ok) else ""))


def L(text: str) -> TextLine:
    return TextLine(text, 1.0, (0, 0, 10, 10))


def ocr(p, path: Path, roi: str = "full"):
    img = cv2.imread(str(path))
    assert img is not None, path
    return p.ocr(img, roi=roi, use_cache=False)


class FakeConflictPerception:
    def state_from_lines(self, lines):
        return StateResult("facility_bullets", 1.0, 1.0, ["满级"])


def main() -> int:
    p = pdefault()
    net = json.loads(NET.read_text(encoding="utf-8"))
    nodes, edges = net["nodes"], net["edges"]

    # ---------------- 真实截图页面分类
    cases = [
        ("6H lobby 真实截图", LOG / "6g_tech_00_lobby_before_20261116_010306.png", "lobby"),
        ("6H specops 真实截图", LOG / "6g_tech_01_specops_after_20261116_010306.png", "specops"),
        ("6H specops_3d 真实截图", LOG / "6f_specops_specops3d_enter2_20261116_003347.png", "specops_3d"),
        ("6H 技术中心真实截图", LOG / "6g_tech_02_detail_after_20261116_010306.png", "facility_tech"),
        ("6H 技术中心 fixture", ROOT / "tests/fixtures/screens/facility_detail_960.png", "facility_tech"),
        ("6H 工作台真实截图", ROOT / "tests/fixtures/nav_frames/facility_bullets__06.png", "facility_bullets"),
    ]
    for name, path, expected in cases:
        lines = ocr(p, path)
        title = ocr(p, path, "facility_detail.title") if expected.startswith("facility_") else []
        r = recognize_page(p, lines, expected_state=expected,
                           optional_keywords=("制造",), title_lines=title,
                           title_roi="facility_detail.title" if title else None)
        check(name, r.state == expected and r.status in ("PASS", "PASS_WITH_WARNINGS"), str(r.as_dict()))
        check(name + " 结果字段完整",
              {"state", "confidence", "evidence", "warnings", "recognition_source"} <= set(r.as_dict()),
              str(r.as_dict()))

    # 技术中心不得误识别为工作台
    lines = ocr(p, LOG / "6g_tech_02_detail_after_20261116_010306.png")
    title = ocr(p, LOG / "6g_tech_02_detail_after_20261116_010306.png", "facility_detail.title")
    r = recognize_page(p, lines, expected_state="facility_tech", title_lines=title,
                       title_roi="facility_detail.title")
    check("技术中心不得识别为 facility_bullets", r.state == "facility_tech" and r.state != "facility_bullets",
          str(r.as_dict()))

    # ---------------- 非必要 OCR 缺失 / ROI 缺失 / 低置信度 / 冲突 / 未知
    r = recognize_page(p, lines, expected_state="facility_tech",
                       optional_keywords=("不存在关键词",), title_lines=title,
                       title_roi="facility_detail.title")
    check("非必要关键词缺失 -> PASS_WITH_WARNINGS",
          r.status == "PASS_WITH_WARNINGS" and r.state == "facility_tech", str(r.as_dict()))

    r = recognize_page(p, lines, expected_state="facility_tech",
                       title_lines=[], title_roi="facility_detail.title")
    check("ROI OCR 缺失不判页面失败",
          r.state == "facility_tech" and r.status == "PASS_WITH_WARNINGS"
          and any("标题 ROI" in w for w in r.warnings), str(r.as_dict()))

    d3 = ocr(p, LOG / "6f_specops_specops3d_enter2_20261116_003347.png")
    r = recognize_page(p, d3, expected_state="specops_3d", min_confidence=0.9)
    check("低置信度 -> UNKNOWN", r.status == "UNKNOWN" and r.state is None, str(r.as_dict()))

    r = recognize_page(FakeConflictPerception(), [L("技术中心"), L("制造")],
                       expected_state="facility_tech", title_lines=[L("技术中心")],
                       title_roi="facility_detail.title")
    check("StateGraph 与 ROI 冲突 -> UNKNOWN", r.status == "UNKNOWN" and r.state is None,
          str(r.as_dict()))

    r = recognize_page(p, [], expected_state="lobby")
    check("无 OCR / 未知页面 -> UNKNOWN", r.status == "UNKNOWN" and r.state is None,
          str(r.as_dict()))

    # ---------------- 设施信息
    info = read_facility_info(lines, title_lines=title, product_grid_visible=True)
    check("设施名称=技术中心", info.facility_name == "技术中心", info.as_dict())
    check("设施等级=Lv.3（满级）", info.facility_level == "Lv.3（满级）", info.as_dict())
    for field in ("production_slots", "production_status", "material_quantities",
                  "remaining_time", "product_names"):
        check(f"{field}=UNKNOWN", getattr(info, field) == "UNKNOWN", info.as_dict())
    check("产品图标名称未实现 -> product_names UNKNOWN", info.product_names == "UNKNOWN",
          info.as_dict())

    # ---------------- UI Network
    check("网络包含 facility_tech", "facility_tech" in nodes)
    tech = nodes.get("facility_tech", {})
    check("facility_tech 签名含技术中心+制造",
          {"技术中心", "制造"} <= set(tech.get("signature", [])), str(tech.get("signature")))
    check("facility_tech verify=fixture", tech.get("recognition", {}).get("verify") == "fixture",
          str(tech.get("recognition")))

    bullets = nodes.get("facility_bullets", {})
    check("facility_bullets 正向含工作台+制造",
          {"工作台", "制造"} <= set(bullets.get("signature", [])), str(bullets.get("signature")))
    check("facility_bullets 负向排除技术中心",
          "技术中心" in bullets.get("negative", []), str(bullets.get("negative")))

    tech_entry = [e for e in edges if e.get("from") == "specops" and e.get("to") == "facility_tech"]
    check("存在 specops→facility_tech 入口边", bool(tech_entry))
    if tech_entry:
        e = tech_entry[0]
        check("技术中心入口按文本定位",
              any(st.get("type") == "click_text" and st.get("text") == "技术中心" for st in e["steps"]),
              str(e["steps"]))
        check("技术中心入口 verify=fixture", e.get("verify") == "fixture", str(e.get("verify")))
        check("技术中心入口 retry=0", e.get("retry") == 0, str(e.get("retry")))
        check("技术中心入口 on_error_next=None", e.get("on_error_next") is None, str(e.get("on_error_next")))

    tech_back = [e for e in edges if e.get("from") == "facility_tech" and e.get("to") == "specops"]
    check("存在 facility_tech→specops ESC 返回边",
          bool(tech_back) and tech_back[0].get("verify") == "fixture"
          and tech_back[0].get("retry") == 0, str(tech_back[:1]))

    specops_lobby = [e for e in edges if e.get("from") == "specops" and e.get("to") == "lobby"]
    check("存在 specops→lobby ESC 返回边（6G 已验证）",
          bool(specops_lobby) and specops_lobby[0].get("verify") == "fixture", str(specops_lobby[:1]))

    for fac in ("facility_pharma", "facility_armor"):
        check(f"{fac} 6I 后为 fixture", nodes.get(fac, {}).get("recognition", {}).get("verify") == "fixture",
              str(nodes.get(fac, {}).get("recognition")))
        es = [e for e in edges if e.get("from") == "specops" and e.get("to") == fac]
        check(f"{fac} 入口不自动重试", bool(es) and all(e.get("retry") == 0 and e.get("on_error_next") is None for e in es),
              str(es[:1]))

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
