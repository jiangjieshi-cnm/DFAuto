"""阶段 6G 回归：6F 真实截图的三层判定与稀疏 OCR 容错（离线，不碰游戏）。"""
from __future__ import annotations

import sys
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.perception import default as pdefault  # noqa: E402
from dfauto.stage6_validation import (  # noqa: E402
    frame_stability,
    validate_frame,
    verify_keywords,
)

LOG = ROOT / "docs" / "audit" / "stage6_logs"
CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if (detail and not ok) else ""))


def load_ocr(p, name: str):
    img = cv2.imread(str(LOG / name))
    assert img is not None, name
    lines = p.ocr(img, roi="full", use_cache=False)
    state = p.state(lines=lines)
    return lines, state


def main() -> int:
    p = pdefault()

    # 1) 6F 真实截图：页面分类与关键词验证分离
    lines, st = load_ocr(p, "6f_specops_before_20261116_003347.png")
    v = validate_frame(st, lines, expected_state="lobby",
                       required_keywords=("开始游戏",), optional_keywords=("行前备战",))
    check("6F 大厅真实截图页面分类=lobby", v.page.state == "lobby", str(v))
    check("6F 大厅真实截图整体 PASS", v.overall == "PASS", str(v))

    lines, st = load_ocr(p, "6f_specops_dept_20261116_003347.png")
    v = validate_frame(st, lines, expected_state="specops",
                       required_keywords=("技术中心",), optional_keywords=("进入特勤处",))
    check("6F 部门页真实截图页面分类=specops", v.page.state == "specops", str(v))
    check("6F 部门页真实截图整体 PASS", v.overall == "PASS", str(v))

    # 3D 特勤处真实截图只有稀疏 OCR（无“表情”），不得因此判页面失败
    lines, st = load_ocr(p, "6f_specops_specops3d_enter2_20261116_003347.png")
    v = validate_frame(st, lines, expected_state="specops_3d",
                       required_keywords=("开始游戏",), optional_keywords=("表情",))
    check("6F 3D 真实截图页面分类=specops_3d", v.page.state == "specops_3d", str(v))
    check("6F 3D 缺失“表情”只 WARN，不页面 FAIL",
          v.overall == "PASS_WITH_WARNINGS" and v.keywords.status == "WARN", str(v))

    lines, st = load_ocr(p, "6f_specops_ro_before_20261116_003430.png")
    v = validate_frame(st, lines, expected_state="specops_3d",
                       required_keywords=("开始游戏",), optional_keywords=("表情",))
    check("6F 只读起始真实截图整体 PASS_WITH_WARNINGS",
          v.page.state == "specops_3d" and v.overall == "PASS_WITH_WARNINGS", str(v))

    # 2) 真实 OCR 失败 -> BLOCKED；页面未知 -> UNKNOWN
    v = validate_frame(None, [], expected_state="specops_3d")
    check("无 OCR 文本 -> BLOCKED", v.overall == "BLOCKED", str(v))
    v = validate_frame(None, [], expected_state="specops_3d")
    check("页面未知 -> 不伪装 PASS", v.page.status == "UNKNOWN", str(v))

    # 3) 稳定性独立
    s = frame_stability(["specops_3d"] * 10)
    check("10 帧同状态 -> stable", s["stable"] and s["frames"] == 10, str(s))
    s = frame_stability(["specops_3d", None, "specops_3d"])
    check("未知帧 -> 非稳定", not s["stable"] and s["unknown_frames"] == 1, str(s))
    s = frame_stability(["specops", "specops_3d"])
    check("状态变化 -> 非稳定", not s["stable"], str(s))

    # 4) 关键词验证独立：缺失可选关键词只 WARN
    lines, _ = load_ocr(p, "6f_specops_specops3d_enter2_20261116_003347.png")
    k = verify_keywords(lines, required=("开始游戏",), optional=("表情", "制造"))
    check("缺失可选关键词只 WARN", k.status == "WARN" and "表情" in k.missing_optional, str(k))
    k = verify_keywords([], required=("开始游戏",))
    check("无文本关键词 -> NO_TEXT", k.status == "NO_TEXT", str(k))

    # 5) 真实 ROI 标题证据：技术中心详情截图（旧网络误归 facility_bullets）
    img = cv2.imread(str(ROOT / "tests" / "fixtures" / "screens" / "facility_detail_960.png"))
    assert img is not None
    title_lines = p.ocr(img, roi="facility_detail.title", use_cache=False)
    title_text = "".join(str(x.text) for x in title_lines)
    check("facility_detail.title ROI 读出“技术中心”", "技术中心" in title_text, title_text)

    failed = [c for c in CHECKS if not c[1]]
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    if failed:
        print("FAILED:", [c[0] for c in failed])
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
