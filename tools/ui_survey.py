# -*- coding: utf-8 -*-
"""游戏内 UI 点击坐标采集器（物理+逻辑坐标）——交易行子弹栏目 / 特勤处制造页.

所有点击经提权代理(live_cli)执行；截图本地做高清 OCR(scale=2.5) 精确定位。
输出：data/ui_click_map.json（增量合并）；截图存 _shots/survey/。

用法：
  python tools/ui_survey.py ammo          # 交易行-购买-弹药：所有口径 + 弹种格子
  python tools/ui_survey.py detail        # 采样一个子弹购买详情页
  python tools/ui_survey.py specops       # 特勤处总览 / 3D / 三设施制造页
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "src"))

from live_cli import send  # noqa: E402
from dfauto.ocr import Ocr  # noqa: E402

OUT = ROOT / "data" / "ui_click_map.json"
SHOTS = ROOT / "_shots" / "survey"
SHOTS.mkdir(parents=True, exist_ok=True)
_OCR = Ocr()


# ------------------------------------------------------------------ 基础动作
def cap(tag: str) -> tuple[list[dict], str]:
    r = send("cap", {"tag": tag}, timeout=180)
    shot = r.get("shot") or ""
    lines = ocr_shot(shot)
    return lines, shot


SIDEBAR_CROP = (0.0, 0.14, 0.16, 0.96)  # x0,y0,x1,y1（左栏）


def cap_sidebar(tag: str) -> tuple[list[dict], str]:
    """只对左侧栏做高清 OCR（scale=4.5），返回全文归一化坐标."""
    r = send("cap", {"tag": tag}, timeout=180)
    shot = r.get("shot") or ""
    img = cv2.imread(shot)
    if img is None:
        return [], shot
    h, w = img.shape[:2]
    x0, y0, x1, y1 = SIDEBAR_CROP
    crop = img[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]
    out = []
    for ln in _OCR.read(crop, scale=4.5):
        bx0, by0, bx1, by1 = ln.box
        cw, ch = crop.shape[1], crop.shape[0]
        nx = x0 + (bx0 + bx1) / 2 / cw * (x1 - x0)
        ny = y0 + (by0 + by1) / 2 / ch * (y1 - y0)
        out.append({"text": ln.text, "score": round(float(ln.score), 2),
                    "x": round(nx, 4), "y": round(ny, 4)})
    out.sort(key=lambda z: (z["y"], z["x"]))
    return out, shot


def ocr_shot(shot: str, scale: float = 2.5) -> list[dict]:
    img = cv2.imread(shot)
    if img is None:
        return []
    h, w = img.shape[:2]
    out = []
    for ln in _OCR.read(img, scale=scale):
        x0, y0, x1, y1 = ln.box
        out.append({"text": ln.text, "score": round(float(ln.score), 2),
                    "x": round((x0 + x1) / 2 / w, 4), "y": round((y0 + y1) / 2 / h, 4),
                    "x0": round(x0 / w, 4), "x1": round(x1 / w, 4),
                    "y0": round(y0 / h, 4), "y1": round(y1 / h, 4)})
    out.sort(key=lambda z: (z["y"], z["x"]))
    return out


def clickn(nx: float, ny: float, tag: str, wait: float = 1.6) -> list[dict]:
    r = send("click", {"nx": float(nx), "ny": float(ny), "tag": tag, "wait": float(wait)},
             timeout=240)
    return ocr_shot(r.get("shot") or "")


def wheel(n: int, at: list[float], tag: str, wait: float = 0.9) -> list[dict]:
    r = send("wheel", {"n": int(n), "at": at, "tag": tag, "wait": float(wait)}, timeout=240)
    return ocr_shot(r.get("shot") or "")


def key(k: str, tag: str, wait: float = 1.2) -> list[dict]:
    r = send("key", {"key": k, "tag": tag, "wait": float(wait)}, timeout=240)
    return ocr_shot(r.get("shot") or "")


def blob(lines: list[dict]) -> str:
    return "".join(z["text"] for z in lines)


def norm(s: str) -> str:
    return "".join(str(s or "").split()).lower()


def load_map() -> dict:
    if OUT.exists():
        return json.loads(OUT.read_text(encoding="utf-8"))
    return {"version": 1, "client_size": [960, 540],
            "generated_at": datetime.now().isoformat(timespec="seconds"), "screens": {}}


def save_map(m: dict) -> None:
    m["generated_at"] = datetime.now().isoformat(timespec="seconds")
    OUT.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")


# ------------------------------------------------------------------ 通用导航
NAV = {"交易行": (0.371, 0.051), "特勤处": (0.439, 0.051), "部门": (0.303, 0.051),
       "仓库": (0.168, 0.051), "购买": (0.102, 0.103), "出售": (0.169, 0.103),
       "交易记录": (0.236, 0.103), "弹药": (0.066, 0.454), "进入特勤处": (0.865, 0.831),
       "升级制造": (0.103, 0.101), "工作台": (0.304, 0.246), "制药台": (0.119, 0.572),
       "防具台": (0.304, 0.572), "制造": (0.806, 0.837), "anchor": (0.526, 0.894)}
NAV_WORDS = {"开始游戏", "仓库", "特战干员", "部门", "交易行", "特勤处", "改枪台",
             "购买", "出售", "交易记录", "请输入想要查找的商品", "升级制造", "收藏",
             "钓鱼", "模式", "进入特勤处", "行前备战", "显示装备"}


def is_lobby(lines: list[dict]) -> bool:
    b = blob(lines)
    return ("行前备战" in b) or ("显示装备" in b and "交易行" in b)


def is_mode_select(lines: list[dict]) -> bool:
    b = blob(lines)
    return ("烽火地带" in b and "全面战场" in b and "退出游戏" in b)


def home_to_lobby(max_rounds: int = 5) -> tuple[bool, list[dict]]:
    """回大厅：识别大厅锚点(行前备战/右下角+)；不是则 ESC×6+锚点；若进第一人称特勤处则按 TAB 返回."""
    lines: list[dict] = []
    for _ in range(max_rounds):
        lines, shot = cap("survey_home_probe")
        if is_lobby(lines):
            return True, lines
        if is_mode_select(lines):
            clickn(0.11, 0.845, "survey_mode_play", 3.0)
            clickn(0.11, 0.845, "survey_mode_play2", 3.0)
            continue
        for i in range(6):
            lines = key("esc", f"survey_esc_{i}", 0.9)
        clickn(NAV["anchor"][0], NAV["anchor"][1], "survey_anchor", 1.5)
        lines, _ = cap("survey_home_after_anchor")
        if is_lobby(lines):
            return True, lines
        # 第一人称特勤处：单按 TAB 回大厅
        key("tab", "survey_home_tab", 1.5)
        lines, _ = cap("survey_home_after_tab")
        if is_lobby(lines):
            return True, lines
    lines, _ = cap("survey_home_final")
    return is_lobby(lines), lines


def ensure_sidebar_top() -> list[dict]:
    """把左栏滚到顶（检测顶部类别可见）."""
    lines: list[dict] = []
    for i in range(12):
        lines, _ = cap_sidebar(f"survey_sbtop_{i}")
        for z in lines:
            if z["y"] < 0.36 and any(w in z["text"] for w in ("收藏", "收票", "枪械", "抢铺", "装备")):
                return lines
        wheel(4, [0.09, 0.45], f"survey_sbup_{i}", 0.8)
    return lines


def open_tradehall_ammo() -> list[dict]:
    lines, _ = cap_sidebar("survey_pre_tradehall")
    if "请输入" not in blob(lines) and "购买" not in blob(lines):
        clickn(*NAV["交易行"], "survey_open_tradehall", 2.2)
        lines, _ = cap_sidebar("survey_after_tradehall")
    for attempt in range(3):
        lines = ensure_sidebar_top()
        clickn(0.066, 0.226, "survey_cat_fav", 1.4)   # 收藏 → 收起子菜单
        clickn(0.066, 0.455, "survey_cat_ammo", 2.0)  # 弹药 → 展开
        lines, _ = cap_sidebar("survey_expanded")
        if any(match_caliber(z["text"]) for z in lines):
            return lines
        if attempt == 1:
            clickn(*NAV["交易行"], "survey_reopen_tradehall", 2.0)
    return lines


GRID_CROP = (0.18, 0.11, 1.0, 0.95)


def cap_grid(tag: str) -> tuple[list[dict], str]:
    """对右侧商品网格做高清 OCR（scale=3.5）."""
    r = send("cap", {"tag": tag}, timeout=180)
    shot = r.get("shot") or ""
    img = cv2.imread(shot)
    if img is None:
        return [], shot
    h, w = img.shape[:2]
    x0, y0, x1, y1 = GRID_CROP
    crop = img[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]
    out = []
    for ln in _OCR.read(crop, scale=3.5):
        bx0, by0, bx1, by1 = ln.box
        cw, ch = crop.shape[1], crop.shape[0]
        nx = x0 + (bx0 + bx1) / 2 / cw * (x1 - x0)
        ny = y0 + (by0 + by1) / 2 / ch * (y1 - y0)
        out.append({"text": ln.text, "score": round(float(ln.score), 2),
                    "x": round(nx, 4), "y": round(ny, 4)})
    out.sort(key=lambda z: (z["y"], z["x"]))
    return out, shot


EXPECT_CALIBERS = [".357 Magnum", ".45 ACP", ".50 AE", "12 Gauge", "12.7x55mm",
                   "4.6x30mm", "5.45x39mm", "5.56x45mm", "5.7x28mm", "5.8x42mm",
                   "6.8x51mm", "7.62x39mm", "7.62x51mm", "7.62x54r", "9x19mm",
                   "9x39mm", ".300 BLK", "箭矢", "45-70 Govt"]

ALIASES = {
    "能天": "箭矢", "脆天": "箭矢", "箭矢": "箭矢",
    "12gaoge": "12 Gauge", "12ga": "12 Gauge", "126a": "12 Gauge",
    "4578gevt": "45-70 Govt", "457b5ovt": "45-70 Govt", "4570govt": "45-70 Govt",
    "bobblk": ".300 BLK", "300blk": ".300 BLK", "388blk": ".300 BLK",
    "b57magnun": ".357 Magnum", "天": "箭矢", "脆天": "箭矢", "能天": "箭矢",
    "4630": "4.6x30mm", "4630mm": "4.6x30mm", "46x30mm": "4.6x30mm",
    "boble": ".300 BLK", "boblk": ".300 BLK", "bobk": ".300 BLK", "bo8lk": ".300 BLK",
}


def cal_norm(s: str) -> str:
    t = norm(s).replace("×", "x").replace("—", "-").replace("－", "-")
    return "".join(ch for ch in t if ch.isalnum() or ch in "x-")


_CAL_NORMS = {cal_norm(e): e for e in EXPECT_CALIBERS}
_CAL_DIGITS = {cal_norm(e): "".join(ch for ch in cal_norm(e) if ch.isdigit())
               for e in EXPECT_CALIBERS}


def match_caliber(text: str) -> str | None:
    import difflib
    t = cal_norm(text)
    if not t:
        return None
    if t in ALIASES:
        return ALIASES[t]
    if t in _CAL_NORMS:
        return _CAL_NORMS[t]
    digits = "".join(ch for ch in t if ch.isdigit())
    if digits:
        exact = [k for k, d in _CAL_DIGITS.items() if d == digits]
        if len(exact) == 1:
            return _CAL_NORMS[exact[0]]
    keys = list(_CAL_NORMS)
    got = difflib.get_close_matches(t, keys, n=1, cutoff=0.45)
    return _CAL_NORMS[got[0]] if got else None


# ------------------------------------------------------------------ 阶段 A：弹药口径全量
PARENT_CATS = {"收集品", "消耗品", "钥匙", "装备", "配件", "弹药", "收藏", "钓鱼"}


def is_caliber(text: str) -> bool:
    t = text.strip()
    if len(t) < 3 or len(t) > 16:
        return False
    if any(w in t for w in ("请输入", "进人", "世界", "UI0", "CN", "弹药", "收集", "消耗", "钥匙")):
        return False
    tokens = ("mm", "MM", "x", "×", "BLK", "Magnum", "ACP", "AE", "号", "箭", "Govt", "SLAP")
    if not any(tok in t for tok in tokens):
        return False
    # 必须含数字（口径）或 .300 BLK
    return any(ch.isdigit() for ch in t) or "BLK" in t


def caliber_key(text: str) -> str:
    t = norm(text).replace("×", "x")
    # 去掉 OCR 常见的分隔噪声：只保留字母数字与 x
    core = "".join(ch for ch in t if ch.isalnum() or ch == "x")
    # 归一 7.62x51 / 7.62×51 / 7.6251 之类：提取所有数字段
    digits = "".join(ch for ch in t if ch.isdigit())
    letters = "".join(ch for ch in t if ch.isalpha())
    return f"{digits}|{letters[:6]}"


def reset_ammo_top() -> list[dict]:
    """点「收藏」收起子菜单，再点「弹药」重新展开 → 口径列表回到顶部."""
    lines = clickn(0.066, 0.225, "survey_cat_collect", 1.4)
    lines = clickn(0.066, 0.454, "survey_cat_ammo", 2.0)
    return lines


def sidebar_top() -> list[dict]:
    lines: list[dict] = []
    for i in range(14):
        lines, _ = cap_sidebar(f"survey_top_{i}")
        if any("Magn" in z["text"] for z in lines):
            return lines
        wheel(4, [0.09, 0.45], f"survey_up_{i}", 0.8)
    return lines


def identify_by_grid(items: list[dict]) -> str | None:
    blob_txt = " ".join(it["name"].upper() for it in items)
    if "4630" in blob_txt or "4.6X30" in blob_txt:
        return "4.6x30mm"
    if "300BLK" in blob_txt or "TTV" in blob_txt or "TAC" in blob_txt:
        return ".300 BLK"
    if "箭" in blob_txt or "矢" in blob_txt:
        return "箭矢"
    return None


def phase_ammo(m: dict) -> dict:
    m["screens"].pop("tradehall_ammo", None)
    lines = open_tradehall_ammo()
    lines = sidebar_top()
    print("顶部标志(.357):", any("357" in z["text"] for z in lines))
    calibers: dict[str, dict] = {}
    steps = 0
    while steps <= 12:
        lines, _ = cap_sidebar(f"survey_ammo_sb_{steps}")
        bottom = any(z["text"].strip() in ("收集品", "消耗品", "钥匙") for z in lines)
        rows = []
        for z in lines:
            if not (0.075 <= z["x"] <= 0.125):
                continue  # 只有缩进的子项才是口径
            canon = match_caliber(z["text"])
            if canon and canon not in calibers:
                rows.append((canon, z))
        for canon, z in rows:
            c = {"name": canon, "scroll_steps": steps,
                 "sidebar_ocr": z["text"],
                 "click_norm": [round(z["x"], 4), round(z["y"], 4)]}
            clickn(c["click_norm"][0], c["click_norm"][1], f"survey_sel_{len(calibers)}", 2.0)
            grid, shot = cap_grid(f"survey_grid_{len(calibers)}")
            c["items"] = parse_grid(grid)
            c["grid_shot"] = Path(shot).name if shot else None
            calibers[canon] = c
            print(f"  档{steps} {canon}: {len(c['items'])} 个弹种")
        # 补齐 OCR 漏识别导致的行间空隙
        ys = sorted((z["y"], canon) for canon, z in rows)
        for i in range(len(ys) - 1):
            gap = ys[i + 1][0] - ys[i][0]
            if gap < 0.075:
                continue
            for k in range(1, int(round(gap / 0.048))):
                ymid = round(ys[i][0] + 0.048 * k, 4)
                clickn(0.088, ymid, f"survey_gap_{steps}_{k}", 1.8)
                grid, shot = cap_grid(f"survey_gapgrid_{steps}_{k}")
                items = parse_grid(grid)
                canon = identify_by_grid(items)
                if canon and canon not in calibers and items:
                    calibers[canon] = {"name": canon, "scroll_steps": steps,
                                       "sidebar_ocr": f"gap@{ymid}",
                                       "click_norm": [0.088, ymid], "items": items,
                                       "grid_shot": Path(shot).name if shot else None}
                    print(f"  档{steps} [补] {canon}: {len(items)} 个弹种 @{ymid}")
        steps += 1
        if bottom and rows:
            break
        if bottom:
            break
        wheel(-3, [0.09, 0.45], f"survey_ammo_down_{steps}", 1.0)
    m["screens"]["tradehall_ammo"] = {
        "layer": 1, "entry": "交易行→购买→左栏「弹药」",
        "sidebar_scroll_note": "先滚到顶，之后每次 wheel(-3) 计 1 档；口径是缩进子项（x≈0.08）",
        "calibers": list(calibers.values()),
    }
    save_map(m)
    return m


def parse_grid(lines: list[dict]) -> list[dict]:
    """从购买网格 OCR 里解析 子弹名+价格+点击坐标（价格在名字右下方 / 正下方）."""
    items: list[dict] = []
    cand = []
    for z in lines:
        if z["x"] < 0.18 or z["y"] < 0.12 or z["y"] > 0.93:
            continue
        t = z["text"].strip()
        if not t or t in NAV_WORDS or len(t) < 4:
            continue
        if any(w in t for w in ("请输入", "进人", "世界", "CN", "UI0")):
            continue
        if t.replace(",", "").replace(".", "").replace("$", "").isdigit():
            continue
        if not (any(ch.isdigit() for ch in t) or any(k in t for k in ("箭", "矢", "弹"))):
            continue
        cand.append(z)
    for z in cand:
        price = None
        best = 9.9
        for p in lines:
            if p["x"] < 0.18 or p["y"] <= z["y"]:
                continue
            t = p["text"].strip().replace(",", "").replace("$", "").replace(".", "")
            if not (t.isdigit() and len(t) >= 2):
                continue
            dy = p["y"] - z["y"]
            dx = abs(p["x"] - z["x"])
            if not (0.02 < dy < 0.17) or dx > 0.26:
                continue
            score = dy + dx * 0.15
            if score < best:
                best = score
                price = int(t)
        if not price:
            continue
        items.append({"name": z["text"].strip(),
                      "click_norm": [round(z["x"], 4), round(z["y"], 4)],
                      "price": price})
    seen_n: set[str] = set()
    out = []
    for it in items:
        k = norm(it["name"])
        if k in seen_n:
            continue
        seen_n.add(k)
        out.append(it)
    return out


# ------------------------------------------------------------------ 阶段 B：购买详情页采样
def phase_detail(m: dict) -> dict:
    open_tradehall_ammo()
    # 滚到口径列表能看到 .300 BLK 的位置（按记录档位）
    cal = next((c for c in m["screens"].get("tradehall_ammo", {}).get("calibers", [])
                if "300" in c["name"]), None)
    if cal is None:
        print("未找到 .300 BLK 口径")
        return m
    steps = int(cal.get("scroll_steps", 1))
    row = None
    for attempt in range(5):
        if attempt:
            wheel(-3, [0.09, 0.45], f"survey_detail_down_{attempt}", 0.9)
        lines, _ = cap_sidebar(f"survey_detail_sb_{attempt}")
        for z in lines:
            if ("300" in z["text"] or "BLK" in z["text"].upper()
                    or "BOB" in z["text"].upper() or "38BLK" in z["text"].upper()):
                row = z
                break
        if row is not None:
            break
    if row is None:
        print("侧栏未找到 .300 BLK 行")
        return m
    clickn(row["x"], row["y"], "survey_detail_cal", 2.0)
    grid, _ = cap_grid("survey_detail_grid")
    item = next((it for it in parse_grid(grid) if "TTV" in it["name"].upper()), None)
    if item is None:
        print("网格未找到 TTV 格子")
        return m
    clickn(item["click_norm"][0], item["click_norm"][1], "survey_detail_item", 2.5)
    lines, shot = cap("survey_detail_page")
    anchors = {}
    for z in lines:
        t = z["text"]
        if "在售最低价" in t and "最低价" not in anchors:
            anchors["最低价"] = [round(z["x"], 4), round(z["y"], 4)]
        if "数量" in t and "数量" not in anchors:
            anchors["数量"] = [round(z["x"], 4), round(z["y"], 4)]
        if "平均单价" in t and "平均单价" not in anchors:
            anchors["平均单价"] = [round(z["x"], 4), round(z["y"], 4)]
        if t.strip() in ("购买", "兑换") and t.strip() not in anchors:
            anchors[t.strip()] = [round(z["x"], 4), round(z["y"], 4)]
    m["screens"]["market_item_detail"] = {
        "layer": 2,
        "entry": "交易行→购买→弹药→.300 BLK→点「.300 BLK TTV」格子",
        "sample_item": ".300 BLK TTV",
        "anchors": anchors,
        "screenshot": Path(shot).name if shot else None,
        "ocr_sample": [z["text"] for z in lines][:40],
    }
    save_map(m)
    print("详情页 anchors:", anchors)
    key("esc", "survey_detail_back", 1.6)
    return m


def ensure_specops() -> list[dict]:
    lines, _ = cap("survey_specops_probe")
    if "技术中心" in blob(lines) or "升级制造" in blob(lines):
        return lines
    return clickn(*NAV["特勤处"], "survey_specops", 2.5)


# ------------------------------------------------------------------ 阶段 C：特勤处
def phase_specops(m: dict) -> dict:
    ok, lines = home_to_lobby()
    print("回大厅:", ok)
    lines = ensure_specops()
    cards = {}
    for z in lines:
        for name in ("技术中心", "工作台", "仓库", "指挥中心", "训练中心", "靶场",
                     "制药台", "防具台", "潜水中心", "收藏室", "洗消舱", "进入特勤处"):
            if name in z["text"] and name not in cards:
                cards[name] = [round(z["x"], 4), round(z["y"], 4)]
    m["screens"]["specops"] = {"layer": 1, "anchors": cards,
                               "entry": "大厅→顶栏「特勤处」"}
    # 3D 特勤处（第一人称）：大厅按 TAB 进入，再按 TAB 返回大厅
    home_to_lobby()
    key("tab", "survey_3d_enter", 1.8)
    lines, shot = cap("survey_3d_page")
    anchors_3d = {}
    for z in lines:
        if z["y"] > 0.85 and z["x"] > 0.90 and "表情" not in anchors_3d:
            anchors_3d["表情"] = [round(z["x"], 4), round(z["y"], 4)]
        if "开始游戏" in z["text"] and z["y"] > 0.85:
            anchors_3d["开始游戏"] = [round(z["x"], 4), round(z["y"], 4)]
    m["screens"]["specops_3d"] = {
        "layer": 1, "name": "第一人称特勤处",
        "entry": "大厅按 TAB", "exit": "再按 TAB 回大厅",
        "anchors": anchors_3d,
        "screenshot": Path(shot).name if shot else None,
        "ocr_sample": [z["text"] for z in lines][:30],
    }
    key("tab", "survey_3d_exit", 1.8)
    lines, _ = cap("survey_back_lobby_check")
    print("  3D特勤处→TAB返回大厅:", is_lobby(lines), "anchors:", anchors_3d)
    ensure_specops()
    FAC_TAG = {"工作台": "bullets", "制药台": "pharma", "防具台": "armor"}
    for fac in ("工作台", "制药台", "防具台"):
        ftag = FAC_TAG[fac]
        if fac not in cards:
            continue
        clickn(*cards[fac], f"survey_fac_{ftag}", 1.2)
        det_lines: list[dict] = []
        for _ in range(7):
            det_lines, _ = cap("survey_fac_detail")
            if "满级" in blob(det_lines) or "制造" in blob(det_lines):
                break
            time.sleep(0.8)
        time.sleep(1.0)  # 等浮层动画结束再点按钮
        det_manuf = None
        for z in det_lines:
            t = z["text"].strip()
            if ("制造" in t and "升级制造" not in t and z["x"] > 0.6 and z["y"] > 0.7):
                det_manuf = [round(z["x"], 4), round(z["y"], 4)]
        if det_manuf:
            clickn(*det_manuf, f"survey_fac_manuf_{ftag}", 2.2)
        else:
            clickn(*NAV["制造"], f"survey_fac_manuf_{ftag}", 2.2)
        lines: list[dict] = []
        for _ in range(7):
            lines, _ = cap(f"survey_craft_probe_{ftag}")
            b = blob(lines)
            if "参考价格" in b or "仓库数量" in b or ("全部类型" in b and "品质" in b):
                break
            time.sleep(0.8)
        b = blob(lines)
        if "参考价格" not in b and "仓库数量" not in b and "全部类型" not in b:
            print(f"  [{fac}] 未进入制造页")
            key("esc", f"survey_fac_escape_{ftag}", 1.5)
            continue
        recipes: list[dict] = []
        seen: set[str] = set()
        steps = 0
        anchors: dict[str, list[float]] = {}
        while steps <= 6:
            lines, _ = cap(f"survey_craft_{ftag}_{steps}")
            for z in lines:
                t = z["text"]
                if "参考价格" in t and "参考价格" not in anchors:
                    anchors["参考价格"] = [round(z["x"], 4), round(z["y"], 4)]
                if "仓库数量" in t and "仓库数量" not in anchors:
                    anchors["仓库数量"] = [round(z["x"], 4), round(z["y"], 4)]
                if t.strip() == "材料" and "材料" not in anchors:
                    anchors["材料"] = [round(z["x"], 4), round(z["y"], 4)]
                for btn in ("一键补齐", "收货", "收获", "中止", "生产"):
                    if btn in t and btn not in anchors:
                        anchors[btn] = [round(z["x"], 4), round(z["y"], 4)]
            for r in parse_recipes(lines):
                k = norm(r["name"])
                if k in seen:
                    continue
                seen.add(k)
                r["scroll_steps"] = steps
                recipes.append(r)
            steps += 1
            wheel(-3, [0.14, 0.55], f"survey_craft_scroll_{ftag}_{steps}", 0.9)
        m["screens"][f"craft_{ftag}"] = {
            "layer": 3, "facility": fac, "entry": f"特勤处→{fac}→「制造」",
            "anchors": anchors, "recipes": recipes,
        }
        print(f"  {fac}: {len(recipes)} 个配方行, anchors={list(anchors)}")
        key("esc", f"survey_craft_{ftag}_back1", 1.4)
        key("esc", f"survey_craft_{ftag}_back2", 1.4)
    save_map(m)
    return m


def parse_recipes(lines: list[dict]) -> list[dict]:
    """制造页左侧配方列表：x≈0.1~0.2, y 0.15~0.93，含 *120 之类的行."""
    out = []
    for z in lines:
        if z["x"] > 0.26 or z["y"] < 0.13 or z["y"] > 0.94:
            continue
        t = z["text"].strip()
        if len(t) < 4 or t in NAV_WORDS:
            continue
        if any(w in t for w in ("请输入", "进人", "世界", "CN", "UI0", "价格", "全部类型",
                                "已解锁", "已解楼", "品质", "参考价格", "仓库数量", "材料",
                                "升级制造", "制造")):
            continue
        out.append({"name": t, "click_norm": [round(z["x"], 4), round(z["y"], 4)]})
    return out


def main(argv: list[str]) -> int:
    phase = argv[0] if argv else "ammo"
    m = load_map()
    if phase == "ammo":
        phase_ammo(m)
    elif phase == "detail":
        phase_detail(m)
    elif phase == "specops":
        phase_specops(m)
    elif phase == "lobby":
        print(home_to_lobby())
    else:
        print("未知阶段:", phase)
        return 1
    save_map(m)
    print("已保存:", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
