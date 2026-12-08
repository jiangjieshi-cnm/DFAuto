# -*- coding: utf-8 -*-
"""游戏金额文本的解析与纠错（唯一实现，flows / sellflow / 工具统一走这里）.

实机背景（2026-11-18，1600x900）：
交易行里的金额是**千分位逗号**写法——``184,176``。OCR 在不同的放大倍率下会把它
读成 ``184.176``、``184 176``、``184'176`` 甚至 ``184176``。若按「小数点」处理，
``184.176`` 会变成 184 元（少 1000 倍），随后价格带、最低价校验、成交核对全部失真：
程序以为每件只值 184，就会把货按 8,406 的白菜价挂出去。

因此这里的原则是：**金额一律按整数处理，只要「首组 1~3 位 + 后面每组恰好 3 位」，
就认定是千分位分组**，而不是小数。真正的小数（重量 0.6、折扣 0.85）不会被这样误判，
因为末组只有 1~2 位。

另有 :func:`reconcile` 做同屏交叉校验：参考价与在售最低价同时可读时，若量级差
20 倍以上，说明其中一个少读/多读了一位，按**较大值**对齐（宁可挂高不成交，也不
按错价成交）。
"""
from __future__ import annotations

import re
import unicodedata

__all__ = ["parse_amount", "reconcile", "suspect", "grouped_int",
           "sanitize_price", "is_clean_price", "price_text_is_dirty",
           "classify_currency", "has_countdown", "buy_balance_ok"]

# 游戏币判定下限：右上角货币区两个数值里，≥ 这个数的才是「游戏币」，
# 小的那个是三角券/充值币（实机：游戏币 183,xxx,xxx / 三角券 342）。
GAME_COIN_MIN = 1_000_000
# 悬停后详细额度的倒计时卡片时间串（"23:59:58"）——挂单成功的显示特征之一
_COUNTDOWN_RE = re.compile(r"\b(\d{1,2}):([0-5]\d):([0-5]\d)\b")

# 数字之间的各种分隔符：半角/全角逗号、点、间隔号、顿号、句号、单引号、空格、下划线
_SEP_CHARS = ",.·、。'’‘\"” \u00a0\u3000\t_`，"
_SEP_RE = re.compile("[" + re.escape(_SEP_CHARS) + "]+")
_NUM_RE = re.compile(r"\d[\d" + re.escape(_SEP_CHARS) + r"]*")
# M=百万 / K=千：游戏右上角货币用缩略写法（183M = 183,000,000）。
# 注意 M 后面不能再跟字母，避免把 "183MX" 这类误匹配；顺序上 K/M 放前面。
_UNIT_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(亿|万|[KkMm](?![A-Za-z])|[wW](?![A-Za-z]))")
_UNITS = {"万": 10_000, "w": 10_000, "W": 10_000,
          "亿": 100_000_000, "K": 1_000, "k": 1_000,
          "M": 1_000_000, "m": 1_000_000}


def grouped_int(text: str | None) -> int | None:
    """把 ``184,176`` / ``184.176`` / ``184 176`` 一律还原成 184176."""
    return parse_amount(text)


def sanitize_price(text: str | int | None) -> str:
    """把价格清成**纯数字串**，用于键盘输入.

    实机事故（2026-11-18 23:30）：程序把价格键入了带前导点的 ``.69xx``，
    游戏的数字键盘把它当**小数**解析，直接跳到最低可挂单价 227，
    20 发 .300 BLK TTV 以 227/发成交。

    所以凡是「要敲进游戏输入框」的价格，都必须先过这里：只留 0-9，
    不含点、逗号、空格、正负号。清洗后为空或非纯数字 → 调用方必须中止。
    """
    if text is None:
        return ""
    s = unicodedata.normalize("NFKC", str(text))
    return re.sub(r"\D", "", s)


def is_clean_price(s: str | None) -> bool:
    """是否为「纯数字、无前导零、长度合理」的可输入价格串."""
    if not s or not s.isdigit():
        return False
    if len(s) > 1 and s[0] == "0":
        return False
    return 1 <= len(s) <= 12


def price_text_is_dirty(raw: str | None) -> bool:
    """界面价格文本是否可疑 —— 不能当「合法默认价」用.

    判脏的三类（都是实机见过的形态）：
      * **前导点/逗号**：``.6947`` —— 游戏按小数解析后直接跳到最低可挂单价（227 事故）
      * 混入字母/中文：``.69xx`` / ``6O00``（O 被读成 0 的逆向情况）
      * **真小数**：末组不是 3 位（``6.9`` / ``6947.5``）；``184.176`` 是千分位，不算脏
    """
    if not raw:
        return False
    s = str(raw).strip()
    if not s:
        return False
    if s[0] in ".,'·、":
        return True
    if re.search(r"[A-Za-z\u4e00-\u9fff]", s):
        return True
    m = re.fullmatch(r"(\d+)[.,](\d+)", s)
    if m and len(m.group(2)) != 3:
        return True
    return False


