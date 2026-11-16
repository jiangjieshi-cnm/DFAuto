# -*- coding: utf-8 -*-
"""合并/规整 ui_click_map.json：补锚点、去重配方、写版本号."""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
P = ROOT / "data" / "ui_click_map.json"

CRAFT_ANCHORS = {
    "参考价格": [0.358, 0.204],
    "参考价格税后价": [0.378, 0.245],
    "仓库数量": [0.358, 0.286],
    "材料": [0.328, 0.817],
    "右下拉满": [0.327, 0.918],
    "主按钮(一键补齐/收货/生产)": [0.877, 0.883],
}

DETAIL_ANCHORS = {
    "在售最低价": [0.1411, 0.1723],
    "数量滑条": [0.800, 0.738],
    "数量加": [0.936, 0.738],
    "数量减": [0.746, 0.738],
    "平均单价": [0.869, 0.810],
    "购买按钮": [0.851, 0.851],
    "兑换按钮": [0.849, 0.863],
}


def norm_name(s: str) -> str:
    t = "".join(str(s).split()).lower()
    t = t.replace("×", "x").replace("i", "1").replace("l", "1")
    return t


def dedupe(recipes: list[dict]) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for r in recipes:
        n = norm_name(r["name"])
        # 去掉表示数量的数字尾缀（*120 / 120 / 20）
        core = re.sub(r"\d{1,3}$", "", n)
        if core in seen or len(core) < 4:
            continue
        seen.add(core)
        out.append(r)
    return out


def main() -> int:
    d = json.loads(P.read_text(encoding="utf-8"))
    d["version"] = 2
    screens = d["screens"]
    for key in ("craft_bullets", "craft_pharma", "craft_armor"):
        s = screens.get(key)
        if not s:
            continue
        s["anchors"] = dict(CRAFT_ANCHORS)
        s["recipes"] = dedupe(s.get("recipes", []))
        s["note"] = "配方行坐标为当前滚动档 scroll_steps 下位置；执行时先滚到顶再滚 scroll_steps 档"
    det = screens.get("market_item_detail")
    if det:
        det["anchors"] = dict(DETAIL_ANCHORS)
        det["entry"] = "交易行→购买→弹药→口径→点弹种格子"
        det["note"] = "点绿色购买条=立即买入（无确认弹窗，实测买 1 发 TTV 成功）"
    screens.setdefault("specops_3d", {})["anchors"] = {
        "表情": [0.9836, 0.9085],
        "开始游戏": [0.5078, 0.9129],
        "note": "第一人称特勤处：大厅 TAB 进入，再 TAB 返回；表格右上角无顶栏",
    }
    screens.setdefault("lobby_anchors", {})
    screens["lobby_anchors"] = {
        "layer": 0,
        "anchors": {
            "顶栏_开始游戏": [0.101, 0.051], "顶栏_仓库": [0.168, 0.051],
            "顶栏_特战干员": [0.235, 0.051], "顶栏_部门": [0.303, 0.051],
            "顶栏_交易行": [0.371, 0.051], "顶栏_特勤处": [0.439, 0.051],
            "顶栏_改枪台": [0.507, 0.051],
            "行前备战": [0.862, 0.894],
            "识别锚点_右下角加号": [0.845, 0.978],
            "回退锚点_准星": [0.526, 0.894],
        },
    }
    P.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    print("screens:", list(screens.keys()))
    for key in ("craft_bullets", "craft_pharma", "craft_armor"):
        print(key, len(screens[key]["recipes"]), "recipes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
