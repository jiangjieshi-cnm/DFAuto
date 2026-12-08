"""弹药口径/弹种（后缀）识别与**严格匹配**.

背景（真实事故）：同口径不同弹种价格/配方/利润差异巨大，例如：

| 弹种 | zxfps id | 参考单价 | 配方 |
|---|---|---|---|
| .300 BLK TTV | 1757 | ~6,600/发 | 高级燃料×1 + 航天冷却剂×1 |
| .300 BLK TAC-TX | 16 | ~5,270/发 | 高级燃料×2 + 初级子弹零件×1 + 低级燃料×3 + 角磨机×1 |

".300 BLK TTV" 与 ".300 BLK TAC-TX" 的字符串相似度 >0.85，任何 `contains`/模糊匹配
都会张冠李戴；zxfps 的 manufacture 接口甚至把 TAC-TX/FMJ/V-Max 都写成笼统的 `.300BLK`
（只能用 id 区分）。

因此：**凡是弹药，必须用本模块 `strict_match()`**（口径 + 弹种后缀同时精确一致），
不允许用 difflib 模糊匹配；识别不出后缀时返回 ambiguous（宁可不选，不可选错）。
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

__all__ = [
    "AmmoVariant",
    "AMMO_VARIANTS",
    "by_id",
    "by_canonical",
    "canonical_name",
    "parse_ammo_name",
    "is_ammo_name",
    "strict_match",
    "family_table",
]


@dataclass(frozen=True)
class AmmoVariant:
    canonical: str            # 规范名（与交易行/游戏内一致）
    caliber: str              # 归一化口径，如 "300BLK" / "5.56X45" / "12GA"
    variant: str              # 弹种后缀，如 "TTV" / "TAC-TX" / "M995"
    item_id: int | None       # zxfps item id
    formula_id: int | None    # moligod 配方 id（游戏数据快照）
    grade: int | None         # 品级
    tier_color: str | None    # 金/紫/蓝（部分配方用颜色命名）
    confidence: str = "high"  # high：官方名直证；medium：按品级/配方推断
    note: str = ""


AMMO_VARIANTS: list[AmmoVariant] = [
    # ---------------- .300 BLK 家族（本次重点）----------------
    AmmoVariant(".300 BLK TTV", "300BLK", "TTV", 1757, 372850003, 5, None, "high",
                "2 材料：高级燃料×1 + 航天冷却剂×1；8h/120发"),
    AmmoVariant(".300 BLK TAC-TX", "300BLK", "TAC-TX", 16, 372850001, 5, "金", "high",
                "moligod 金.300BLK=4 材料：高级燃料×2+初级子弹零件×1+低级燃料×3+角磨机×1；8h/120发"),
    AmmoVariant(".300 BLK TIV", "300BLK", "TIV", 1732, 372840003, 4, None, "high",
                "4 级：火药×2+中级子弹零件×2+压力计×1；7h/180发"),
    AmmoVariant(".300 BLK FMJ", "300BLK", "FMJ", 35, 372840001, 4, "紫", "medium",
                "紫.300BLK：中级子弹零件×2+低级燃料×1+无线便携电钻×1；7h/180发（按品级对齐）"),
    AmmoVariant(".300 BLK V-Max", "300BLK", "V-MAX", 57, 372830001, 3, "蓝", "medium",
                "蓝.300BLK：燃油×1+初级子弹零件×1；5h/180发（按品级对齐）"),
    AmmoVariant(".300BLK SUB_3", "300BLK", "SUB_3", 1343, None, 3, None, "high", "禁止交易"),
    AmmoVariant(".300BLK SUB_4", "300BLK", "SUB_4", 1342, None, 4, None, "high", "禁止交易"),
]

# 名称别名（精确匹配，不做模糊）
_ALIASES: dict[str, str] = {
    ".300 BLK TTV": ".300 BLK TTV",
    ".300BLK TTV": ".300 BLK TTV",
    "300 BLK TTV": ".300 BLK TTV",
    ".300BLK TTV*": ".300 BLK TTV",
    ".300 BLACKOUT TTV": ".300 BLK TTV",
    ".300 BLK TAC-TX": ".300 BLK TAC-TX",
    ".300BLK TAC-TX": ".300 BLK TAC-TX",
    "300 BLK TAC-TX": ".300 BLK TAC-TX",
    ".300 BLK TAC TX": ".300 BLK TAC-TX",
    ".300 BLACKOUT TAC-TX": ".300 BLK TAC-TX",
    ".300 BLK TIV": ".300 BLK TIV",
    ".300BLK TIV": ".300 BLK TIV",
    ".300 BLK FMJ": ".300 BLK FMJ",
    ".300BLK FMJ": ".300 BLK FMJ",
    ".300 BLK V-MAX": ".300 BLK V-Max",
    ".300BLK V-MAX": ".300 BLK V-Max",
    ".300BLK SUB_3": ".300BLK SUB_3",
    ".300BLK SUB_4": ".300BLK SUB_4",
    # 配方颜色名（moligod 游戏快照）
    "金.300BLK": ".300 BLK TAC-TX",
    "紫.300BLK": ".300 BLK FMJ",
    "蓝.300BLK": ".300 BLK V-Max",
}

# 已知弹种后缀（用于从 OCR 文本里切出 variant）
_KNOWN_VARIANTS = sorted({v.variant for v in AMMO_VARIANTS} | {
    "TAC-TX", "TTV", "TIV", "FMJ", "V-MAX", "SUB_3", "SUB_4",
    "M995", "M855A1", "M856A1", "M193", "M62", "M80", "LS", "BS", "BT", "BP", "PP",
    "AP SX", "AP ST", "AP", "FMJ SX", "SS190", "SS193", "HT+", "R37.F", "RIP",
    "DVC12", "DBP10", "DVC12", "PS12B", "M903 SLAP", "PAB", "龙息弹", "鹿弹",
} | {
    # OCR 常把弹种里的空格吃掉（实机 "4.6x30mmAPSX*150"）：紧凑写法也必须是已知后缀，
    # 否则 parse_ammo_name 会把后缀读成空 -> strict_match 一律 ambiguous/unknown_target。
    re.sub(r"[\s\-_]", "", v).upper()
    for v in {
        "TAC-TX", "V-MAX", "SUB_3", "SUB_4", "AP SX", "AP ST", "FMJ SX",
        "SS190", "SS193", "HT+", "R37.F", "M903 SLAP",
    }
}, key=len, reverse=True)

_CALIBER_RE = re.compile(
    r"(?P<cal>"
    r"\.?\d+(?:\.\d+)?(?:\s*[xX×]\s*\d+(?:\.\d+)?)?"   # 5.56x45 / .300 / 9x19
    r"|\d+\s*GAUGE"                                     # 12 GAUGE
    r")",
)
_MM_BLK = re.compile(r"BLK|BLACKOUT")
_PUNCT = str.maketrans({"，": ",", "（": "(", "）": ")", "　": " ", "*": " "})


def _clean(text: str) -> str:
    s = unicodedata.normalize("NFKC", str(text or "")).translate(_PUNCT).upper()
    s = re.sub(r"\s+", " ", s).strip()
    # 实机 OCR 把标题 "4.6x30mm AP SX" 读成 "AP 9 SX"（多读一个 9）。
    # 只修这一个固定字形：不碰 TTV / TAC-TX 等任何弹种，避免放宽防混淆口径。
    s = re.sub(r"\bAP\s*9\s*(SX|ST)\b", r"AP \1", s)
    return s


def canonical_name(name: str) -> str | None:
    """精确别名 -> 规范名；无法确定返回 None（**不做模糊匹配**）."""
    key = _clean(name)
    if not key:
        return None
    if key in _ALIASES:
        return _ALIASES[key]
    # 去掉"（全新）/（破损）/等级"等后缀再试
    stripped = re.sub(r"[\(（].*?[\)）]", "", key).strip()
    if stripped != key and stripped in _ALIASES:
        return _ALIASES[stripped]
    for v in AMMO_VARIANTS:
        if _clean(v.canonical) == key:
            return v.canonical
    return None


def parse_ammo_name(text: str) -> tuple[str, str] | None:
    """解析 OCR/接口文本 -> (口径, 弹种后缀)；解析不出后缀则 variant=""."""
    s = _clean(text)
    if not s:
        return None
    # 去掉常见前后缀：品级/全新/破损/等级标签
    s = re.sub(r"[\(（].*?[\)）]", "", s).strip()
    m = _CALIBER_RE.search(s)
    if not m:
        return None
    cal_raw = m.group("cal")
    cal = re.sub(r"\s+", "", cal_raw)
    cal = cal.replace("×", "X").replace("*", "X")
    if cal_raw.upper().endswith("GAUGE"):
        cal = "12GA"
    elif "300" in cal and (_MM_BLK.search(s) or "300" in cal):
        cal = "300BLK"
    # 弹种后缀：口径之后的部分，从已知后缀里找
    rest = s[m.end():]
    rest = _MM_BLK.sub("", rest)
    # OCR 把 "4.6x30mmAPSX" 连成一个词；去掉单位 MM 才能让紧凑后缀 APSX 命中边界。
    rest = rest.replace("MM", "")
    rest = re.sub(r"[^A-Z0-9+\-_. ]", " ", rest).strip()
    var = ""
    for known in _KNOWN_VARIANTS:
        if re.search(rf"(?<![A-Z0-9]){re.escape(known)}(?![A-Z0-9])", rest):
            var = known
            break
    return cal, var


def is_ammo_name(text: str) -> bool:
    parsed = parse_ammo_name(text)
    if not parsed:
        return False
    cal, var = parsed
    return bool(var) or cal in {"300BLK", "5.56X45", "7.62X51", "7.62X39", "5.45X39",
                                "5.7X28", "4.6X30", "9X19", "12GA", "45-70", ".338",
                                "6.8X51", "5.8X42", "9X39", "12.7X55", ".50"}


def by_id(item_id: int) -> AmmoVariant | None:
    for v in AMMO_VARIANTS:
        if v.item_id == item_id:
            return v
    return None


def by_canonical(name: str) -> AmmoVariant | None:
    canon = canonical_name(name) or name
    for v in AMMO_VARIANTS:
        if v.canonical == canon:
            return v
    return None


def _exact_key(text: str) -> str:
    """精确同名归一：仅用于 strict_match 的「完全同名直接放行」分支.

    去掉品级/全新括号、标点、空格，保留中英文数字与 '+'（HT+ 等后缀需要）。
    列表行 OCR 会把图标上的数量粘成 ``4.6x30mmAPSX*150``，*150 是数量不是弹种，
    只在末尾出现时剥掉。除此之外**不做任何模糊/包含判断**，因此不会把
    TTV 与 TAC-TX、HT 与 HT+ 归为同一个。
    """
    s = unicodedata.normalize("NFKC", str(text or ""))
    s = re.sub(r"[\(（].*?[\)）]", "", s)
    s = re.sub(r"\*\s*\d+\s*$", "", s.strip())
    return re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff+]", "", s).lower()


def strict_match(target: str, candidate: str) -> tuple[bool, str]:
    """严格判断 candidate 是否就是要的 target 弹种.

    Returns: (ok, reason)
      ok=True  : 口径与弹种后缀完全一致
      reason  : matched / caliber_mismatch / variant_mismatch / ambiguous(候选缺后缀)
                / unknown_target / not_ammo
    """
    # 规范化后完全同名：直接放行。原实现要求目标必须先在 AMMO_VARIANTS 的
    # 7 个 .300 BLK 变体里反查成功，导致 5.56/9x39/7.62 等全部口径即使与
    # OCR 文本一字不差也返回 unknown_target（74 条工作台配方中 69 条选不中）。
    # 这里只放行「字面完全等价」，防混淆语义仍由后续分支保证。
    kt, kc = _exact_key(target), _exact_key(candidate)
    if kt and kt == kc:
        return True, "matched"

    # 目标不必存在于 AMMO_VARIANTS：该表只登记了 .300 BLK 家族，旧实现把
    # "4.6x30mm AP SX" 这类目标一律判成 unknown_target（即使口径+后缀都解析得出来）。
    # 只要目标能解析出「口径 + 明确后缀」，就按口径/后缀严格比对。
    tgt_canon = canonical_name(target)
    tp = parse_ammo_name(tgt_canon) if tgt_canon else None
    if tp is None:
        tp = parse_ammo_name(target)
    if tp is None or not tp[1]:
        return False, "unknown_target"
    t_cal, t_var = tp
    # 候选先做精确别名归一（例如 金.300BLK -> .300 BLK TAC-TX），再解析口径/弹种
    cand_canon = canonical_name(candidate)
    cp = parse_ammo_name(cand_canon) if cand_canon else None
    if cp is None:
        cp = parse_ammo_name(candidate)
    if cp is None:
        return False, "not_ammo"
    c_cal, c_var = cp
    if t_cal != c_cal:
        return False, "caliber_mismatch"
    if not c_var:
        return False, "ambiguous"
    # OCR 对同一弹种可能给出 "AP SX" / "APSX" / "V-MAX" / "VMAX" 两种写法；
    # 只统一空格/连字符/下划线，保留字母数字本身，TTV/TAC-TX/HT+/HT 仍严格区分。
    def _variant_key(v: str) -> str:
        return re.sub(r"[\s\-_]", "", v).upper()

    if _variant_key(c_var) == _variant_key(t_var):
        return True, "matched"
    # 防止 TTV vs TAC-TX 这类"包含关系"误判
    return False, "variant_mismatch"


def family_table(prefix: str = ".300") -> list[dict]:
    """给报告用的同口径对照表."""
    out = []
    for v in AMMO_VARIANTS:
        if not v.canonical.upper().startswith(prefix.upper()):
            continue
        out.append({
            "canonical": v.canonical, "item_id": v.item_id, "formula_id": v.formula_id,
            "grade": v.grade, "variant": v.variant, "tier_color": v.tier_color,
            "confidence": v.confidence, "note": v.note,
        })
    return out