def parse_amount(text: str | None, default: int | None = None) -> int | None:
    """解析 OCR 金额文本为整数金额；解析不出时返回 ``default``.

    支持：
      * ``184,176`` / ``184.176`` / ``184 176`` / ``184'176`` → ``184176``
      * ``1.2万`` / ``3w`` / ``1.5亿`` → ``12000`` / ``30000`` / ``150000000``
      * ``437,953`` → ``437953``
      * 带前缀的整行，如 ``参考价格 184,176`` / ``平均单价：4,200``
      * 真小数（``0.6``、``12.75``）只取整数部分
    """
    if text is None:
        return default
    raw = unicodedata.normalize("NFKC", str(text))
    if not raw.strip():
        return default

    # 1) 带中文/字母单位（万、w、亿）：先按单位换算，避免 "1.2万" 被当 1
    m = _UNIT_RE.search(raw)
    if m:
        try:
            val = float(m.group(1).replace(",", ".")) * _UNITS[m.group(2)]
        except (TypeError, ValueError):
            val = 0.0
        if val > 0:
            return int(round(val))

    # 2) 纯数字串（允许各种分隔符）
    m = _NUM_RE.search(raw)
    if not m:
        return default
    tok = m.group(0)
    # 去掉尾部分隔符（"184,176." → "184,176"）
    while tok and tok[-1] in _SEP_CHARS:
        tok = tok[:-1]
    parts = [p for p in _SEP_RE.split(tok) if p]
    if not parts:
        return default
    if len(parts) == 1:
        return int(parts[0])

    # 3) 千分位：首组 1~3 位，其余每组恰好 3 位 → 拼成整数
    if len(parts[0]) <= 3 and all(len(p) == 3 for p in parts[1:]):
        return int("".join(parts))

    # 4) 真小数：只取整数部分（金额不做四舍五入，避免 0.6 → 1）
    return int(parts[0])


def classify_currency(values: list[int] | tuple[int, ...],
                      game_coin_min: int = GAME_COIN_MIN) -> dict[str, int | None]:
    """把右上角货币区读到的数值分成「游戏币」与「三角券/充值币」.

    用户口径（2026-11-19）：悬停/点击货币区会弹出两个详细额度，**数额大于
    1,000,000 的是游戏币**，另一个是充值币。OCR 可能只读到一个，或把 ``183M``
    当作缩略值读进来——调用方应先把 ``M`` 换算成整数再传进来。

    Returns ``{"game_coin": ..., "coupon": ...}``，读不到的一侧为 None。
    """
    nums = sorted((int(v) for v in values if v is not None and int(v) > 0), reverse=True)
    game = next((v for v in nums if v >= game_coin_min), None)
    coupon = next((v for v in nums if v != game), None)
    return {"game_coin": game, "coupon": coupon}


def has_countdown(text: str | None) -> bool:
    """文本里是否含 ``HH:MM:SS`` / ``MM:SS`` 倒计时串（挂单卡片的时间特征）."""
    if not text:
        return False
    return _COUNTDOWN_RE.search(str(text)) is not None


def buy_balance_ok(m0: int | None, m1: int | None, expected_total: int,
                   *, fee_rate: float = 0.0) -> bool | None:
    """用买入前后游戏币余额差核验是否成交（买入核验标准之一）.

    ``m0`` 买前、``m1`` 买后，``expected_total`` 是订单买条总价。游戏可能另扣
    手续费（``fee_rate``），故允许 ``total`` 与 ``total*(1+fee_rate)`` 之间。
    余额只有缩略值（M 级）或任一读不到时返回 None（不给出假阳性/假阴性）。

    Returns True=扣款吻合 / False=扣款对不上 / None=信息不足不判定。
    """
    if not m0 or not m1 or m0 <= 0 or m1 <= 0 or not expected_total or expected_total <= 0:
        return None
    spent = int(m0) - int(m1)
    if spent <= 0:
        return False
    lo = int(expected_total)
    hi = int(round(expected_total * (1 + max(0.0, float(fee_rate))))) + 1
    return lo <= spent <= hi


def suspect(a: int | None, b: int | None, factor: float = 20.0) -> bool:
    """两个**本应同量级**的价格差 ``factor`` 倍以上 → 判为识别异常.

    用于「游戏参考价 vs 行情目标价」：两者都是同一件物品的单价，差 20 倍说明
    其中一个少读/多读了一位（``184,176`` → 184）。此时宁可放弃本次挂单，
    也不要把价格压到错误的一侧。
    """
    if not a or not b or a <= 0 or b <= 0:
        return False
    lo, hi = sorted((int(a), int(b)))
    return hi / lo >= factor


def reconcile(a: int | None, b: int | None,
              factor: float = 20.0) -> tuple[int | None, int | None, str]:
    """同屏两个价格互相校验，返回 ``(a, b, note)``.

    参考价与在售最低价同属一个物品，量级不应该差 20 倍。差得多说明 OCR 少读/
    多读了一位（``184.176``→184 这种）。此时把小的那个对齐到大的，并给出 note
    供日志留痕——**绝不允许按被少读的价格挂单**。
    """
    if not a or not b or a <= 0 or b <= 0:
        return a, b, ""
    lo, hi = (a, b) if a <= b else (b, a)
    if hi / lo < factor:
        return a, b, ""
    note = (f"金额量级异常：{lo:,} 与 {hi:,} 相差 {hi / lo:.1f} 倍，"
            f"判为识别错位，统一按 {hi:,} 处理")
    return hi, hi, note
