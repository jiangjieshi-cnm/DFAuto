"""游戏内高层流程：大厅 → 特勤处 → 设施制造 → 领取；部门兑换/购买；交易行（部分）.

所有流程都是"识别-动作-校验"三段式，失败即落盘截图+OCR 转储，绝不盲目连点。
坐标全部来自 anchors.py（归一化），文本定位优先。
"""
from __future__ import annotations

import difflib
import json
import pathlib
import re
import time
import unicodedata
from dataclasses import dataclass

from . import anchors as A
from . import config as C
from . import ammo
from . import navigation
from . import vision
from . import winio
from .ocr import Ocr, TextLine, norm_text, parse_duration, parse_int
from .money import (buy_balance_ok, classify_currency, grouped_int, has_countdown,
                    is_clean_price, parse_amount, price_text_is_dirty, reconcile,
                    sanitize_price, suspect)
from .submit_guard import guard_legacy_submit
from .session import GameSession

FACILITY_ALIASES = {
    "技术中心": "tech", "技术": "tech", "tech": "tech",
    "工作台": "workbench", "work": "workbench", "workbench": "workbench",
    "制药台": "pharmacy", "医疗": "pharmacy", "pharmacy": "pharmacy",
    "防具台": "armory", "防具": "armory", "armory": "armory",
}

# 部门 -> 二级分类（用于兑换/购买时逐个尝试）
DEPARTMENT_SUBTABS: dict[str, list[str]] = {
    "战斗部门": ["枪械", "档案箱", "武器箱"],
    "医疗部门": ["收集品", "药品", "材料箱", "医药箱", "特殊道具"],
    "后勤部门": ["头盔护甲", "背包胸挂", "装备箱"],
    "战术部门": ["子弹", "枪械配件", "弹药箱", "物品箱"],
    "研发部门": ["收集品", "特殊道具"],
}


def _ratio(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, norm_text(a), norm_text(b)).ratio()


def _name_key(s: str | None) -> str:
    """物品名归一化键：保留字母/数字/**汉字**，去掉分隔符并小写.

    用于「点开表单读全名」的精确比对，覆盖两类物品：
      * 弹药名：实机 OCR 会把 ``.300 BLK TTV`` 读成 ``300BLKTTV``（点与空格
        丢失），归一化后两者都是 ``300blkttv``；
      * 中文名：``精英防弹背心（全新）`` / ``精英防弹背心`` 归一化后都是
        ``精英防弹背心``。

    历史 bug（2026-11-22 修）：旧实现只留 ``[0-9a-z]``，纯中文名（背心/医疗箱
    等）归一化后是**空串**，导致 :func:`_name_exact` 恒为 False——主售卖链
    ``market_find_item_by_form`` 逐格核对永远认不出中文物品；同时
    ``_market_sell_form_title`` 用 ``len(_name_key(t))>=4`` 筛标题，中文标题
    长度 0 直接被丢掉。现在把汉字（U+4E00~U+9FFF）纳入保留集，
    只剔标点/空白/顿号/「(全新)」等状态后缀。

    安全性：仍保证 TTV / TAC-TX / TIV 之间**不会**互相命中（卖错就是亏钱），
    见 tests/test_name_key.py。
    """
    t = unicodedata.normalize("NFKC", str(s or "")).lower()
    t = t.replace("(全新)", "").replace("（全新）", "")
    # 保留 ASCII 字母数字 + CJK 统一汉字；其余（点/空格/括号/破折号/·）全丢。
    return "".join(
        ch for ch in t
        if ("0" <= ch <= "9") or ("a" <= ch <= "z") or ("\u4e00" <= ch <= "\u9fff")
    )


def _name_exact(a: str | None, b: str | None, slack: int = 6) -> bool:
    """归一化后判定两个物品名是否**同一型号**（允许 OCR 多吃几个字符）."""
    ka, kb = _name_key(a), _name_key(b)
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    long_, short_ = (ka, kb) if len(ka) >= len(kb) else (kb, ka)
    return long_.startswith(short_) and len(long_) - len(short_) <= slack


def _market_card_ok(want: str, got: str) -> bool:
    """交易行商品卡上的名字算不算目标物品（严格版，2026-12-04）.

    事故：买「海盗金币」时模糊匹配（阈值 0.55）命中了「亮闪闪的海盗金币」，
    58,234 一枚照买——两者是不同物品。旧判据只看相似度，名字是目标的**超串**
    （前面多几个字）时照样过。

    现在的判据 = :func:`_name_exact`（归一化后相等，或一个只比另一个多 ≤6 字符的
    前缀，覆盖「（绑定）」这类装饰和 UI 截断）**或** 相似度 ≥ 0.85。

    故意不放过「目标出现在更长名字的中间/尾部」这种情形（0.67 相似度）：
    宁可 not_found，也不买错物品。
    """
    if _name_exact(want, got):
        return True
    return _ratio(want, got) >= 0.85



_FRAC_RE = re.compile(r"(\d{1,4})\s*[/／]\s*(\d{1,4})")
# 总览卡片上「Lv.3」这类纯等级文字，判断"有没有正文"时要排除掉
_LEVEL_ONLY_RE = re.compile(r"^[Ll][Vv]\.?\s*\d{1,2}$")

# 交易行「是哪一页」的互斥词（见 GameFlows._market_page_kind）。
# 新版（2026-11-24 之后）出售页本身就常显「参考价格/预期收入/当前在售最低价」，
# 不能用详情页/表单判据来判页面类型，只能用下面两组彼此不重叠的词。
SELL_PAGE_MARKS = ("上架交易行", "放回仓库", "已占用上架栏位", "等待上架")
# 「挂单数」虽然上架表单右上角也有（「你的挂单 ▍挂单数」），但**保留**在这里：
# 购买页靠它 + 「待售列表/购买数/平均单价」才认得出来，删掉会让购买页判成
# other（2026-11-26 用 _shots/*market_buy_records* 帧实测）。
# 表单污染由 _market_page_kind 的**顺序**解决：先判表单，开着就返回 sell_form，
# 根本走不到这一档。
BUY_PAGE_MARKS = ("待售列表", "购买数", "平均单价", "挂单数")

# 只属于「上架物品」表单的词（出售页列表态、购买页都没有）。
# 三锚点全部读不到时用它兜底（老版界面 / 离线夹具）。
_SHEET_ONLY_WORDS = ("出售数量", "使用售位", "输入单价", "确认上架", "上架物品")


def sheet_signals(lines, frame=None, rois: dict | None = None) -> dict:
    """「上架物品」表单三锚点打分（**纯函数**，只读，不点任何键）.

    2026-11-26 之前表单判定是全帧关键词包含匹配，两个坑都在那一夜踩到：
    出售页列表态/购买页都带「你的挂单 ▍挂单数」，表单右上角也有一份；
    列表里「上架交易行：71,398」又含「上架」二字 → 表单开着被判成购买页。

    现在每个锚点都要求**位置 ROI 内**命中，文字再单独判：

    * ``title``：``sell_form_head``（标题栏 ROI）内出现「上架物品」
      —— 实机 OCR 常读成 `A上架物品`，A 是警告三角图标
    * ``btn``：``sell_action`` ROI 内文本**精确等于**「上架」，且该 ROI 绿色
      像素占比 >= 2%（实机表单 0.036 / 出售页列表态 0.000）
    * ``rows``：``sell_qty_row`` ROI 内出现「出售数量」或「使用售位」（只加权）

    判定 ``open = title or (btn and green >= 0.02)``：标题漏读时靠绿色按钮兜住。
    """
    rois = rois or {}
    joined = " ".join(ln.text for ln in lines)
    sig = {"joined": joined, "title": False, "btn": False, "rows": False,
           "green": 0.0, "score": 0, "open": False}
    w, h = (frame.size if frame is not None else (0, 0))

    def in_roi(ln, roi) -> bool:
        if not roi or not w:
            return False
        cx, cy = ln.center
        return roi[0] * w <= cx <= roi[2] * w and roi[1] * h <= cy <= roi[3] * h

    head = rois.get("sell_form_head")
    sig["title"] = any("上架物品" in ln.text for ln in lines
                       if in_roi(ln, head))
    a_roi = rois.get("sell_action")
    if a_roi:
        sig["btn"] = any(ln.text.strip() == "上架" for ln in lines
                         if in_roi(ln, a_roi))
        try:
            import numpy as np
            img = frame.img
            x0, y0 = int(a_roi[0] * w), int(a_roi[1] * h)
            x1, y1 = int(a_roi[2] * w), int(a_roi[3] * h)
            sub = img[y0:y1, x0:x1]                    # BGR
            b = sub[:, :, 0].astype(int)
            g = sub[:, :, 1].astype(int)
            r = sub[:, :, 2].astype(int)
            sig["green"] = float(((g > 90) & (g - r > 35) & (g - b > 35)).mean())
        except Exception:  # noqa: BLE001
            sig["green"] = 0.0
    q_roi = rois.get("sell_qty_row")
    sig["rows"] = any(("出售数量" in ln.text or "使用售位" in ln.text)
                      for ln in lines if in_roi(ln, q_roi))
    sig["score"] = (2 if sig["title"] else 0) + (2 if sig["btn"] else 0) \
        + (1 if sig["rows"] else 0)
    sig["open"] = bool(sig["title"] or (sig["btn"] and sig["green"] >= 0.02))
    return sig


def sheet_open(lines, frame=None, rois: dict | None = None) -> bool:
    """表单是否已开：三锚点为主，读不到才退回「只属于表单」的词."""
    sig = sheet_signals(lines, frame, rois)
    if sig["open"]:
        return True
    return any(k in sig["joined"] for k in _SHEET_ONLY_WORDS)


def parse_material_fractions(tokens: list[tuple[float, float, str]],
                             names: list[str],
                             expect_counts: list[int] | None = None,
                             band_px: float = 14.0) -> dict[str, int]:
    """把材料栏里 ``持有/需要`` 的数字，按图标从左到右配到材料名.

    实机样式（2026-11-23 01:00 用户截图）：材料栏是一排图标，图标下方只有
    ``2/1 0/1 4/2 0/1`` 这种分数，**没有材料名文字**，也没有"持有"两个字。
    前一个数是持有、后一个是需要（``0/1`` 表示这个完全没有，``2/1`` 表示多出 1 个）。

    ``tokens`` 是 ``(x, y, text)`` 列表（OCR 行的中心点 + 文本）。解析规则：

    1. 只取形如 ``N/M`` 的片段，按纵坐标聚成"视觉行"，取条目最多的那一行
       （材料栏只有一排，别行的杂数字不要）；
    2. 该行的片段数**必须等于**材料种数，否则整体放弃——数量对不上就意味着
       界面不是我们以为的那个布局，猜下去会张冠李戴；
    3. 给了 ``expect_counts`` 就再核一遍 M 列（需要量），对不上也放弃。

    任何一条不满足都返回 ``{}``（调用方退回"按账本推演"），绝不半猜半填。
    """
    if not names:
        return {}
    rows: dict[int, list[tuple[float, int, int]]] = {}
    for tok in tokens or []:
        try:
            x, y, text = tok
        except (TypeError, ValueError):
            continue
        m = _FRAC_RE.search(str(text or ""))
        if not m:
            continue
        rows.setdefault(int(float(y) // band_px), []).append(
            (float(x), int(m.group(1)), int(m.group(2))))
    if not rows:
        return {}
    band = max(rows.values(), key=len)
    items = sorted(band, key=lambda t: t[0])
    if len(items) != len(names):
        return {}
    out: dict[str, int] = {}
    for i, (name, (_x, have, need)) in enumerate(zip(names, items)):
        if need < 1:
            return {}
        if expect_counts is not None and i < len(expect_counts):
            exp = int(expect_counts[i] or 0)
            if exp and need != exp:
                return {}
        out[str(name)] = int(have)
    return out


def _parse_money(text: str | None) -> int | None:
    """解析游戏金额文本（统一走 :mod:`dfauto.money`）.

    实机坑位（2026-11-18）：交易行金额是**千分位逗号** ``184,176``，OCR 在
    scale=1.6/2.0 下会读成 ``184,208`` / ``184.176``。``184.176`` 按小数处理会得到
    184（少 1000 倍），价格带与成交核对全部失真，曾导致按 8,406 挂出、少收 15 万。
    现在 ``money.parse_amount`` 把「首组 1~3 位 + 后面每组恰好 3 位」一律当千分位。
    """
    return parse_amount(text)


def best_line(name: str, lines: list[TextLine], threshold: float = 0.55) -> TextLine | None:
    """在 OCR 行里找与 name 最相似的文本（容错 OCR 误差）."""
    best, best_r = None, 0.0
    for ln in lines:
        r = _ratio(name, ln.text)
        if r > best_r:
            best, best_r = ln, r
    if best is not None and best_r >= threshold:
        return best
    return None


# 金额整行（输入框/参考价行）：允许千分位被 OCR 读成点、空格、间隔号、引号
_AMOUNT_LINE_RE = re.compile(r"^[\d\s,.'\u2019\u00b7\u3001\u3002]{3,}$")


# ---------------------------------------------------------------- 挂单定价（纯函数）
def sell_price_band(base: int | None, min_unit_price: int = 0
                    ) -> tuple[int, int, int, str]:
    """挂单价格带 ``(floor, cap, base, note)``，基准 = **在售最低价**.

    实机事实（2026-11-18 截图）：上架表单里
        在售最低价 184,176  ← 真实可售卖价
        参考价格   165,482  ← 只是行情参考，大涨潮时还会反向下降
    游戏实际接受的是 184,176（预期收入 159,882 会随之刷新），而参考价×1.05 = 173,756
    反而落在游戏不认的档位（点「上架」会被重置成 8,406）。

    所以定价只认「首次点进表单读到的在售最低价」：
        ``floor = max(在售最低价, min_unit_price)``、``cap = 在售最低价``。
    ``floor > cap``（最低价低于业务下限，如医疗箱要 20 万而最低价只有 18.4 万）
    表示当下不值得卖，调用方应放弃本次挂单，而不是降价。
    """
    if not base or int(base) <= 0:
        return 0, 0, 0, ""
    base = int(base)
    floor = max(base, int(min_unit_price or 0))
    return floor, base, base, ""


# 价格「崩塌」阈值：界面价格低于基准价（在售最低价）的这个比例，判为被游戏重置
# 实机：在售最低价 6,947 却挂成 227（3.3%）、184,176 挂成 8,406（4.6%）—— 都远低于 55%
SELL_PRICE_COLLAPSE = 0.55


def check_sell_price(shown: int | None, *, base: int = 0, ref: int = 0,
                     min_unit_price: int = 0, allow_above_ref: bool = False
                     ) -> tuple[bool, str]:
    """**提交前的价格闸口**（纯函数）：返回 ``(ok, reason)``.

    实机事故（2026-11-18 23:30）：输入框被敲成带前导点的 ``.69xx``，游戏按小数解析、
    静默跳回最低可挂单价 227，程序没拦住就点了「上架」，20 发 .300 BLK TTV
    以 227/发 成交（应约 6,947/发）。因此所有提交路径都必须先过这道闸口：

    * 读不到 / ≤0                      → ``price_unreadable``
    * 与基准价差 ≥20 倍                → ``price_collapsed``（少读一位或被打回白菜价）
    * 低于基准价 ``SELL_PRICE_COLLAPSE`` → ``price_collapsed``（227 vs 6,947）
    * 低于业务下限 ``min_unit_price``   → ``price_below_min``
    * 高于参考价 ×1.05（仅改价路径）    → ``price_above_ref``（会被游戏静默重置）
    """
    if shown is None or int(shown) <= 0:
        return False, "price_unreadable"
    shown = int(shown)
    if base and int(base) > 0:
        if suspect(shown, base):
            return False, "price_collapsed"
        # 用整数比较，避免 0.55*100000 = 55000.00000000001 这种浮点边界误判
        if shown * 100 < int(base) * int(SELL_PRICE_COLLAPSE * 100):
            return False, "price_collapsed"
    if min_unit_price and shown < int(min_unit_price):
        return False, "price_below_min"
    if not allow_above_ref and ref and shown > int(ref) * 1.05:
        return False, "price_above_ref"
    return True, ""


@dataclass
class SlotState:
    facility: str
    state: str            # idle / working / done / unknown
    seconds_left: int | None = None
    text: str = ""


class GameFlows:
    def __init__(self, session: GameSession) -> None:
        self.s = session
        self.nav = navigation.NavigationService(session)
        self.ocr: Ocr = session.ocr
        self._action_point: tuple[float, float] | None = None   # 最近一次主按钮的归一化落点
        self._tpl = None                                        # 模板匹配器（懒加载）
        self.last_claimed = False                               # 最近一次 open_facility 是否顺手领取了产物
        self._last_sell: dict = {}                              # 最近一次上架结果（name/qty/price/res）

    @property
    def A(self):
        """锚点模块（兼容 services.compat 的 ``flows.A.ANCHORS`` 访问方式）。"""
        return A

    # ---------------------------------------------------------------- 基础
    def screen(self, force: bool = True) -> str:
        return self.nav.screen_key(force=force)

    def popup(self) -> str | None:
        """当前是否被弹窗覆盖：replenish / collect / abort / warehouse_full."""
        for key in ("warehouse_full", "abort", "replenish", "collect"):
            if self.s.classify(force=False) == key:
                return key
        # 分类不可靠时用关键词兜底
        texts = self.s.texts()
        joined = " ".join(texts)
        if "补齐清单" in joined:
            return "replenish"
        if "不退回" in joined:
            return "abort"
        if "仓库空间不足" in joined:
            return "warehouse_full"
        return None

    def dismiss_any_popup(self) -> bool:
        """通用弹窗关闭：奖励/提示点继续，补齐点取消，中止点取消."""
        kind = self.popup()
        if not kind:
            return False
        self.log(f"检测到弹窗: {kind}，关闭")
        if kind == "collect":
            if not self.s.click_text("继续", timeout=0.8):
                if not self.s.click_text("确定", timeout=0.6):
                    self.s.click_norm(*A.ANCHORS["collect"]["points"]["dismiss"], tag="collect_dismiss")
        elif kind == "replenish":
            if not self.s.click_text("取消", timeout=0.8):
                self.s.click_norm(*A.ANCHORS["replenish"]["points"]["cancel"], tag="replenish_cancel")
        elif kind == "abort":
            if not self.s.click_text("取消", timeout=0.8):
                self.s.click_norm(*A.ANCHORS["abort"]["points"]["cancel"], tag="abort_cancel")
        elif kind == "warehouse_full":
            self.esc()
        time.sleep(0.8)
        return True

    def log(self, msg: str, level: str = "info") -> None:
        self.s._emit(msg, level)

    def dump(self, tag: str) -> None:
        """失败现场：截图 + OCR 转储."""
        p = self.s.screenshot(tag)
        try:
            lines = self.s.read()
            root = pathlib.Path(__file__).resolve().parents[2]
            dbg = root / "logs"
            dbg.mkdir(parents=True, exist_ok=True)
            with open(dbg / f"{tag}.txt", "w", encoding="utf-8") as f:
                f.write(f"# screen={self.s._frame.screen if self.s._frame else '?'}\n")
                for ln in lines:
                    f.write(f"{ln.box[0]:6.1f},{ln.box[1]:6.1f} {ln.score:.2f} {ln.text}\n")
            self.log(f"失败现场已保存: {p} / {dbg / (tag + '.txt')}", "warning")
        except Exception:  # noqa: BLE001
            pass

    def esc(self, times: int = 1, wait: float = 0.8) -> None:
        for _ in range(times):
            self.s.press("esc")
            time.sleep(wait)

    # ---------------------------------------------------------------- 导航
    def ensure_specops_home(self, max_esc: int = 4) -> bool:
        """统一导航层：确保到达特勤处部门/总览页（保留旧签名）。"""
        return self.nav.ensure_specops_hub(max_steps=max_esc + 3)

    def ensure_lobby(self, max_esc: int = 6) -> bool:
        """统一导航层：逐步回大厅（保留旧签名）。"""
        return self.nav.return_home(max_steps=max_esc)

    def is_facility_detail(self, lines: list[TextLine] | None = None) -> bool:
        """当前是否在「设施详情页（中转页）」。

        实测界面（960x540 真实截图）：右侧显示设施名 +「Lv.3（满级）」+
        「满级奖励生产图纸」，右下角绿色「制造」按钮，没有配方列表。
        """
        lines = lines if lines is not None else self.s.read(force=True)
        if self.s._frame is None:
            return False
        if self.ocr.one(lines, "全部类型") or self.ocr.one(lines, "一键补齐"):
            return False
        if self.ocr.one(lines, "生产图纸") or self.ocr.one(lines, "满级奖励"):
            return True
        w, h = self.s._frame.size
        for ln in lines:
            if ln.text.strip() not in ("制造", "开始制造"):
                continue
            cx, cy = ln.ncenter(w, h)
            if cx > 0.55 and cy > 0.55:      # 右下角绿色按钮
                return True
        return False

    def _claim_on_detail_if_any(self) -> bool:
        """详情页出现「领取」（制造已完成）时领取并返回 True."""
        lines = self.s.read(force=True)
        hit = self.ocr.one(lines, "领取") or self.ocr.one(lines, "收取")
        if hit is None or self.s._frame is None:
            return False
        nx, ny = self.s._frame.ncenter(hit)
        self.s.click_norm(nx, ny, tag=f"detail_claim({hit.text!r})")
        time.sleep(1.5)
        self.dismiss_popup()
        self.esc()
        self.last_claimed = True
        self.log("在设施详情页领取了产物", "info")
        return True

    def click_make_on_detail(self, fac: str = "") -> bool:
        """在设施详情页点右下角绿色「制造」，进入配方列表（production）页."""
        lines = self.s.read(force=True)
        if self.s._frame is None:
            return False
        w, h = self.s._frame.size
        cands: list[tuple[float, float, TextLine]] = []
        for ln in self.ocr.find(lines, r"^制造$|^开始制造$"):
            cx, cy = ln.ncenter(w, h)
            if cx > 0.50 and cy > 0.50:
                cands.append((cy, cx, ln))
        if cands:
            cands.sort(reverse=True)          # 取最靠右下的那个
            _, _, ln = cands[0]
            nx, ny = self.s._frame.ncenter(ln)
            self.s.click_norm(nx, ny, tag=f"detail_make({ln.text!r})")
            self.log(f"详情页点「制造」@({nx:.3f},{ny:.3f})")
        else:
            self.s.click_norm(*A.ANCHORS["facility_detail"]["points"]["make"], tag="detail_make(anchor)")
            self.log("详情页未找到「制造」文字，用锚点点右下角", "warning")
        for _ in range(12):
            time.sleep(0.8)
            if self.s.classify(force=True) == "production" or self.ocr.one(self.s.read(force=True), "全部类型"):
                return True
            if self.popup():
                self.dismiss_any_popup()
        self.dump(f"detail_make_fail_{fac}")
        return False

    def at_specops_home_visual(self, lines: list[TextLine] | None = None) -> bool:
        """「真的在总览页」的硬判据：至少能认出 2 个设施名.

        为什么不用状态分类器：交易行/部门子页的顶栏也有「特勤处」，且
        `ensure_specops_hub` 在 department 状态下只做有限次 ESC，退不回去就
        直接返回——2026-11-25 22:49 兑换结束后开工就是这样撞上 `nav_fail`：
        `open_facility` 以为已在总览，找不到「工作台」就退化成锚点盲点。
        """
        lines = lines if lines is not None else self.s.read(force=True)
        hits = sum(1 for _fac, cname in A.FACILITY_NAMES.items()
                   if self.ocr.one(lines, cname) is not None)
        return hits >= 2

    def force_specops_home(self, tries: int = 3) -> bool:
        """不管当前停在哪，硬回到特勤处总览（以「设施名命中」为准，不信状态）.

        顺序：已在对 → 直接用；否则点顶栏「特勤处」；顶栏这一帧读不到就
        回大厅再点；都不行就 ESC 后退一层重来。每次都用 OCR 确认，绝不盲信分类器。
        """
        for i in range(max(1, tries)):
            if self.at_specops_home_visual():
                return True
            if self.nav.click_top_entry("特勤处"):
                time.sleep(1.6)
                self.s.invalidate()
                if self.at_specops_home_visual():
                    return True
            if self.ensure_lobby():
                if self.nav.click_top_entry("特勤处", on_lobby=True):
                    time.sleep(1.6)
                    self.s.invalidate()
                    if self.at_specops_home_visual():
                        return True
            self.log(f"回总览第 {i + 1} 次未成功，ESC 后退后重试", "warning")
            self.s.press("esc")
            time.sleep(1.0)
            self.s.invalidate()
        return self.at_specops_home_visual()

    def open_facility(self, facility: str) -> bool:
        """总览点设施卡片 -> 设施详情（中转页）-> 点右下「制造」-> 配方列表页.

        真实游戏（S12）不是一步到位：点设施名会先进 3D 房间预览页，再点绿色「制造」
        才进入配方列表。旧逻辑只等"全部类型"会卡在详情页，这里已改为两段式。
        """
        fac = FACILITY_ALIASES.get(facility, facility)
        # 2026-11-25 22:49 实跑：兑换结束后界面停在部门商品页，`ensure_specops_home`
        # 认为已在总览（其实没有），后面找不到「工作台」就退化成锚点盲点 → nav_fail。
        # 现在以「能不能认出 2 个设施名」为准，硬回总览；仍回不去就不点，直接报失败。
        if not self.force_specops_home():
            self.dump(f"open_facility_{fac}_not_home")
            self.log(f"无法回到特勤处总览，放弃进入 {fac}（不盲点）", "warning")
            return False
        self.last_claimed = False
        # 万一上次没退干净，已在详情页
        if self.is_facility_detail():
            if self._claim_on_detail_if_any():
                return False
            return self.click_make_on_detail(fac)
        name = A.FACILITY_NAMES.get(fac, "")
        # 2026-12-02 用户口径：只保留坐标点击。四个设施在总览的位置是固定的
        # （anchors.specops_home.points），不再先试 OCR 点字。
        pt = A.ANCHORS["specops_home"]["points"].get(fac)
        if not pt:
            self.dump(f"open_facility_{fac}_no_anchor")
            self.log(f"设施「{name or fac}」没有校准坐标，不盲点", "warning")
            return False
        self.s.click_norm(*pt, tag=f"facility={fac}")
        # 等详情页 / 配方页
        for _ in range(12):
            time.sleep(0.8)
            lines = self.s.read(force=True)
            scr = self.s.classify()
            if scr == "production" or self.ocr.one(lines, "全部类型"):
                return True
            if self.popup():
                self.dismiss_any_popup()
                continue
            if self.is_facility_detail(lines):
                if self._claim_on_detail_if_any():
                    return False
                return self.click_make_on_detail(fac)
        self.dump(f"open_facility_{fac}_fail")
        return False

    # ---------------------------------------------------------------- 总览槽位
    def scan_home_slots(self) -> list[SlotState]:
        """OCR 总览页四个设施卡片：空闲中 / 制造中(倒计时) / 已完成.

        真实总览布局（960x540 实测）：设施名在上，状态/倒计时在名字下方约
        0.17~0.21 屏高、水平偏差 <0.05 屏宽处。故以"设施名 OCR 位置"为锚点做
        相对搜索，不再依赖固定 ROI（赛季改版也能用）。
        """
        if not self.ensure_specops_home():
            return []
        lines = self.s.read(force=True)
        if self.s._frame is None:
            return []
        # 「已到总览页」不能只信分类器：交易行/部门子页的顶部导航条里也有
        # 「特勤处」三个字，曾被判成 SPECOPS_HUB，于是四个槽位全读成 unknown，
        # 启动对账直接裁决 hold → 循环退出 code=3（2026-11-25 21:21 实跑）。
        # 这里用**设施名命中数**兜底：真总览页至少能认出 2 个设施名。
        for attempt in range(2):
            hits = sum(1 for _fac, cname in A.FACILITY_NAMES.items()
                       if self.ocr.one(lines, cname) is not None)
            if hits >= 2:
                break
            self.log(f"总览页疑似不对（设施名只认出 {hits}/4），ESC 后退后重认"
                     f"（{attempt + 1}/2）", "warning")
            self.s.press("esc")
            time.sleep(1.0)
            self.s.invalidate()
            if not self.ensure_specops_home():
                return []
            lines = self.s.read(force=True)
            if self.s._frame is None:
                return []
        w, h = self.s._frame.size
        out: list[SlotState] = []
        for fac, cname in A.FACILITY_NAMES.items():
            name_line = self.ocr.one(lines, cname)
            if name_line is None:
                out.append(SlotState(fac, "unknown", None, ""))
                continue
            cx, cy = name_line.ncenter(w, h)
            cands: list[TextLine] = []
            for ln in lines:
                x, y = ln.ncenter(w, h)
                if cy + 0.05 <= y <= cy + 0.32 and abs(x - cx) < 0.14:
                    cands.append(ln)
            text = " ".join(ln.text for ln in cands)
            state, secs = "unknown", None
            if "空闲" in text:
                state = "idle"
            elif "领取" in text or "完成" in text:
                state = "done"
            else:
                for ln in cands:
                    d = parse_duration(ln.text)
                    if d and d > 30:
                        state, secs = "working", d
                        break
                if state == "unknown":
                    # 2026-11-23 11:52 实测：**已完工待领取**的卡片没有任何状态文字，
                    # 只有「产物图 + 品名 + 金色边框」；空闲是虚线框「空闲中」，
                    # 在制是时钟倒计时。旧逻辑把四个 done 全判 unknown →
                    # 对账 hold → 0 领取（10:30 那轮就是这么废掉的）。
                    # 这里把「有正文、但既不是空闲也不是倒计时」判成 done。
                    # 误判的代价很小：claim_all 点进去发现主按钮是「中止」就 ESC，
                    # 不会误领、不会乱点。
                    body = [ln.text.strip() for ln in cands
                            if ln.text.strip() and not _LEVEL_ONLY_RE.match(ln.text.strip())]
                    if body:
                        state = "done"
            out.append(SlotState(fac, state, secs, text))
        return out

    # ---------------------------------------------------------------- 制造页
    # ---------------------------------------------------------------- 制造页
    # OCR 里常见的"看起来像按钮"的说明文字：绝不能当成主按钮点击
    _ACTION_TEXT_BLOCK = ("插入", "图纸", "参考价", "仓库", "材料", "价格", "升级制造")

    def _match_action(self, lines: list[TextLine]) -> tuple[str, TextLine] | None:
        """在 OCR 行里匹配主按钮语义（精确包含 + 字形相似度兜底，容忍 OCR 错字）."""
        best: tuple[float, str, TextLine] | None = None
        for ln in lines:
            text = (ln.text or "").strip()
            if not text:
                continue
            if any(b in text for b in self._ACTION_TEXT_BLOCK):
                continue                      # 占位说明/面板标题，不是按钮
            for word, kind in A.ACTION_TEXT.items():
                if word in text:
                    if len(text) > 10:        # 长文本（如 "制造 08:00:00 120"）不按按钮处理
                        continue
                    score = 10.0 + ln.score
                else:
                    if len(word) < 2 or len(text) > 10:
                        continue
                    ratio = difflib.SequenceMatcher(None, word, text).ratio()
                    if ratio < 0.60:
                        continue
                    score = ratio + ln.score * 0.1
                if best is None or score > best[0]:
                    best = (score, kind, ln)
        if best is not None:
            return best[1], best[2]
        return None

    def action_kind(self) -> tuple[str, TextLine | None]:
        """识别制造页右下角主按钮（收货/制造/一键补齐/中止）.

        顺序：① 右下角按钮区 ROI OCR（放大 2x，最快最准，~200ms）
              ② 全屏 OCR（兜底）
              ③ 模板匹配（兜底）
              ④ 都失败 → ("unknown", None)，但 _action_point 会预置为已知锚点，
                 调用方 click_action() 可直接按用户确认过的固定位置点击。
        """
        self._action_point = None
        roi = A.ANCHORS["production"]["rois"].get("action_roi")
        lines: list[TextLine] = []
        if roi:
            try:
                lines = self.s.read(force=True, roi=roi, scale=2.0)
            except Exception:  # noqa: BLE001
                lines = []
        hit = self._match_action(lines)
        full: list[TextLine] = []
        if hit is None:
            full = self.s.read(force=True)
            hit = self._match_action(full)
        if hit is not None:
            kind, ln = hit
            if self.s._frame is not None:
                self._action_point = self.s._frame.ncenter(ln)
            return kind, ln
        if any("插入生产图纸" in norm_text(ln.text) for ln in full):
            self.log("制造页尚未选中配方（右侧仍是「请插入生产图纸」占位），先选配方", "warning")
            return "unknown", None
        tpl = self._template_action()
        if tpl is not None:
            self._action_point = (tpl.nx, tpl.ny)
            self.log(f"OCR 未识别主按钮，模板命中 {tpl.semantic} score={tpl.score:.2f}", "info")
            return tpl.semantic, None
        if self.s.classify(force=False) == "production":
            self._action_point = A.ANCHORS["production"]["points"]["action"]
        return "unknown", None

    def click_action(self, expect: str | None = None, use_fixed: bool = True) -> str:
        """点击右下角主按钮：OCR 定位优先，识别不到就按固定位置点（用户已确认坐标）."""
        kind, ln = self.action_kind()
        if kind == "unknown":
            if not use_fixed:
                return "unknown"
            self.s.click_norm(*A.ANCHORS["production"]["points"]["action"], tag="action=fixed(anchor)")
            self.log("主按钮文字未识别，按已知位置点击右下角按钮（固定坐标兜底）", "warning")
            kind = "fixed"
        elif ln is not None and self.s._frame is not None:
            nx, ny = self.s._frame.ncenter(ln)
            self.s.click_norm(nx, ny, tag=f"action={kind}({ln.text!r})")
        else:
            pt = self._action_point or A.ANCHORS["production"]["points"]["action"]
            self.s.click_norm(*pt, tag=f"action={kind}(anchor)")
        time.sleep(1.3)
        return kind

    def _post_action_guard(self) -> str:
        """点击主按钮后的弹窗守卫：绝不误确认「中止制造」."""
        lines = self.s.read(force=True)
        if self.ocr.one(lines, "不退回") or self.ocr.one(lines, "确认中止") or self.ocr.one(lines, "确定中止"):
            if not self.s.click_text("取消", timeout=0.8):
                self.s.click_text("否", timeout=0.6)
            time.sleep(0.6)
            self.log("检测到「中止制造」确认框，已取消（保护进行中的制造）", "warning")
            return "abort_dialog_canceled"
        if self.ocr.one(lines, "补齐清单"):
            return "replenish_popup"
        if self.ocr.one(lines, "获得") or self.ocr.one(lines, "奖励") or self.ocr.one(lines, "领取成功"):
            self.dismiss_popup()
            return "reward"
        if self.ocr.one(lines, "确认") or self.ocr.one(lines, "确定"):
            if not self.s.click_text("确认", timeout=0.8):
                self.s.click_text("确定", timeout=0.6)
            time.sleep(0.8)
            return "confirmed"
        return "none"

    def _read_timer(self) -> int | None:
        """读右下角/计时器区域的倒计时秒数（没有则 None）."""
        roi = A.ANCHORS["production"]["rois"]["remaining"]
        try:
            lines = self.s.read(force=True, roi=roi, scale=2.0)
        except Exception:  # noqa: BLE001
            return None
        for ln in lines:
            d = parse_duration(ln.text)
            if d and d > 30:
                return d
        return None

    def _verify_started(self, timeout: float = 3.5) -> bool:
        """制造是否真的开始：右下角按钮变「中止/收货」或出现倒计时."""
        deadline = time.time() + timeout
        action_roi = A.ANCHORS["production"]["rois"].get("action_roi")
        timer_roi = A.ANCHORS["production"]["rois"]["remaining"]
        while time.time() < deadline:
            if action_roi:
                hit = self._match_action(self.s.read(force=True, roi=action_roi, scale=2.0))
                if hit and hit[0] in ("abort", "claim"):
                    return True
            for ln in self.s.read(force=True, roi=timer_roi, scale=2.0):
                if parse_duration(ln.text) and (parse_duration(ln.text) or 0) > 30:
                    return True
            time.sleep(0.7)
        return False

    def _template_action(self):
        try:
            if self._tpl is None:
                # 阶段 2：模板匹配统一走 Perception（不再在业务层创建模板引擎）
                from . import perception as perception_mod

                self._tpl = perception_mod.default().templates_matcher()
            frame = self.s._frame.img if self.s._frame is not None else None
            if frame is None:
                return None
            hits = self._tpl.detect_actions(
                frame, threshold=0.72, semantics=("craft", "replenish", "abort"))
            return hits[0] if hits else None
        except Exception:  # noqa: BLE001
            return None

    def list_recipes(self, scale: float = 1.5) -> list[TextLine]:
        """配方列表候选：全屏 OCR 中位于左侧区域的文本行（不依赖固定 ROI）."""
        lines = self.s.read(force=True)
        if self.s._frame is None:
            return []
        w, h = self.s._frame.size
        return [ln for ln in lines if ln.center[0] < 0.55 * w and ln.center[1] > 0.12 * h]

    def _list_roi(self) -> tuple[float, float, float, float]:
        return A.ANCHORS["production"]["rois"].get("list") or (0.030, 0.130, 0.320, 0.960)

    def _list_scroll_point(self) -> tuple[float, float]:
        """滚轮落点：必须在左侧配方列表上，否则滚的是右侧详情/3D 预览，列表不动."""
        x0, y0, x1, y1 = self._list_roi()
        return ((x0 + x1) / 2.0, min(0.80, max(0.20, (y0 + y1) / 2.0)))

    def _list_lines(self) -> list[TextLine]:
        try:
            lines = self.s.read(force=True, roi=self._list_roi(), scale=1.8)
        except Exception:  # noqa: BLE001
            lines = []
        return lines or self.list_recipes()

    @staticmethod
    def _norm_chars(text: str) -> str:
        return re.sub(r"[^0-9A-Z\u4e00-\u9fff]", "", (text or "").upper())

    def _ammo_near_rows(self, lines: list[TextLine], item_name: str) -> list[TextLine]:
        """OCR 把弹种认错时（例如 TTV 被读成 3008LKTTV），挑出**弹种后缀一致**的行。

        只用于"点进去再用详情标题复核"，绝不直接按它开工：
        TAC-TX 与 TTV 后缀不同，不会被混进来。
        """
        parsed = ammo.parse_ammo_name(item_name)
        if not parsed:
            return []
        cal, variant = parsed
        token = self._norm_chars(variant).replace("_", "")
        cal_token = self._norm_chars(cal).replace("_", "")
        if not token:
            return []
        out: list[TextLine] = []
        for ln in lines:
            norm = self._norm_chars(ln.text)
            # 旧实现只认 .300 BLK（"300"/"BLK"），4.6x30 / 5.56 等口径的
            # 候选行永远进不了"点进去用标题复核"的兜底。
            same_cal = cal_token in norm or cal_token[:3] in norm or "BLK" in norm
            if token in norm and same_cal:
                out.append(ln)
        out.sort(key=lambda ln: ln.center[1])   # 从上到下
        return out[:2]

    def _click_recipe_row(self, ln: TextLine, item_name: str, is_ammo: bool,
                          require_title: bool = False) -> bool:
        """点击列表行，并用右侧详情标题复核是否选对了配方."""
        assert self.s._frame is not None
        nx, ny = self.s._frame.ncenter(ln)
        self.s.click_norm(nx, ny, tag=f"recipe={ln.text!r}")
        time.sleep(0.8)
        title = self.current_recipe_title()
        if is_ammo:
            ok, reason = ammo.strict_match(item_name, title or "")
            if not ok and not title:
                time.sleep(0.7)                      # 详情可能还没渲染完，再读一次
                title = self.current_recipe_title()
                ok, reason = ammo.strict_match(item_name, title or "")
            if not ok and title:
                self.log(f"弹药详情标题校验失败：期望 {item_name!r}，实际 {title!r}（{reason}）", "error")
                self.dump("ammo_title_mismatch")
                return False
            if not ok and require_title:
                self.log(f"详情标题未识别，不能确认选中的是 {item_name!r}，不冒险开工", "warning")
                return False
        elif title and _ratio(item_name, title) < 0.35:
            self.log(f"注意：详情标题 {title!r} 与目标 {item_name!r} 相似度低", "warning")
        return True

    def select_recipe(self, item_name: str, max_scroll: int = 10) -> bool:
        """在制造页左侧列表选中目标物品.

        - **弹药严格匹配**（口径+弹种后缀），防止 `.300 BLK TTV` 误选成 `TAC-TX`；
        - 先把列表**滚回顶部**，再逐屏向下扫；滚轮落点固定在列表上
          （此前滚轮落在屏幕中间 → 列表不动 → 背包/护甲等靠下的配方永远找不到）；
        - 列表里确实没有该配方（未解锁/设施等级不足）时明确报错并 skip，不算致命失败。
        """
        is_ammo = ammo.is_ammo_name(item_name)
        at = self._list_scroll_point()
        seen: list[str] = []
        ambiguous: list[str] = []
        # 1) 回顶，从第一行开始扫
        try:
            self.s.scroll(12, at=at)
            time.sleep(0.4)
        except Exception:  # noqa: BLE001
            pass
        for attempt in range(max_scroll + 1):
            lines = self._list_lines()
            seen.extend(ln.text for ln in lines if ln.text)
            hit = None
            if is_ammo:
                for ln in lines:
                    ok, reason = ammo.strict_match(item_name, ln.text)
                    if ok:
                        hit = ln
                        break
                    if reason == "ambiguous":
                        ambiguous.append(ln.text)
                if hit is None and ambiguous:
                    self.log(f"弹药匹配：列表条目缺少弹种后缀 {sorted(set(ambiguous))[:4]}，"
                             f"不做猜测（需要精确的 {item_name!r}）", "warning")
                    return False
            else:
                hit = best_line(item_name, lines, threshold=0.50)
            if hit and self._click_recipe_row(hit, item_name, is_ammo):
                return True
            if is_ammo and hit is None:
                # OCR 认错字时，按"弹种后缀一致"点进去复核（详情标题是最终裁判）
                for near in self._ammo_near_rows(lines, item_name):
                    self.log(f"列表 OCR 文本 {near.text!r} 疑似 {item_name!r}，点进去用详情标题复核", "warning")
                    if self._click_recipe_row(near, item_name, is_ammo, require_title=True):
                        return True
            if attempt < max_scroll:
                self.s.scroll(-2, at=at)
                time.sleep(0.55)
        try:
            self.s.scroll(12, at=at)                 # 收尾回顶，不把列表留在半路
        except Exception:  # noqa: BLE001
            pass
        scanned = sorted({t for t in seen if t})
        self.log(f"配方列表里没有 {item_name!r}：该设施可能未解锁此配方（等级/图纸不足），"
                 f"已跳过、不影响其它设施。扫到的条目：{scanned[:12]}", "error")
        self.dump("select_recipe_fail")
        return False

    def current_recipe_title(self) -> str:
        """右侧详情标题：优先按 anchors 的 detail_title ROI 识别（0.325~0.49 在屏幕左半侧），
        取不到再退化为"右半屏最高文本框".

        注意：真实界面/anchors 里详情标题 ROI 的 x 中心约 0.41，**并不在右半屏**
        （这里曾用 ``x > 0.52*w`` 过滤，导致永远读不到、只能拿到页面标题）。
        """
        roi = A.ANCHORS["production"]["rois"].get("detail_title")
        if roi:
            try:
                lines = self.s.read(force=True, roi=roi, scale=1.6)
                text = " ".join(ln.text for ln in lines).strip()
                if text:
                    return text
            except Exception:  # noqa: BLE001
                pass
        lines = self.s.read(force=True)
        if self.s._frame is None:
            return ""
        w, h = self.s._frame.size
        # 只认详情面板**顶部标题带**里的最大字：不能拿右上角货币(184M)/标签当标题
        cands = [ln for ln in lines
                 if ln.center[0] > 0.28 * w and ln.center[1] < 0.34 * h and ln.center[1] > 0.10 * h]
        if not cands:
            return ""
        cands.sort(key=lambda ln: -ln.height)
        return cands[0].text

    # ---------------------------------------------------------------- 材料持有量
    @staticmethod
    def _hold_from_row(text: str) -> int | None:
        """从一行 OCR 文本里判"持有量"，判不准就返回 None（宁可不填也不填错）.

        只认三种可验证的写法：

        * ``持有 12``（有关键词，最可信）
        * ``2/12``（需要/持有，取斜杠后面）
        * 只有单独一个数字 → 视为"需要量"，**不当作持有**（否则会把需求量当库存，
          计划就会少买材料）
        """
        t = (text or "").replace(",", "")
        if "持有" in t:
            tail = t.split("持有", 1)[1]
            m = re.search(r"\d+", tail)
            return int(m.group(0)) if m else None
        if "/" in t:
            nums = re.findall(r"\d+", t)
            if len(nums) >= 2:
                return int(nums[-1])
        return None

    def read_recipe_materials(self, item_name: str, facility: str | None = None,
                              names: list[str] | None = None,
                              expect_counts: list[int] | None = None,
                              *, by_detail: bool = True) -> dict[str, int]:
        """读制造页配方详情里的材料持有量（供 GUI「读当前设施持有量」按钮）.

        ``by_detail=True``（2026-11-24 起默认）：数字式材料栏先逐个点开图标读品名，
        把「图标位置 → 材料名」钉死后再配 ``N/M``。关掉就退回旧的顺序假设。

        **读不到就返回空 dict**，绝不猜、绝不改写用户手填的值。返回
        ``{材料名: 持有量}``，只包含能确认的行。

        实机界面有两种写法（2026-11-23 01:00 用户截图确认）：

        * **文字式**：材料名 + 「持有 N」在同一行 → 按名字配（最稳）；
        * **数字式**（更常见的实机样式）：材料栏只有一排图标，图标下方写
          ``N/M``，**N=持有、M=需要**，没有材料名文字。这时按图标从左到右的
          顺序映射到配方材料表（:func:`parse_material_fractions` 里做强校验）。

        ``expect_counts`` 是配方每种材料的**单次需求量**，数字式解析时用来核对
        "M 列"，对不上就整体放弃（宁可不填，也不张冠李戴）。
        """
        try:
            if facility:
                if not self.open_facility(facility):
                    self.log(f"读材料持有量：打不开设施 {facility}", "warning")
                    return {}
            if not self.select_recipe(item_name):
                self.log(f"读材料持有量：选不中配方 {item_name!r}", "warning")
                return {}
            roi = A.ANCHORS["production"]["rois"].get("detail_body") or (0.32, 0.20, 0.98, 0.82)
            lines = self.s.read(force=True, roi=roi, scale=1.8)
            if self.s._frame is None:
                return {}
            _w, h = self.s._frame.size
        except Exception as exc:  # noqa: BLE001
            self.log(f"读材料持有量异常：{type(exc).__name__}: {exc}", "warning")
            return {}
        if not lines:
            return {}

        # 按纵坐标聚成"视觉行"（OCR 常把名字和数字拆成两段，同高要合并）
        buckets: dict[int, list] = {}
        for ln in lines:
            if not str(ln.text or "").strip():
                continue
            key = int(ln.center[1] / max(1.0, 0.012 * h))
            buckets.setdefault(key, []).append(ln)
        rows: list[str] = []
        for key in sorted(buckets):
            lns = sorted(buckets[key], key=lambda x: x.center[0])
            rows.append(" ".join(str(x.text).strip() for x in lns))

        want = [n for n in (names or []) if n]
        out: dict[str, int] = {}
        for idx, text in enumerate(rows):
            for name in want:
                if name in out:
                    continue
                hit = name in text or _ratio(name, text) >= 0.45
                if not hit:
                    continue
                qty = self._hold_from_row(text)
                if qty is None and idx + 1 < len(rows):
                    nxt = rows[idx + 1]
                    # 数字被拆到下一行时，要求下半行确实是"持有"才采信
                    if "持有" in text or "持有" in nxt:
                        qty = self._hold_from_row(text + " " + nxt)
                if qty is not None:
                    out[name] = qty
        self.log(f"读材料持有量 {item_name}：解析到 "
                 f"{ {k: v for k, v in out.items()} or '无' }（共 {len(rows)} 行文本）", "info")
        if out:
            return out
        # 文字式没读到 → 试数字式（实机更常见：只有图标 + "持有/需要"）
        return self._read_material_fractions(item_name, names or [],
                                             expect_counts, by_detail=by_detail,
                                             facility=facility)

    def _read_material_fractions(self, item_name: str, names: list[str],
                                 expect_counts: list[int] | None = None,
                                 *, by_detail: bool = True,
                                 facility: str | None = None) -> dict[str, int]:
        """读材料栏那排 ``持有/需要`` 数字，按图标顺序配到配方材料名.

        ``by_detail``（默认开，2026-11-24 用户口径「默认全自动」）：数字式材料栏
        只有 ``N/M`` 没有名字，原先按图标顺序硬配——两种「需要 1」的材料换个位置
        就张冠李戴（实跑把粉碎钳 3 读成 0，于是去买 59,863 的粉碎钳、卡死 10 小时）。
        现在先逐个点开图标读品名，把「第几个图标 = 哪个材料」钉死，再用这张顺序表
        去配数字；绑不上就整条放弃，退回原来的顺序假设（不会比改之前更差）。
        """
        roi = (A.ANCHORS["production"]["rois"].get("material_strip")
               or (0.285, 0.745, 0.660, 0.930))
        try:
            lines = self.s.read(force=True, roi=roi, scale=2.0)
        except Exception as exc:  # noqa: BLE001
            self.log(f"读材料栏数字失败：{type(exc).__name__}: {exc}", "warning")
            return {}
        toks = [(float(ln.center[0]), float(ln.center[1]), str(ln.text))
                for ln in (lines or [])]
        use_names, use_counts = list(names), list(expect_counts or [])
        if by_detail and names:
            bound = self.bind_material_icons(names, item_name=item_name,
                                            facility=facility)
            if bound and all(bound):
                use_names = bound
                use_counts = [int(expect_counts[names.index(n)])
                              if expect_counts and n in names else 0
                              for n in bound]
                self.log(f"材料图标绑定：{dict(enumerate(bound, 1))}", "info")
        got = parse_material_fractions(toks, use_names, use_counts or None)
        if got:
            self.log(f"读材料持有量 {item_name}（数字式）：{got}", "info")
        else:
            self.log(f"读材料持有量 {item_name}：材料栏数字没解析成功"
                     f"（看到 {len(toks)} 段文本），按推演处理", "warning")
        return got

    def _material_icon_points(self) -> list[tuple[float, float]]:
        """材料栏每个图标「N/M」的中心点（归一化），从左到右."""
        roi = (A.ANCHORS["production"]["rois"].get("material_strip")
               or (0.285, 0.745, 0.660, 0.930))
        try:
            lines = self.s.read(force=True, roi=roi, scale=2.0) or []
        except Exception:  # noqa: BLE001
            return []
        rows: dict[int, list] = {}
        for ln in lines:
            if not _FRAC_RE.search(str(ln.text or "")):
                continue
            rows.setdefault(int(float(ln.center[1]) // 14.0), []).append(ln)
        if not rows:
            return []
        band = max(rows.values(), key=len)
        pts: list[tuple[float, float]] = []
        for ln in sorted(band, key=lambda x: x.center[0]):
            try:
                pts.append(self.s._frame.ncenter(ln))
            except Exception:  # noqa: BLE001
                continue
        return pts

    def _popup_material_name(self, names: list[str]) -> str:
        """在整屏 OCR 里找与某个材料名最像的一行（点开图标后弹出的卡片标题）."""
        try:
            lines = self.s.read(force=True)
        except Exception:  # noqa: BLE001
            return ""
        best, best_r = "", 0.0
        for ln in lines or []:
            txt = str(ln.text or "").strip()
            if not txt or _FRAC_RE.fullmatch(txt):
                continue
            for nm in names:
                r = _ratio(nm, txt)
                if r > best_r:
                    best, best_r = nm, r
        return best if best_r >= 0.62 else ""

    def bind_material_icons(self, names: list[str], *, item_name: str = "",
                            facility: str | None = None) -> list[str]:
        """点开材料栏每个图标读品名，返回「按图标顺序」的材料名列表.

        用户口径（2026-11-24）：悬停不显示名字，**必须点开界面**。所以这一步是
        逐个点图标 → 读卡片标题 → ESC 关掉。任何一格读不出名字就返回空列表，
        调用方退回旧行为（按图标顺序猜），绝不半猜半填。
        """
        pts = self._material_icon_points()
        if len(pts) != len(names):
            return []
        out: list[str] = []
        for i, (nx, ny) in enumerate(pts):
            try:
                self.s.click_norm(nx, max(0.02, ny - 0.035),
                                  tag=f"material_icon_{i + 1}")
                time.sleep(0.9)
                out.append(self._popup_material_name(names))
                self.esc(times=1, wait=0.4)
            except Exception as exc:  # noqa: BLE001
                self.log(f"点材料图标 {i + 1} 失败：{type(exc).__name__}: {exc}",
                         "warning")
                out.append("")
            if not self._material_icon_points():
                # ESC 把详情页也退掉了：重新打开，别让后面的读数全部落空
                self.log("点材料图标后详情页被关掉，重新打开配方", "warning")
                try:
                    if facility:
                        self.open_facility(facility)
                    if item_name:
                        self.select_recipe(item_name)
                except Exception:  # noqa: BLE001
                    pass
                if not self._material_icon_points():
                    return []
        if len(out) != len(names) or len(set(out)) != len(out):
            # 两次读到同一个名字（或读空）说明这轮点击没定位准，整条放弃
            return []
        return out

    # ------------------------------------- 部门兑换处的材料持有量（2026-11-28）
    #
    # 用户口径：兑换料（盒装挂耳咖啡 / 海盗弯刀 / 可编程处理器 / 清新橘味能量凝胶）
    # 不在任何配方面板里，账本永远是 0，于是每轮都按"缺 1 个"重复买（弯刀 23:28 /
    # 23:43 / 23:51 连买 3 次）。兑换详情面板其实**画了** `持有/需要` 的分数，
    # 和制造页材料栏一模一样，读它就能把账本纠回真值。
    def dept_hold_signature(self) -> tuple[int, ...]:
        """兑换详情材料栏里「持有」那一列的数字（按图标从左到右）；读不到返回空.

        2026-12-04 用途：兑换提交后游戏**不弹成功框**，只是把持有数改小、
        限购减 1。旧的 verify_received 等弹窗「获得/兑换成功」永远等不到，
        明明换成了也报 unknown（每轮重复兑换）。改成比较提交前后的这串数字：
        只要有一个位置变小，就是真成交。
        """
        try:
            toks = self._dept_material_tokens()
        except Exception:  # noqa: BLE001
            return ()
        out: list[int] = []
        for _x, _y, txt in sorted(toks, key=lambda t: (t[0], t[1])):
            m = _FRAC_RE.search(str(txt))
            if not m:
                continue
            out.append(int(m.group(1)))
        return tuple(out)

    def _dept_material_tokens(self) -> list[tuple[float, float, str]]:
        """兑换详情材料栏里 ``持有/需要`` 的分数片段（像素坐标）.

        这排字很小（960x540 参考图里只有 8px 高，单档放大经常只认出其中一个），
        所以按「3 档放大」都跑一遍，再按位置去重取并集。
        1600x900 实机下字号约 1.7 倍，正常情况下第一档就能读全。
        """
        base = tuple(A.ANCHORS["department"]["rois"].get("material_strip")
                     or (0.775, 0.655, 0.940, 0.735))
        # 2026-12-04 提速：原来跑「2 个 ROI × 3 档放大」= 6 次 OCR，实测量到
        # 3.0 档 1.6s、2.4 档 1.06s、1.8 档 0.94s，一次读满要 7 秒多——而这条
        # 路径每次兑换、每次对账读持有量都要走。收紧 ROI 之后，紧框 + 3 档
        # 就够（宽框那套是早期 ROI 没标定时用的），耗时降到一半以下。
        rois = [base]
        seen: dict[tuple[int, int], tuple[float, float, str]] = {}
        for roi in rois:
            for scale in (3.0, 2.4, 1.8):
                try:
                    lines = self.s.read(force=True, roi=roi, scale=scale) or []
                except Exception as exc:  # noqa: BLE001
                    self.log(f"读兑换材料栏失败（scale={scale}）：{exc!r}", "debug")
                    continue
                for ln in lines:
                    txt = str(getattr(ln, "text", "") or "").strip()
                    if not _FRAC_RE.search(txt):
                        continue
                    key = (int(ln.center[0] // 8), int(ln.center[1] // 8))
                    seen.setdefault(key, (float(ln.center[0]),
                                          float(ln.center[1]), txt))
        return list(seen.values())

    def _dept_material_icon_points(self) -> list[tuple[float, float]]:
        """材料图标中心（归一化，从左到右）：分数行往上挪一点就是图标."""
        toks = self._dept_material_tokens()
        if not toks or self.s._frame is None:
            return []
        w, h = self.s._frame.size
        pts = [(float(x) / w, float(y) / h) for x, y, _t in toks]
        return sorted(pts, key=lambda p: p[0])

    def _bind_dept_material_icons(self, names: list[str]) -> list[str]:
        """逐个点开兑换材料图标读品名，返回「按图标顺序」的材料名.

        必须做这一步：两种材料的需要量常常都是 1（``0/1 0/1``），只按图标顺序
        配名字会把"弯刀有、咖啡没有"读反，反而买错东西。任何一格读不出名字就
        整条返回空列表——宁可不填，也不张冠李戴。
        """
        pts = self._dept_material_icon_points()
        if len(pts) != len(names):
            self.log(f"兑换材料图标数 {len(pts)} 与材料种数 {len(names)} 不一致，不绑定",
                     "warning")
            return []
        out: list[str] = []
        for i, (nx, ny) in enumerate(pts):
            try:
                self.s.click_norm(nx, max(0.02, ny - 0.031),
                                  tag=f"dept_material_icon_{i + 1}")
                time.sleep(0.9)
                out.append(self._popup_material_name(names))
                self.esc(times=1, wait=0.4)
            except Exception as exc:  # noqa: BLE001
                self.log(f"点兑换材料图标 {i + 1} 失败：{type(exc).__name__}: {exc}",
                         "warning")
                out.append("")
        if not all(out) or len(set(out)) != len(out):
            return []
        return out

    def read_exchange_holdings(self, items: list[str] | None = None) -> dict[str, int]:
        """读部门兑换详情的材料持有量：``{材料名: 持有量}``；读不准就返回 ``{}``.

        ``items`` 缺省为兑换表里全部兑换品（钛合金 / 高级燃料）。每种要两次
        导航：进部门 → 找卡片 → 点开详情 → 读材料栏 → 点图标绑名字。

        **任何一步拿不准都返回空**，绝不猜：空字典对调用方等于"没读到"，
        账本不会被写脏（写脏会让下一轮少买料、开工被 blocked）。
        """
        try:
            from .custom_layer import exchange_table
            tab = exchange_table()
        except Exception as exc:  # noqa: BLE001
            self.log(f"读兑换持有量：兑换表读取失败 {exc!r}", "warning")
            return {}
        targets = [str(x) for x in (items or list(tab)) if str(x) in tab]
        out: dict[str, int] = {}
        for item in targets:
            spec = tab.get(item) or {}
            mats = [str(m.get("name") or "") for m in (spec.get("materials") or [])]
            needs = [int(m.get("qty") or 1) for m in (spec.get("materials") or [])]
            pairs = [(n, q) for n, q in zip(mats, needs) if n]
            if not pairs:
                continue
            names = [n for n, _q in pairs]
            try:
                if not self.open_department("医疗部门", "收集品"):
                    self.log(f"读兑换持有量：进不了医疗部门（{item}）", "warning")
                    self.dump(f"dept_exchange_nav_fail_{item}")
                    continue
                hit = self.find_department_item(item)
                if hit is None:
                    self.log(f"读兑换持有量：部门里找不到 {item}", "warning")
                    self.dump(f"dept_exchange_item_missing_{item}")
                    continue
                assert self.s._frame is not None
                nx, ny = self.s._frame.ncenter(hit)
                self.s.click_norm(nx, ny, tag=f"dept_item={hit.text!r}")
                time.sleep(1.0)
                bound = self._bind_dept_material_icons(names)
                if not bound:
                    # 2026-12-04 实跑：兑换刚提交完、页面还在转场时点卡片，详情面板
                    # 没渲染出来（右侧只有「医疗部门 LV.3」占位），图标数读成 0。
                    # 这里重开一次详情再试，仍不行才判「读不到」。
                    time.sleep(1.2)
                    self.s.invalidate()
                    hit2 = self.find_department_item(item)
                    if hit2 is not None and self.s._frame is not None:
                        nx2, ny2 = self.s._frame.ncenter(hit2)
                        self.s.click_norm(nx2, ny2, tag=f"dept_item_retry={hit2.text!r}")
                        time.sleep(1.4)
                        bound = self._bind_dept_material_icons(names)
                if not bound:
                    self.log(f"读兑换持有量 {item}：材料图标名没绑上，按'读不到'处理",
                             "warning")
                    self.dump(f"dept_exchange_bind_fail_{item}")
                    continue
                toks = self._dept_material_tokens()
                need_of = dict(pairs)
                got = parse_material_fractions(
                    toks, bound, [int(need_of.get(n) or 0) for n in bound])
                if not got:
                    self.log(f"读兑换持有量 {item}：材料栏分数没解析出来"
                             f"（看到 {len(toks)} 段），按'读不到'处理", "warning")
                    self.dump(f"dept_exchange_frac_fail_{item}")
                    continue
                self.log(f"读兑换持有量 {item}：{got}", "info")
                out.update(got)
            except Exception as exc:  # noqa: BLE001
                self.log(f"读兑换持有量 {item} 异常：{type(exc).__name__}: {exc}",
                         "warning")
                continue
        return out

    def handle_replenish(self, allow_buy: bool = False, max_price: int = 0) -> str:
        """材料不足时的一键补齐弹窗：返回 bought / skipped / unknown."""
        lines = self.s.read(force=True)
        if not self.ocr.one(lines, "补齐清单"):
            return "unknown"
        price = None
        for ln in lines:
            if "总价" in ln.text or "合计" in ln.text:
                price = parse_int(ln.text)
                if price:
                    break
        if price is None:
            roi = A.ANCHORS["replenish"]["rois"]["price"]
            for ln in self.s.read(force=True, roi=roi, scale=1.6):
                price = parse_int(ln.text)
                if price:
                    break
        self.log(f"一键补齐弹窗：材料总价 {price}", "info")

        def _click_button(name: str, fallback: tuple[float, float], tag: str) -> None:
            if not self.s.click_text(name, timeout=0.6):
                self.s.click_norm(*fallback, tag=tag)

        if not allow_buy:
            self.log("未开启自动购买材料，取消补齐", "warning")
            _click_button("取消", A.ANCHORS["replenish"]["points"]["cancel"], "replenish_cancel")
            time.sleep(0.6)
            return "skipped"
        if max_price and price and price > max_price:
            self.log(f"材料总价 {price} 超过上限 {max_price}，取消", "warning")
            _click_button("取消", A.ANCHORS["replenish"]["points"]["cancel"], "replenish_cancel")
            time.sleep(0.6)
            return "skipped"
        guard_legacy_submit("S04", "craft", "replenish_buy",
                            dry_run=bool(getattr(self.s, "dry_run", True)))
        _click_button("购买", A.ANCHORS["replenish"]["points"]["buy"], "replenish_buy")
        time.sleep(1.5)
        self.dismiss_popup()
        return "bought"

    def dismiss_popup(self) -> None:
        """关闭可能出现的奖励/提示弹窗."""
        for _ in range(2):
            lines = self.s.read(force=True)
            if self.ocr.one(lines, "奖励") or self.ocr.one(lines, "获得"):
                pt = A.ANCHORS["collect"]["points"]["dismiss"]
                self.s.click_norm(*pt, tag="dismiss_reward")
                time.sleep(0.8)
                continue
            if self.ocr.one(lines, "仓库空间不足"):
                self.log("仓库空间不足，需要清理仓库", "error")
                self.dump("warehouse_full")
                return
            break

    def craft_one(self, facility: str, item_name: str, allow_buy: bool = False,
                  max_material_cost: int = 0) -> str:
        """制造一件物品：进入设施 → 选配方 → 点右下角「制造/收货」→ 校验.

        最后一步按用户确认的固定坐标兜底点击（文字识别不出来也能点）。
        Returns: started / need_materials / already / failed
        """
        if not self.open_facility(facility):
            return "failed"
        kind, _ = self.action_kind()
        if kind == "claim":
            self.log("该设施有已完成产物，先收货")
            self.claim_from_production()
            kind, _ = self.action_kind()
        if kind in ("abort", "claim"):
            if kind == "abort":
                self.log("该设施正在制造中，跳过", "warning")
                return "already"
        if not self.select_recipe(item_name):
            self.log(f"跳过 {item_name}：当前设施配方列表里选不到（未解锁/等级不足），继续处理其它设施", "warning")
            self.esc()
            return "recipe_missing"
        for _ in range(3):
            kind, _ = self.action_kind()
            if kind == "replenish":
                res = self.handle_replenish(allow_buy=allow_buy, max_price=max_material_cost)
                if res != "bought":
                    return "need_materials"
                continue
            if kind == "claim":
                self.claim_from_production()
                continue
            if kind == "abort":
                self.log("该设施正在制造中，跳过", "warning")
                return "already"
            break
        pre_timer = self._read_timer()
        guard_legacy_submit("S03", "craft", "craft_start",
                            dry_run=bool(getattr(self.s, "dry_run", True)))
        clicked = self.click_action(expect="craft")
        guard = self._post_action_guard()
        if guard == "replenish_popup":
            res = self.handle_replenish(allow_buy=allow_buy, max_price=max_material_cost)
            if res != "bought":
                return "need_materials"
            self.click_action(expect="craft")
            guard = self._post_action_guard()
        self.log(f"主按钮点击结果={clicked} 守卫={guard}", "debug")
        started = self._verify_started()
        # 2026-11-23：这里原本有一条「pre/post 倒计时差 <5s 判 already」，但空闲制造页
        # 右下角的「08:00:00」是配方耗时而不是倒计时，开工后只少几秒，于是真开工被记成
        # 「本来就在制造」。设施在制的情况上面已经按 kind=abort 提前返回，所以
        # started=True 必然是本次点起来的。
        if started:
            self.log(f"制造已开始（倒计时/中止按钮已出现，计时 {self._read_timer()}）", "info")
            self.esc()
            return "started"
        # 可能按钮是「收货」：先收货，再重新制造
        kind2, _ = self.action_kind()
        if kind2 == "claim":
            self.log("点击后出现「收货」，先收货再制造", "info")
            self.claim_from_production()
            if self.open_facility(facility) and self.select_recipe(item_name):
                guard_legacy_submit("S03", "craft", "craft_start",
                                    dry_run=bool(getattr(self.s, "dry_run", True)))
                self.click_action(expect="craft")
                if self._verify_started():
                    self.esc()
                    return "started"
        self.dump("craft_unconfirmed")
        self.esc()
        return "failed"

    def claim_from_production(self) -> bool:
        """在制造页点收货（OCR 优先，固定坐标兜底），并处理奖励弹窗."""
        kind_before, _ = self.action_kind()
        guard_legacy_submit("S05", "craft", "craft_claim",
                            dry_run=bool(getattr(self.s, "dry_run", True)))
        clicked = self.click_action(expect="claim")
        guard = self._post_action_guard()
        if guard == "reward":
            self.log("收货成功（已关闭奖励弹窗）", "info")
            self.esc()
            return True
        time.sleep(0.8)
        kind_after, _ = self.action_kind()
        if kind_before in ("claim", "fixed") and kind_after != "claim":
            self.log("收货完成（主按钮已变化）", "info")
            self.esc()
            return True
        if kind_after == "claim":
            self.log("点了收货但按钮仍是「收货」，可能未成功", "warning")
        self.esc()
        return False

    # ---------------------------------------------------------------- 部门/交易行
    def _at_department(self) -> bool:
        """是否已在「部门」页。

        2026-11-20 实机：点「部门」其实已经进入部门页（五张部门卡 + 军需处页签都在），
        但 ``screen()`` 没判成 department，``open_department`` 于是反复 ESC 把自己
        退出部门 → 兑换任务全部 nav_fail。这里用页面文字兜底判定，不依赖分类器。
        """
        try:
            texts = [ln.text for ln in self.s.read(force=True)]
        except Exception:  # noqa: BLE001
            return False
        return any(("军需处" in t) or ("部门任务" in t) or ("赛季任务" in t)
                   for t in texts)

    def _dept_page_kind(self) -> str:
        """判定当前在部门体系的哪一层（只读屏，不点击）.

        2026-12-04 实机层级（顶栏「部门」点进去之后）：

        * ``mission``  —— 部门任务页：顶部「部门任务/赛季任务/军需处」在 y≈0.10；
        * ``shop``     —— 军需处页：同样那排页签，但页面主体是 5 张部门卡，
                          卡底部门名在 y≈0.63；
        * ``grid``     —— 物品栅格页：顶部换成五部门 tab（y≈0.07）+ 二级 tab
                          （y≈0.12），「军需处」这排字消失。

        旧实现只认「军需处」字样就往下点 tab/二级 tab，结果一直停在 mission 层，
        所有点击落在空处 → 三个兑换品全部 not_found（2026-12-04 01:12 现场图证实）。
        """
        try:
            lines = self.s.read(force=True)
        except Exception:  # noqa: BLE001
            return ""
        if self.s._frame is None:
            return ""
        h = float(self.s._frame.size[1]) or 1.0
        def near(txt: str, ny: float, tol: float = 0.02) -> bool:
            return any(txt in str(ln.text) and abs(ln.center[1] / h - ny) < tol
                       for ln in lines)
        if near("部门", 0.072) and not near("军需处", 0.101):
            return "grid"
        if near("军需处", 0.101):
            # 军需处页才有卡内的二级分类词（药品/收集品/材料箱…）落在卡片下半区；
            # 部门任务页的卡是任务封面（震荡危情/跨越生命线…），没有这些词。
            subs = ("药品", "收集品", "材料箱", "医药箱", "枪械", "弹药箱", "限购")
            if any(t in str(ln.text) and ln.center[1] / h > 0.65 for ln in lines
                   for t in subs):
                return "shop"
            return "mission"
        return ""

    def open_department(self, department: str = "医疗部门", sub_tab: str = "收集品") -> bool:
        """从大厅打开部门(军需处)并切到指定部门/二级分类.

        大厅顶栏顺序（资料）：开始游戏/仓库/特战干员/部门/交易行/特勤处/改枪台。
        部门页结构（2026-12-04 实测）：部门任务 / 赛季任务 / 军需处 →
        军需处页（5 张部门卡，卡内二级分类）→ 物品栅格页（顶部五部门 tab +
        二级 tab）。三步都必须走，缺一步就停在上一层、后面全部点空。
        """
        for _ in range(6):
            if self._at_department():
                break
            scr = self.screen()
            if scr == "department":
                break
            if scr != "lobby":
                self.esc()
                continue
            if not self.nav.click_top_entry("部门", on_lobby=True):
                self.dump("open_department_entry_missing")
                return False
            time.sleep(1.5)
        if not self._at_department() and self.screen() != "department":
            self.dump("open_department_fail")
            return False

        pts = A.ANCHORS["department"]["points"]
        kind = self._dept_page_kind()
        # 已经在栅格页（连续两次调用，比如先读持有量再兑换）：只切部门/二级 tab，
        # 不要 ESC 回大厅重走一遍（会多花 6–10 秒）。
        if kind == "grid":
            tab = pts["tabs"].get(department)
            if tab is not None:
                self.s.click_norm(*tab, tag=f"tab={department}")
                time.sleep(0.6)
            sub = pts["sub_tabs"].get(sub_tab)
            if sub is None:
                self.log(f"二级分类「{sub_tab}」没有校准坐标，不盲点", "warning")
                return False
            self.s.click_norm(*sub, tag=f"subtab={sub_tab}")
            time.sleep(0.6)
            return True
        # 1) 部门任务页 → 军需处（固定坐标；用户口径：只保留坐标点击）
        if kind in ("mission", "shop"):
            shop = pts.get("shop_tab")
            if shop is None:
                self.log("军需处页签没有校准坐标，不盲点", "warning")
                return False
            self.s.click_norm(*shop, tag="dept_shop_tab")
            time.sleep(1.0)
            kind = self._dept_page_kind()
        # 2) 军需处页 → 该部门卡片（点卡底部门名，进栅格页的默认二级分类）
        if kind == "shop":
            card = (pts.get("cards") or {}).get(department)
            if card is None:
                self.log(f"部门「{department}」没有校准卡片坐标，不盲点", "warning")
                return False
            self.s.click_norm(*card, tag=f"dept_card={department}")
            time.sleep(1.3)
            kind = self._dept_page_kind()
        if kind != "grid":
            self.log(f"没能进到「{department}」物品栅格页（当前层 {kind or '未知'}）",
                     "warning")
            self.dump(f"open_department_not_grid_{department}")
            return False
        # 3) 二级分类（药品/收集品/材料箱/医药箱/特殊道具）——固定坐标
        sub = pts["sub_tabs"].get(sub_tab)
        if sub is None:
            self.log(f"二级分类「{sub_tab}」没有校准坐标，不盲点", "warning")
            return False
        self.s.click_norm(*sub, tag=f"subtab={sub_tab}")
        time.sleep(0.8)
        return True

    def find_department_item(self, name: str, max_scroll: int = 6) -> TextLine | None:
        """部门商店物品栅格里找目标物品名（全屏 OCR，限定左侧物品区）."""
        for _ in range(max_scroll + 1):
            lines = self.s.read(force=True)
            if self.s._frame is None:
                return None
            w, h = self.s._frame.size
            cands = [ln for ln in lines if 0.02 * w < ln.center[0] < 0.74 * w and ln.center[1] > 0.12 * h]
            hit = best_line(name, cands, threshold=0.55)
            if hit:
                return hit
            self.s.scroll(-4, at=self._grid_scroll_point())
            time.sleep(0.5)
        return None

    def _grid_scroll_point(self) -> tuple[float, float]:
        """部门商店/仓库等栅格的滚轮落点（必须在栅格上，否则滚的是右侧详情）."""
        roi = A.ANCHORS["department"]["rois"].get("grid") or (0.03, 0.15, 0.72, 0.75)
        return ((roi[0] + roi[2]) / 2.0, min(0.75, max(0.20, (roi[1] + roi[3]) / 2.0)))

    def buy_department_item(self, name: str, qty: int = 1, max_total: int = 0) -> str:
        """在部门商店购买/兑换物品（点卡片 -> 读价 -> 兑换/购买）."""
        hit = self.find_department_item(name)
        if not hit:
            self.dump(f"dept_item_not_found_{name}")
            return "not_found"
        nx, ny = self.s._frame.ncenter(hit)  # type: ignore[union-attr]
        self.s.click_norm(nx, ny, tag=f"dept_item={hit.text!r}")
        time.sleep(0.9)
        # 读右侧详情价格（详情区整体 OCR，取最大的金额）
        price = None
        det = A.ANCHORS["department"]["rois"]["detail"]
        h, w = self.s._frame.size  # type: ignore[union-attr]
        plines = self.s.read(force=True, roi=(det[0], det[1], det[2] + 0.06, det[3] + 0.15), scale=1.4)
        for ln in plines:
            v = parse_int(ln.text)
            if v and v > 100 and (price is None or v > price):
                price = v
        self.log(f"部门商品 {name} 参考单价={price}")
        if max_total and price and price * qty > max_total:
            self.log(f"超过预算 {max_total}，放弃购买", "warning")
            return "over_budget"
        # 换购类按钮是"兑换"，购买类是"购买"/"一键补齐"
        guard_legacy_submit("S07", "exchange", "department_exchange",
                            dry_run=bool(getattr(self.s, "dry_run", True)))
        got = False
        for word in ("兑换", "购买", "一键补齐"):
            if self.s.click_text(word, timeout=0.6):
                got = True
                break
        if not got:
            pt = A.ANCHORS["department"]["points"]["buy_button"]
            self.s.click_norm(*pt, tag="dept_buy(anchor)")
        time.sleep(1.3)
        # 可能弹出数量选择/仓库容量提示
        lines = self.s.read(force=True)
        if self.ocr.one(lines, "仓库") and self.ocr.one(lines, "不足"):
            self.log("仓库空间不足，无法购买", "error")
            return "warehouse_full"
        if self.ocr.one(lines, "数量") or self.ocr.one(lines, "确认"):
            if not self.s.click_text("确认", timeout=1.0):
                self.s.click_text("确定", timeout=1.0)
            time.sleep(1.0)
        self.dismiss_popup()
        return "bought"

    # ---------------------------------------------------------------- 领取总入口
    def claim_all(self) -> int:
        """扫描四个设施卡片，把"制造中/已完成"的设施点进去领取；返回领取次数.

        优先读总览卡片状态（空闲的直接跳过，省时间）；详情页出现「领取」就领，
        否则点「制造」进配方页再看主按钮是不是「领取」。
        """
        n = 0
        slots = self.scan_home_slots()
        if slots:
            self.log("总览槽位: " + ", ".join(
                f"{A.FACILITY_NAMES.get(s.facility, s.facility)}={s.state}"
                + (f"({s.seconds_left}s)" if s.seconds_left else "") for s in slots), "debug")
        targets = [s.facility for s in slots if s.state != "idle"] or []
        if not targets:
            targets = ["tech", "workbench", "pharmacy", "armory"]
        for fac in targets:
            if self.s.stopped.is_set():
                break
            try:
                self.last_claimed = False
                ok = self.open_facility(fac)
                if not ok:
                    if self.last_claimed:
                        n += 1
                        self.log(f"已领取 {A.FACILITY_NAMES.get(fac, fac)} 产物", "info")
                    continue
                kind, _ = self.action_kind()
                if kind == "claim":
                    if self.claim_from_production():
                        n += 1
                        self.log(f"已领取 {A.FACILITY_NAMES.get(fac, fac)} 产物", "info")
                else:
                    self.esc()
            except Exception as exc:  # noqa: BLE001
                self.log(f"领取 {fac} 异常: {exc}", "warning")
        # 领完回到总览，方便后续制造
        self.ensure_specops_home()
        return n

    # ================================================================ 交易行
    # 说明：交易行购买/出售**默认关闭**（GameFlows 各方法 allow=False 时直接返回
    # disabled）。坐标全部走 anchors["market"] 的待校准兜底点，命中优先用 OCR 文本
    # 中心；任何"读不到价格 / 总价对不上 / 确认后没成功提示"的不确定状态一律
    # 返回 failed 并落盘截图，绝不连点（交易行有直接金钱/手续费损失风险）。

    def _market_lines_in(self, roi: tuple[float, float, float, float],
                         scale: float = 1.0) -> list[TextLine]:
        """取落在归一化 ROI 内的 OCR 行.

        ``scale > 1`` 时直接对 ROI 做**局部放大识别**（价格/数量这类小字更稳，
        也更快）；返回坐标仍是原图像素坐标。
        """
        if scale and scale > 1.0:
            lines = self.s.read(force=True, roi=roi, scale=scale)
        else:
            lines = self.s.read(force=True)
        if self.s._frame is None:
            return []
        w, h = self.s._frame.size
        return [ln for ln in lines
                if roi[0] * w <= ln.center[0] <= roi[2] * w
                and roi[1] * h <= ln.center[1] <= roi[3] * h]

    def _market_click(self, pattern: str, roi: tuple[float, float, float, float],
                      tag: str, timeout: float = 0.0) -> bool:
        """只在指定 ROI 内找文本并点击其中心（避免点到同名 tab）。"""
        deadline = time.time() + timeout
        while True:
            cands = self._market_lines_in(roi)
            hit = self.ocr.one(cands, pattern) if cands else None
            if hit is not None and self.s._frame is not None:
                nx, ny = self.s._frame.ncenter(hit)
                self.s.click_norm(nx, ny, tag=tag)
                return True
            if time.time() >= deadline:
                return False
            time.sleep(0.4)

    def _market_tab_ready(self, tab: str) -> bool:
        """用页面内容标记判断是否已经在「购买 / 出售」tab."""
        lines = self.s.read(force=True)
        joined = " ".join(ln.text for ln in lines)
        if tab == "buy":
            # 实机交易行购买页有搜索框占位「请输入想要查找的商品」；搜索框已输入内容时
            # 占位文字会消失，此时靠左侧分类列 + 商品价格判断，否则会误判成没进购买页。
            if "购买记录" in joined or "出售记录" in joined:
                return False
            return any(k in joined for k in ("查找商品", "请输入", "商品列表", "单价", "总价",
                                             "最近购买", "平均单价", "收集品", "消耗品"))
        # 上架表单里也有「上架物品/使用售位」，但它没有顶栏 tab，不能当成出售页
        if "参考价格" in joined or "出售数量" in joined or "预期收入" in joined:
            return False
        return ("背包" in joined) or ("库存" in joined) or ("上架数量" in joined) \
            or ("等待上架" in joined) or ("我的挂单" in joined)

    # 出售页独有字样（购买页没有）；购买页独有字样（出售页没有）。
    # 2026-11-24 出售页改版后**出售页本身**就常显「参考价格 / 预期收入 / 当前在售
    # 最低价」，所以详情页/表单判据不能再拿来判页面类型，必须用下面这两组互斥词。
    def _market_page_kind(self) -> str:
        """交易行当前是哪一页：``sell_form`` / ``sell`` / ``buy`` / ``other``（只读 OCR + 像素，不点任何键）.

        为什么需要它（2026-11-24 17:12 实跑事故）：出售页改版后，干净的出售页上
        ``_market_sell_form_open()`` 与 ``_market_is_detail()`` **都为真**，于是
        ``_market_ensure('sell')`` 以为有残留浮层，先按 ESC——把真正的出售页退掉，
        落回交易行默认的「购买」页；接着 ``_market_tab_ready('sell')`` 又被购买页
        上的字样骗过返回 True，之后 6 分钟全部在**购买页**上按出售的格子坐标点击
        （最终停在「无菌敷料包 数量 1/10 平均单价 50,945」的购买卡片上）。

        2026-11-26 又加了 ``sell_form`` 这一档（此前 13 连败的根因）：点开物品后
        表单弹出，``SELL_PAGE_MARKS`` 一个都不在、``BUY_PAGE_MARKS`` 的「挂单数」
        却在表单右上角 → 判成 buy → 连点三次「出售」页签（全落在弹窗上）→
        ``wrong_page`` 放弃。现在**先判表单**，表单开着就直接当成出售侧，不再去
        点顶栏 tab。
        """
        try:
            lines = self.s.read(force=True)
        except Exception:  # noqa: BLE001
            return "other"
        # 第一优先级：上架表单（三锚点打分，见 sheet_signals）
        if sheet_open(lines, getattr(self.s, "_frame", None),
                      A.ANCHORS["market"]["rois"]):
            return "sell_form"
        joined = " ".join(ln.text for ln in lines)
        if any(k in joined for k in SELL_PAGE_MARKS):
            return "sell"
        if any(k in joined for k in BUY_PAGE_MARKS):
            return "buy"
        return "other"

    def _market_ensure(self, tab: str = "buy") -> bool:
        """确保当前在交易行的指定 tab（购买/出售）."""
        want = "sell" if tab in ("sell", "出售", "上架") else "buy"
        if not self.open_market():
            return False
        kind = self._market_page_kind()
        if kind == want:
            # 已经在目标页：**绝不再按 ESC**（旧逻辑会把出售页退掉）
            return True
        if kind == "sell_form" and want == "sell":
            # 表单开着 = 已经在出售侧，顶栏 tab 被弹窗挡着，再点也点不到
            return True
        if kind == "sell_form" and want == "buy":
            self.log("切购买页前先关掉残留的上架表单", "info")
            self._market_close_sheet()
        # 只有"认不出是哪一页"时才清残留浮层；已知在购买页/出售页就别动 ESC
        if kind == "other" and (self._market_sell_form_open() or self._market_is_detail()):
            self._market_close_sheet()
        if kind == "other" and self._market_tab_ready(want):
            return True
        label = "购买" if want == "buy" else "出售"
        roi = A.ANCHORS["market"]["rois"]["tabs"]
        pt = A.ANCHORS["market"]["points"]["buy_tab" if want == "buy" else "sell_tab"]
        for _ in range(3):
            if not self._market_click(label, roi, tag=f"market_tab={label}", timeout=0.6):
                self.s.click_norm(*pt, tag=f"market_tab={label}(anchor)")
            time.sleep(0.9)
            if self._market_page_kind() == want or self._market_tab_ready(want):
                return True
        if want == "sell" and self._market_page_kind() == "buy":
            # 点「出售」三次仍在购买页：别再继续，出售动作在购买页上等于乱点
            self.log("切不到出售页（仍停在购买页），已放弃本次交易行操作", "error")
        self.dump(f"market_tab_{want}_fail")
        return False

    def open_market(self) -> bool:
        """从大厅点顶栏「交易行」进入交易行；失败落盘截图."""
        for _ in range(8):
            scr = self.screen()
            if scr == "market":
                return True
            if scr == "lobby":
                if not self.nav.click_top_entry("交易行", on_lobby=True):
                    self.dump("open_market_entry_missing")
                    return False
                for _ in range(8):
                    time.sleep(0.7)
                    if self.screen() == "market":
                        return True
                # 坐标点完没进交易行（分辨率/UI 缩放变了会让固定坐标偏掉）：
                # 回到精确入口再点一次，这次按 OCR 定位。
                if self.screen() == "lobby" and self.nav.click_top_entry(
                        "交易行", on_lobby=True, force_ocr=True):
                    for _ in range(8):
                        time.sleep(0.7)
                        if self.screen() == "market":
                            return True
                self.dump("open_market_fail")
                return False
            if self.popup():
                self.dismiss_any_popup()
                continue
            if scr in ("production", "department", "warehouse", "specops_home"):
                self.esc()
                continue
            self.esc()
        self.dump("open_market_fail")
        return self.screen() == "market"

    # ---------------------------------------------------------------- 收益领取 / 卖前整理
    def claim_market_income(self) -> str:
        """领取交易行的成交收益（顶部「当前有N笔交易可领取」右侧小图标）.

        2026-11-18 实机标定：960x540 出售页顶部横幅「当前有1笔交易可领取」，
       右端小图标归一化中心 ≈ (0.477, 0.141)，见 anchors.market.points.income_claim。

        安全：
          * 只点这一个图标（收钱动作，不是买卖提交），不碰「上架数量 +」等按钮；
          * click_norm 受 session.dry_run 约束——干跑时只识别不点击；
          * 每日一次由调用方（automation）用日期状态文件控制，本方法不自行重复。

        Returns: "claimed" | "none"（无待领） | "not_market"（不在交易行）
        """
        if self.screen() != "market":
            return "not_market"
        lines = self.s.texts()
        joined = " ".join(lines)
        # OCR 会把「笔」读成「笔/比/条」，用宽松子串判定「交易可领取」
        hit = None
        for ln in lines:
            if "交易" in ln and "领取" in ln:
                hit = ln
                break
        if not hit and "可领取" not in joined:
            return "none"
        pt = A.ANCHORS["market"]["points"]["income_claim"]
        # 注意：session.texts() 返回 list[str]，hit 是字符串，不能再取 .text
        self.s.click_norm(*pt, tag=f"market_income_claim({hit if hit else '可领取'!r})")
        self.log(f"点击交易收益领取图标 {pt}（dry_run={bool(self.s.dry_run)}）", "info")
        time.sleep(1.2)
        # 领取后可能出现「可领取」消失或奖励弹窗；这里只关闭奖励弹窗，不做别的动作
        if self.popup() == "collect":
            self.dismiss_any_popup()
        return "claimed"

    def visit_warehouse_sort(self) -> bool:
        """卖前常驻动作：先进入仓库页触发游戏的「进入仓库自动整理」，再返回。

        游戏在进入仓库界面时会自动整理物品位置，使后续出售页网格里的物品
        落在稳定位置（避免上次上架/领取后物品位移导致模板定位漂移）。
        2026-11-18 实机验证：从大厅点「仓库」可进入 warehouse(11) 页。

        Returns: 是否成功进入过仓库页。
        """
        for _ in range(6):
            scr = self.screen()
            if scr == "warehouse":
                time.sleep(1.5)          # 停留，等自动整理完成
                self.log("已进入仓库页，触发自动整理", "info")
                return True
            if scr == "lobby":
                self.s.click_text("仓库", timeout=0.0)
                time.sleep(1.6)
                continue
            if self.popup():
                self.dismiss_any_popup()
                continue
            self.esc()
            time.sleep(0.7)
        self.log("卖前仓库整理：未能进入仓库页（非致命，继续出售）", "warning")
        return False

    def _market_sell_pending_visible(self) -> bool:
        """出售页左侧是否有「等待上架」槽位标题（实机新布局才有）."""
        roi = A.ANCHORS["market"]["rois"].get("sell_pending") or (0.03, 0.16, 0.55, 0.75)
        try:
            lines = self._market_lines_in(tuple(roi), scale=1.6)
        except Exception:  # noqa: BLE001
            return False
        return any("等待上架" in ln.text for ln in lines)

    def _market_grid_lines(self, tab: str = "buy") -> list[TextLine]:
        """商品格候选 OCR 行.

        购买页：整幅网格（grid ∪ list 并集），但**排除左上搜索框**区域 ——
        搜索框里刚输入的目标名也会被当成商品格，导致读价读错位置。
        出售页：只取右半屏的 ``sell_grid`` —— 左侧是「等待上架」列表，
        把它的物品名当候选会去点已挂单的条目。
        """
        try:
            lines = self.s.read(force=True)
        except Exception:  # noqa: BLE001
            return []
        if self.s._frame is None:
            return []
        w, h = self.s._frame.size
        rois = A.ANCHORS["market"]["rois"]
        if tab == "sell":
            g = rois.get("sell_grid") or rois.get("grid") or rois["list"]
            if self._market_sell_pending_visible():
                # 实机新布局：左侧是「等待上架」槽位（可能已有同名挂单），只扫右侧仓库。
                # 仓库格里的物品名是小字（1600x900 下全帧 OCR 会整行漏读），
                # 必须对网格 ROI 放大 2 倍再读，否则「有货却找不到」。
                try:
                    return self.s.read(force=True, roi=tuple(g), scale=2.0)
                except Exception:  # noqa: BLE001
                    return [ln for ln in lines
                            if g[0] <= ln.center[0] / w <= g[2]
                            and g[1] <= ln.center[1] / h <= g[3]]
            # 老布局（离线夹具/早期版本）：没有「等待上架」，背包列表**只在左侧**。
            # 这里不能取 grid ∪ list 的并集——右侧详情面板顶部也有同一个物品名，
            # 且它往往相似度更高（带完整空格），会被 pick_item 选中后点空（e2e 踩过）。
            lst = rois["list"]
            return [ln for ln in lines
                    if lst[0] <= ln.center[0] / w <= lst[2]
                    and lst[1] <= ln.center[1] / h <= lst[3]]
        g = rois.get("grid") or rois["list"]
        lst = rois["list"]
        x0, x1 = min(g[0], lst[0]), max(g[2], lst[2])
        y0, y1 = min(g[1], lst[1]), max(g[3], lst[3])
        sb = rois.get("search_box") or (0.02, 0.12, 0.20, 0.21)
        out: list[TextLine] = []
        for ln in lines:
            nx, ny = ln.center[0] / w, ln.center[1] / h
            if not (x0 <= nx <= x1 and y0 <= ny <= y1):
                continue
            # 只有落在 grid 左界以外的区域才需要挖搜索框——
            # 搜索框内刚输入的目标名（实机 x≈0.07）与第一条商品块（x≈0.25）
            # 在同一高度，按 y 一整条切会把商品块一起切掉（2026-11-18 实测）。
            if nx < g[0] and sb[0] <= nx <= sb[2] and sb[1] <= ny <= sb[3]:
                continue
            out.append(ln)
        return out

    def market_find_item(self, name: str, max_scroll: int = 8,
                         tab: str = "buy") -> TextLine | None:
        """在交易行物品列表里模糊查找目标物品（OCR + 滚轮），结构参考 find_department_item."""
        if not self._market_ensure(tab):
            return None
        rois = A.ANCHORS["market"]["rois"]
        # 实机商品是整幅网格（左右两列），用 list 会漏掉右半屏。
        # 出售页的网格在右半屏（左侧是「等待上架」列表），且没有搜索框——
        # 用购买页的 grid 会把左侧已挂单物品名当成候选，必须分开。
        if tab == "sell":
            roi = rois.get("sell_grid") or rois.get("grid") or rois["list"]
            if not self._market_sell_pending_visible():
                roi = rois["list"]   # 老布局：背包在左侧
        else:
            roi = rois.get("grid") or rois["list"]
        at = ((roi[0] + roi[2]) / 2.0, min(0.75, max(0.25, (roi[1] + roi[3]) / 2.0)))
        # 出售页没有搜索框，网格按容器分组、长名字还会被 UI 截断（弹药全变 “.300 Blac…”），
        # 大规模滚动既慢又没有收益：这里只回到顶部扫首屏，剩下的交给「逐格点开核对」。
        if tab == "sell":
            max_scroll = min(max_scroll, 3)
        # 购买页优先用搜索框过滤（默认列表只有热门+最近购买，绝大多数物品不在首屏）；
        # 出售页没有搜索框，直接滚网格。
        if tab != "sell":
            # 2026-12-02 定案：**只走搜索**，不再先翻「收藏」。
            # 收藏优先看着省事，实际把能力砍成了「只买收藏里那 9~12 样」：
            # 搜索一坏，收藏外的物品全买不到，而且收藏列表会被程序滚来滚去。
            # 现在搜索框用剪贴板粘贴（不走拼音、不带标点），可靠性由回读校验兜住。
            if self._market_search(name):
                hit = self._market_pick_item(name, self._market_grid_lines(tab))
                if hit is not None:
                    return hit
        # 先滚回列表顶部：上一次查找失败会把列表留在底部，否则视口上方的目标永远找不到
        for _ in range(6):
            self.s.scroll(4, at=at)
            time.sleep(0.12)
        for _ in range(max_scroll + 1):
            hit = self._market_pick_item(name, self._market_grid_lines(tab))
            if hit is not None:
                return hit
            self.s.scroll(-4, at=at)
            time.sleep(0.45)
        return None

    # ---------------------------------------------- 出售页：容器分类 + 逐格表单探测
    def _market_sell_form_title(self) -> str:
        """读「上架物品」表单顶部的完整物品名（点开格子后才有）."""
        roi = A.ANCHORS["market"]["rois"].get("sell_form_title")
        if not roi:
            return ""
        try:
            lines = self.s.read(force=True, roi=roi, scale=2.2)
        except Exception:  # noqa: BLE001
            return ""
        for ln in lines:
            t = ln.text.strip()
            k = _name_key(t)
            # 标题判据不能只看「字母数字长度」：纯中文名（精英防弹背心/战地医疗箱）
            # 旧实现 key 为空串被整行丢掉，表单名永远读不出来。改为归一化后
            # 至少有 4 个有效字符（汉字/字母/数字都算），并排除纯金额/纯数字行。
            if len(k) >= 4 and not k.isdigit():
                return t
        return ""

    def _market_sell_form_quick(self) -> bool:
        """轻量判定「上架物品」表单是否打开：只读数量/售位那一小块.

        逐格探测要跑几十次，每次全帧 OCR 太慢（实测一轮 5 分钟直接超时）。
        「出售数量 / 使用售位」是表单独有的词，列表页该区域没有文字，误判率低。
        """
        try:
            lines = self.s.read(force=True, roi=(0.55, 0.435, 0.88, 0.555), scale=1.8)
        except Exception:  # noqa: BLE001
            return False
        return any(("出售数量" in ln.text) or ("使用售位" in ln.text) for ln in lines)

    def _sell_cat_ys(self) -> list[float]:
        strip = A.ANCHORS["market"].get("sell_cat_strip") or {}
        if strip.get("ys"):
            return [float(v) for v in strip["ys"]]
        y0 = float(strip.get("y0", 0.157))
        dy = float(strip.get("dy", 0.030))
        return [y0 + dy * i for i in range(int(strip.get("n", 13)))]

    def _sell_cat_tooltip(self, y: float) -> str:
        """悬停容器图标，读它左侧弹出的容器名 tooltip（如「高级弹药箱 57/72」）."""
        strip = A.ANCHORS["market"].get("sell_cat_strip") or {}
        x = float(strip.get("x", 0.619))
        dx0, dy0, dx1, dy1 = strip.get("tooltip") or (0.52, -0.01, 0.625, 0.075)
        try:
            # 悬停前必须确保拿到窗口句柄：没有句柄就不会真正移动鼠标，
            # tooltip 也不会弹出（实机踩过：13 个容器全读空、1.6s 直接失败）。
            if not self.s.ensure_window():
                return ""
            sx, sy = self.s.win.client_to_screen(x, y)
            winio.move_human(sx, sy)
            time.sleep(1.0)
            lines = self.s.read(force=True,
                                roi=(dx0, max(0.0, y + dy0), dx1, min(1.0, y + dy1)),
                                scale=2.0)
        except Exception:  # noqa: BLE001
            return ""
        return " ".join(ln.text for ln in lines)

    def market_switch_sell_container(self, idx: int) -> bool:
        """切到出售页网格左侧第 ``idx`` 个容器（0 起，顺序同 ``_sell_cat_ys``）."""
        ys = self._sell_cat_ys()
        if not (0 <= idx < len(ys)):
            return False
        if not (self._market_tabs_visible() or self.screen() == "market"):
            return False
        strip = A.ANCHORS["market"].get("sell_cat_strip") or {}
        self.s.click_norm(float(strip.get("x", 0.619)), float(ys[idx]),
                          tag=f"market_sell_cat_{idx}")
        time.sleep(1.4)
        self.s.invalidate()
        return True

    def market_open_container(self, keyword: str, tries: int = 1) -> bool:
        """按**容器名**切到指定容器（悬停读 tooltip 认名字，再点它）.

        为什么不能按固定下标点（2026-11-18 实机踩了 20 分钟）：图标列内容随背包/
        箱子变化，同一 y 昨天是「高级弹药箱」今天可能是「高级医药箱」，而且悬停
        tooltip 会滞后一拍。所以必须「悬停 → 读名字 → 命中才点」。
        """
        # 容器名用「子串包含」而非 _name_exact 精确比对：tooltip 常带占用数
        # （如「高级弹药箱 57/72」「弹药箱 8/72」），要求「弹药箱」命中任一，
        # 精确/前缀比对会被后缀拖累。_name_key 现已支持中文，但这里语义仍不同，
        # 保持子串包含更贴合容器 tooltip 的实际形态。
        want = str(keyword or "").replace(" ", "")
        if not want:
            return False
        for _ in range(max(1, tries)):
            for idx, y in enumerate(self._sell_cat_ys()):
                name = self._sell_cat_tooltip(y)
                if not name:
                    continue
                if want in str(name).replace(" ", ""):
                    self.log(f"容器命中：{name}（第 {idx} 个）")
                    self.s.click_norm(float(A.ANCHORS["market"]["sell_cat_strip"]["x"]), y,
                                      tag=f"market_sell_container={name[:12]}")
                    time.sleep(1.6)
                    self.s.invalidate()
                    return True
        return False

    def market_find_item_by_form(self, name: str, rows: int = 6) -> bool:
        """逐格点开「上架物品」表单、读完整名称来定位物品；命中时**表单已打开**.

        为什么必须这样（2026-11-18 实机）：出售页网格里弹药名被 UI 截断成
        ``.300 Blac…``，TTV / TAC-TX / TIV 截断后完全一样，按标签模糊匹配会点错
        型号——卖错型号等于直接亏钱。所以标签匹配失败时改走这里，只有表单标题
        与目标名归一化后**同型号**才返回 True，其余一律 ESC 关掉继续找。

        找不到会保证回到列表页（不残留表单），且**不做多余 ESC**（列表页再按 ESC
        会把交易行整个退掉，实机踩过）。
        """
        grid = A.ANCHORS["market"].get("sell_cell_grid") or {}
        if not grid:
            return False
        if self._market_page_kind() == "buy":
            # 出售页的格点几何（x0≈0.66 右半屏）在购买页上正好落在价格柱状图与
            # 商品卡（数量 n/m + 平均单价 + 绿色价格按钮）上——继续点就是拿钱冒险。
            self.log("拒绝逐格探测：当前在交易行「购买」页，不是出售页", "error")
            self.dump("market_sell_on_buy_page")
            return False
        x0, y0 = float(grid["x0"]), float(grid["y0"])
        cw, ch = float(grid["cw"]), float(grid["ch"])
        cols = int(grid.get("cols", 8))
        rows = min(int(rows), int(grid.get("rows", 8)))
        # 先滚到顶部：上一次查找可能把列表留在底部，首屏几何就对不上了。
        at = (0.80, 0.50)
        for _ in range(6):
            self.s.scroll(4, at=at)
            time.sleep(0.1)
        miss = 0
        for r in range(rows):
            for c in range(cols):
                nx, ny = x0 + cw * c, y0 + ch * r
                self.s.click_norm(nx, ny, tag=f"market_sell_cell_{r}_{c}")
                time.sleep(0.5)
                # 轻量判据：只读表单里「出售数量/使用售位」那一小块，比全帧 OCR 快 3 倍
                if not self._market_sell_form_quick():
                    miss += 1
                    # 点空（空格子/间隙）：不要 ESC，否则会把交易行退掉
                    if miss >= cols * 2:
                        self.log("逐格探测连续点空，判为已离开交易行，停止", "warning")
                        return False
                    continue
                miss = 0
                title = self._market_sell_form_title()
                if title:
                    self.log(f"格子探测 r{r}c{c} → {title}")
                if _name_exact(title, name):
                    self.log(f"逐格核对命中：{title}（{r} 行 {c} 列）")
                    return True
                self.esc(times=1, wait=0.55)
                # 表单没关掉就再按一次；仍开着说明界面异常，直接放弃（避免 ESC 把交易行退掉）
                if self._market_sell_form_quick():
                    self.esc(times=1, wait=0.55)
                    if self._market_sell_form_quick():
                        self.log("逐格探测时表单关不掉，停止探测", "warning")
                        return False
        return False

    @staticmethod
    def _market_pick_item(name: str, lines: list[TextLine],
                          threshold: float = 0.55) -> TextLine | None:
        """在候选里挑商品格：先过严格名字判据，再取相似度最高、同档**最左**.

        右侧详情面板顶部也会写物品名（实机/离线夹具都一样），只按相似度取
        会点到详情标题、点空（e2e 步骤 13 就是因此 hit=None）。
        """
        cands = [(_ratio(name, ln.text), ln) for ln in lines
                 if _market_card_ok(name, ln.text)]
        cands = [(r, ln) for r, ln in cands if r >= threshold]
        if not cands:
            return None
        rmax = max(r for r, _ in cands)
        near = [ln for r, ln in cands if r >= rmax - 0.05]
        return min(near, key=lambda ln: ln.center[0])

    # 搜索框占位文字：回读到这些说明框是空的（不是"输不进去"）
    _SEARCH_PLACEHOLDER = ("搜索", "输入", "关键字", "物品名", "名称", "物品")

    # 左侧大类栏（收藏/枪械/装备/…）的读取范围：只框侧边栏，
    # 不能全屏找「收藏」——卡片悬停提示里也有「收藏/取消收藏」两个字（01:40 踩过）。
    _SIDEBAR_ROI = (0.03, 0.165, 0.21, 0.52)

    def _market_open_category(self, text: str) -> bool:
        """按文字精确匹配点左侧大类；点到才算 True."""
        try:
            lines = self.s.read(force=True, roi=self._SIDEBAR_ROI, scale=1.8)
        except Exception:  # noqa: BLE001
            return False
        hit = next((ln for ln in lines if ln.text.strip() == text), None)
        if hit is None or self.s._frame is None:
            return False
        nx, ny = self.s._frame.ncenter(hit)
        self.s.click_norm(nx, ny, tag=f"market_cat={text}")
        time.sleep(0.9)
        return True

    def _market_search(self, name: str) -> bool:
        """在左上搜索框输入物品名并回车过滤列表（粘贴优先 + 逐字兜底 + 回读校验）.

        2026-11-30 00:56 实机事故：框里残留「可编程处理器」，新名字只进了首字
        「清」，变成「可编程处理器清」→ 列表空 → 报 not_found 说"交易行没有该物品"。
        根因两条，都不是"打字打错"：

        1. 「×」在搜索框**没聚焦时不显示**，旧代码先点 × 那一下是空点，清空没生效；
        2. Unicode 逐字直输 15ms/字太快，框只吃到第一个字（后面 6 个丢了）。

        现在的口径（2026-12-02 重新定过）：
          * 清空只走「点框 → Ctrl+A/Delete → 点 ×」，每步回读；Delete 的扩展位
            已在 winio 修好，不会再变成小键盘句点（那是「.低级燃料」的真因）；
          * 写名字只走剪贴板粘贴，**不再用拼音/ASCII 激活键**；
          * 写完回读比对，不一致就重来一次；两次都不对就**不搜**——硬搜只会得到
            一个笼统的 not_found，把真因盖掉。
        """
        try:
            # ① 先把列表拉起来。2026-12-02 06:42 实机：刚进购买页时列表是空的，
            #    此时往搜索框打字**必然**得到「没有找到匹配的商品」——不是物品不存在，
            #    是列表/索引还没加载。点一下左侧「弹药」把列表拉起来，同样的关键字
            #    立刻命中（低级燃料 13,412）。这也是「收藏里有的能买、收藏外的买不到」
            #    的最大一块原因。
            self._market_warm_list()
            got = ""
            for attempt in (1, 2):
                if not self._market_search_clear():
                    self.log("搜索框清不干净（可能已不在购买页），本轮不走搜索", "warning")
                    return False
                got = self._market_search_type(name)
                if not got or self._search_text_ok(got, name):
                    break
                self.log(f"搜索框内容不符（第 {attempt} 次：读到「{got}」，"
                         f"要「{name}」），清空重来", "warning")
            else:
                self.log(f"搜索框输入失败：框里是「{got}」，期望「{name}」"
                         f"（不再硬搜，避免误报 not_found）", "warning")
                return False
            # ② 输入过程中被键位带走（退格=返回）就别硬按回车，交给调用方滚列表兜底
            if self._market_left_buy():
                self.log("输入过程中离开了购买页 → 退回购买页，本轮走滚动查找", "warning")
                self._market_ensure("buy")
                return False
            self.s.press("enter")
            time.sleep(1.4)
            if self._market_search_no_result():
                # 列表没加载完/索引滞后时再补一次：点分类拉起列表 → 重输 → 回车。
                # 2026-12-02 01:05 实测有效（低级燃料冷启动搜不到，点「弹药」后立刻命中）。
                self.log("搜索结果为空 → 点分类拉起列表后重搜一次", "warning")
                try:
                    self._market_open_category("弹药")
                    time.sleep(1.8)
                except Exception:  # noqa: BLE001
                    pass
                if self._market_left_buy():
                    self._market_ensure("buy")
                    return False
                if self._market_search_clear():
                    self._market_search_type(name)
                    self.s.press("enter")
                    time.sleep(1.4)
            return True
        except Exception as exc:  # noqa: BLE001 - 搜索失败退回滚动查找
            self.log(f"交易行搜索失败: {exc!r}", "warning")
            return False

    def _market_on_buy_page(self) -> bool:
        """当前是否还在购买页（输入过程被键位带走时判 False）."""
        try:
            return self._market_page_kind() == "buy"
        except Exception:  # noqa: BLE001
            return False

    def _market_left_buy(self) -> bool:
        """是否**明确**离开了购买页（落到出售侧才算，认不出不算）.

        2026-12-02 实机：搜索命中后列表只剩一张卡片，屏幕上不再有
        ``BUY_PAGE_MARKS`` 那些字样 → ``_market_page_kind()`` 返回 ``other`` →
        旧判据当成「离开了购买页」，于是刚搜到的东西又被扔掉、白滚一遍列表
        （低级燃料 59s、高精数显卡尺 68s）。这里只把出售侧当成离开。
        """
        try:
            return self._market_page_kind() in ("sell", "sell_form")
        except Exception:  # noqa: BLE001
            return False

    def _market_warm_list(self, force: bool = False) -> bool:
        """把购买页的列表先拉起来：列表还是空态就点一个分类.

        交易行的商品列表**只有在选中某个大类之后才会渲染**；刚进页面那几秒是
        「没有找到匹配的商品」，此时搜索框打字永远搜不到东西。点一次分类即可。
        """
        if not force and not self._market_search_no_result():
            return True
        for cat in ("弹药", "消耗品", "收集品", "装备"):
            try:
                if not self._market_open_category(cat):
                    continue
                time.sleep(1.8)
                if not self._market_search_no_result():
                    self.log(f"列表为空 → 点分类「{cat}」拉起列表", "info")
                    return True
            except Exception:  # noqa: BLE001
                continue
        return False

    def _market_search_clear(self) -> bool:
        """清空搜索框并回读确认；返回是否确认清空（失败就别搜）.

        **不再按退格兜底**：这个游戏的 Backspace 在输入框没聚焦时等于「返回」，
        实机（2026-12-02 06:43）把页面从交易行直接带回特勤处总览，之后所有点击
        全部落空 —— 表现就是「收藏栏以外的东西再也买不到」。清空只允许用
        点框 → Ctrl+A/Delete → 点「×」，每一步都回读校验。
        """
        pt = A.ANCHORS["market"]["points"].get("search") or (0.125, 0.163)
        # 先点框：既聚焦（× 才会显示），也把光标放进输入框
        self.s.click_norm(*pt, tag="market_search_box")
        time.sleep(0.3)
        try:
            self.s.clear_input()          # Ctrl+A + Delete
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.2)
        if not self._market_search_text():
            return True
        # 框里有内容 ⇒ × 已显示，点它（这是唯一安全的清空手段）
        self.s.click_norm(0.193, 0.169, tag="market_search_clear")
        time.sleep(0.35)
        left = self._market_search_text()
        if not left:
            return True
        if self._market_left_buy():
            return False
        # 再给一次「点框 + 全选删除」的机会，仍然不清就明确放弃（绝不退格）
        self.s.click_norm(*pt, tag="market_search_box")
        time.sleep(0.25)
        try:
            self.s.clear_input()
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.25)
        left = self._market_search_text()
        if left:
            self.log(f"搜索框清空不彻底，残留「{left}」→ 本轮不搜索", "warning")
            return False
        return True

    def _market_search_type(self, name: str) -> str:
        """把名字写进搜索框：**剪贴板粘贴**为主，粘不成才放慢直输.

        2026-12-02 07:0x 实机定案（截图取证）。搜索框里长期多一个前导「.」，
        根因不在输入法，而在 ``winio._key_input`` 发 Delete 时没带
        ``KEYEVENTF_EXTENDEDKEY``：VK_DELETE 的扫描码 0x53 被系统当成小键盘
        「.」，于是「Ctrl+A 全选 → Delete」实际是**用一个句点替换掉选中内容**，
        再粘贴就成「.低级燃料」→ 搜不到 → 看起来像「收藏夹以外都买不了」。

        所以这里：
          * 只用剪贴板粘贴（整体一次成型，不经输入法拼音）；
          * 删掉旧兜底里的 ``type_ascii("a")`` 激活键和退格/Delete——它们既会把
            输入法拖进拼音草稿，也是脏字符来源；
          * 粘贴两轮都读不对，才退回 Unicode 直输（90ms/字，仍不回读通过就放弃）。

        返回写完后的回读内容；读不到给 ""（调用方按"无法校验"处理，不当作失败）。
        """
        pt = A.ANCHORS["market"]["points"].get("search") or (0.125, 0.163)
        for attempt in (1, 2):
            if not self._market_search_clear():
                self.log("搜索框清不干净，本轮不写名字", "warning")
                return ""
            self.s.click_norm(*pt, tag="market_search_box")
            time.sleep(0.25)
            self.s.paste_text(name)
            time.sleep(0.4)
            got = self._market_search_text()
            if not got:
                # 读不到：可能是 OCR 抖动，也可能是没粘进去 → 再试一轮粘贴
                continue
            if self._search_text_ok(got, name):
                return got
            self.log(f"粘贴后内容不符（读到「{got}」，要「{name}」）", "warning")
        # 兜底：干净直输（不放 ASCII 激活键、不按 Delete/退格）
        if not self._market_search_clear():
            return ""
        self.s.click_norm(*pt, tag="market_search_box")
        time.sleep(0.25)
        # 放慢到 90ms/字：15ms 连发实测只进第一个字（00:56 事故）
        self.s.type_unicode(name, delay=0.09)
        time.sleep(0.4)
        return self._market_search_text()

    def _market_search_no_result(self) -> bool:
        """搜索结果区是否写着「没有找到匹配的商品」（纯读，不点任何键）.

        交易行列表空态与"搜不到"是同一句话，所以这个判据只用来决定「要不要补一次
        点分类重搜」，不用来判定物品是否存在——存在与否由列表里有没有卡片决定。
        """
        try:
            lines = self.s.read(force=True)
        except Exception:  # noqa: BLE001
            return False
        return any("没有找到匹配的商品" in ln.text for ln in lines)

    def _market_search_text(self) -> str:
        """读搜索框当前文本（回读校验用）；空框、只有占位文字都返回 ""."""
        roi = (A.ANCHORS["market"]["rois"].get("search_box")
               or (0.02, 0.12, 0.2, 0.21))
        try:
            lines = self.s.read(force=True, roi=roi, scale=2.2)
        except Exception:  # noqa: BLE001
            return ""
        txt = "".join(ln.text for ln in lines).strip()
        # 空框会显示占位文案（"请输入您想要查找的商品"/"搜索物品"之类）：
        # 只按整串判定，避免把真品名里的「物品」「名称」误删（例如「物品箱」）。
        # 2026-12-02 实机：OCR 把占位读成「请输入想要查找的商品」（少一个「您」），
        # 旧的白名单只认「搜索…」开头，于是把占位当成框内内容，
        # 「清空」被误判成清不干净 → 整轮不搜索。
        if not txt:
            return ""
        if txt.startswith(("搜索", "请输入")) or "想要查找" in txt:
            return ""
        if txt in self._SEARCH_PLACEHOLDER:
            return ""
        return txt

    @staticmethod
    def _search_text_ok(got: str, want: str) -> bool:
        """框里的内容算不算"输对了"（容忍 OCR 掉字/多字，但不容忍前导脏字符）.

        归一化（``_name_key``）会丢掉点/句号/顿号，所以「.低级燃料」归一化后和
        「低级燃料」完全一样，旧判据 ``w in g`` 直接放行——这就是带句点的搜索框
        一路搜到 not_found、却没有任何告警的原因。这里先用**原始字符串**卡首字符：
        名字的第一个字符必须是字母/数字/汉字。
        """
        raw = str(got or "").strip()
        if not raw:
            return False
        w_raw = str(want or "").strip()

        def _clean_head(ch: str) -> bool:
            return ch.isalnum() or "\u4e00" <= ch <= "\u9fff"

        # 目标名本身以字母/数字/汉字开头时，框里也必须如此；
        # 目标名自己就带前导点（如 .300 BLK TTV）则跳过这条规则。
        if w_raw and _clean_head(w_raw[0]) and not _clean_head(raw[0]):
            return False
        g, w = _name_key(got), _name_key(want)
        if not w:
            return bool(g)
        if not g:
            return False
        if g == w or w in g:
            # w in g：允许 OCR 把后缀读成「（绑定）」之类
            return True
        return _ratio(g, w) >= 0.8

    def _market_unit_price(self) -> int | None:
        """读右侧详情里的单价（优先「单价/价格」行，其次取 ROI 内最大金额）."""
        roi = A.ANCHORS["market"]["rois"]["price"]
        lines = self._market_lines_in(roi)
        for i, ln in enumerate(lines):
            if "单价" in ln.text or "价格" in ln.text:
                v = _parse_money(ln.text)
                if v and v > 0:
                    return v
                for other in lines[i + 1:i + 3]:
                    v = _parse_money(other.text)
                    if v and v > 0:
                        return v
        best: int | None = None
        for ln in lines:
            v = _parse_money(ln.text)
            if v and v > 100 and (best is None or v > best):
                best = v
        return best

    def _market_bar_total(self, roi: tuple | None = None,
                          expected: int | None = None) -> int | None:
        """读右下绿色购买条上的总价（跳过二次确认账号的唯一金额判据）.

        实机（2026-11-18）：同一帧的 '8,400' 在 scale=2.0 会被读成 '8,480'，
        在 scale=1.2/2.4 才是 '8,400'；'4,200' 在 1.6 又会被读成 '4,208'。
        单尺度不可靠 → **多缩放投票**：至少两个尺度给出同一个数才采信，
        否则返回 None（调用方按「金额不可读」中止，宁可不买）。

        ``expected`` 给出预期总价时启用「宽区复核」：默认区域在部分布局下只框到
        数字右半截（2026-11-20：394,808 读成 808 / 读不到），此时用更宽的区域再读，
        **只有读出的数恰好等于预期才采信**，判据不变严格程度不变。
        ``roi`` 可显式覆盖默认区域。
        """

        def _read_at(box: tuple) -> int | None:
            votes: dict[int, int] = {}
            for scale in (1.2, 2.0, 2.4):
                # 同一个框在低缩放下会把总价拆成两行：实测 2.4 读到 ['1', '6,309']，
                # 原来"取第一行就 break"，'1' 把真值挤掉，投票变成 {6309:1, 1:1}，
                # 判"不稳定"→ 整笔买入中止（2026-11-28 纯净水 6,309 卡死两轮）。
                # 这个框里只会有总价和它的碎片，金额最大的那个才是总价；
                # 万一混进更大的数，结果只会"读大"，与预期不符时仍不提交，方向安全。
                vals: list[int] = []
                for ln in self.s.read(force=True, roi=box, scale=scale):
                    v = _parse_money(ln.text)
                    if v and v > 0:
                        vals.append(v)
                if vals:
                    votes[max(vals)] = votes.get(max(vals), 0) + 1
            if not votes:
                return None
            best_val, best_n = max(votes.items(), key=lambda kv: (kv[1], kv[0]))
            if best_n >= 2 or len(votes) == 1:
                return best_val
            self.log(f"买条总价读不稳定（{votes}），按不可读处理", "warning")
            return None

        try:
            box = roi or A.ANCHORS["market"]["rois"].get("buy_bar") or (0.74, 0.815, 0.91, 0.895)
            primary = _read_at(tuple(box))
            if expected is None or primary == expected:
                return primary
            if roi is None:
                wide = _read_at((0.58, 0.800, 0.96, 0.905))
                self.log(f"买条总价默认区={primary} 宽区={wide} 预期={expected}", "debug")
                if wide == expected:
                    return wide
            return primary
        except Exception:  # noqa: BLE001
            return None

    def _market_read_qty(self) -> tuple[int | None, int | None]:
        """读详情里的「数量 N/M」，返回 (当前, 上限)；读不到返回 (None, None)."""
        try:
            roi = A.ANCHORS["market"]["rois"]["qty"]
            cands = self._market_lines_in(roi)
        except Exception:  # noqa: BLE001
            return None, None
        for ln in cands:
            m = re.search(r"(\d+)\s*/\s*(\d+)", ln.text)
            if m:
                cur, mx = int(m.group(1)), int(m.group(2))
                if mx > 0:
                    return cur, mx
        for ln in cands:
            if "数量" in ln.text or "教量" in ln.text:
                nums = re.findall(r"\d+", ln.text)
                if nums:
                    return int(nums[0]), None
        return None, None

    def _market_set_qty(self, qty: int) -> int | None:
        """把详情数量调到恰好 ``qty``，**每步读回**，返回最终读到的数量.

        实机教训（2026-11-18）：盲点「+」不读回，数量会被点到 23（真实扣币）。
        因此：超过界面上限直接放弃调整（返回当前值，让调用方判定不一致并中止），
        连续点不动也停下，绝不硬点。
        """
        qty = max(1, int(qty))
        cur, mx = self._market_read_qty()
        if cur is None:
            # 读不到数量：按锚点盲点，调用方仍有「买条总价」兜底核对
            if qty > 1:
                pt = self._market_qty_plus_point() or A.ANCHORS["market"]["points"]["qty_plus"]
                for _ in range(qty - 1):
                    self.s.click_norm(*pt, tag="market_qty_plus", jitter=0)
                    time.sleep(0.3)
            return None
        if cur == qty:
            return cur
        if mx is not None and qty > mx:
            self.log(f"数量 {qty} 超过界面单次上限 {mx}，不做调整", "warning")
            return cur
        minus = A.ANCHORS["market"]["points"]["qty_minus"]
        plus = A.ANCHORS["market"]["points"]["qty_plus"]
        for _ in range(20):
            if cur == qty:
                break
            if cur > qty:
                self.s.click_norm(*minus, tag="market_qty_minus", jitter=0)
            else:
                pt = self._market_qty_plus_point() or plus
                self.s.click_norm(*pt, tag="market_qty_plus", jitter=0)
            time.sleep(0.28)
            new_cur, new_mx = self._market_read_qty()
            if new_cur is None:
                break
            if new_mx is not None:
                mx = new_mx
            if new_cur == cur:      # 点不动（已到端点/点击没生效），停止
                break
            cur = new_cur
        return cur

    def _market_dialog_open(self) -> bool:
        """当前是否有购买/出售确认弹窗（只看按钮行的确认/取消文字）。"""
        try:
            roi = A.ANCHORS["market"]["rois"]["confirm_buttons"]
            lines = self._market_lines_in(roi)
        except Exception:  # noqa: BLE001
            return False
        return bool(self.ocr.one(lines, r"确认|确定|取消"))

    def _market_commit_buy(self, expected_total: int | None = None) -> str:
        """**真实提交**购买：点右下绿色购买条，必要时补点「确认」.

        实机（2026-11-18 实测）：该账号已开启「跳过购买确认」，点绿色购买条即成交，
        不会再弹确认框；因此**这一步就是扣币动作**，必须由 SubmitGate 授权后调用。
        弹窗路径下若弹窗总价与 ``expected_total`` 不一致，直接取消，绝不确认。
        Returns: "committed" | "dialog_confirmed" | "aborted_total_mismatch"
        """
        act_roi = A.ANCHORS["market"]["rois"]["detail_action"]
        if not self._market_click(r"^购买", act_roi, "market_buy_button", timeout=0.8):
            self.s.click_norm(*A.ANCHORS["market"]["points"]["buy_button"],
                              tag="market_buy_button(anchor)")
        time.sleep(0.8)
        if not self._market_dialog_open() and not self.s.wait_for("确认|确定", timeout=1.2):
            return "committed"
        if expected_total:
            popup_total = self._market_popup_total(self.s.read(force=True))
            if popup_total is not None and int(popup_total) != int(expected_total):
                self.log(f"确认弹窗总价 {popup_total} != 预期 {expected_total}，取消", "warning")
                self._market_cancel_confirm()
                return "aborted_total_mismatch"
        btn_roi = A.ANCHORS["market"]["rois"]["confirm_buttons"]
        if not self._market_click(r"^确认$", btn_roi, "market_confirm_ok", timeout=1.0):
            if not self._market_click(r"^确定$", btn_roi, "market_confirm_ok", timeout=1.0):
                self.s.click_norm(*A.ANCHORS["market"]["points"]["confirm"],
                                  tag="market_confirm_ok(anchor)")
        return "dialog_confirmed"

    def _market_popup_total(self, lines: list[TextLine]) -> int | None:
        """读购买确认弹窗里的总价（优先「总价/合计」行，其次取弹窗内最大金额）."""
        if self.s._frame is None:
            return None
        roi = A.ANCHORS["market"]["rois"]["confirm_popup"]
        w, h = self.s._frame.size
        inside = [ln for ln in lines
                  if roi[0] * w <= ln.center[0] <= roi[2] * w
                  and roi[1] * h <= ln.center[1] <= roi[3] * h]
        for ln in inside:
            if "总价" in ln.text or "合计" in ln.text:
                v = _parse_money(ln.text)
                if v and v > 0:
                    return v
        best: int | None = None
        for ln in inside:
            v = _parse_money(ln.text)
            if v and v > 100 and (best is None or v > best):
                best = v
        return best

    def _market_price_now(self) -> tuple[int | None, str]:
        """读价格输入框**当前值**，返回 ``(解析后的整数, 原始文本)``.

        原始文本用于识别「.69xx」这类带前导点的非法输入：``_parse_money`` 会把
        ``.6947`` 当小数解析成 0，只看整数会误判为「读不到」，看不到真实原因。
        """
        rois = A.ANCHORS["market"]["rois"]
        for roi in (rois.get("price_input"), (0.60, 0.29, 0.95, 0.38)):
            if not roi:
                continue
            for ln in self._market_lines_in(tuple(roi)):
                t = ln.text.strip()
                if not _AMOUNT_LINE_RE.fullmatch(t):
                    continue
                v = _parse_money(t)
                if v and v > 0:
                    return v, t
        return None, ""

    def _market_read_price_input(self) -> int | None:
        """读出售价格输入框里已输入的金额（用于回读校验）.

        两个 ROI 都试：实机 1600x900 在 ``price_input``，旧版/离线夹具的输入框
        更高（大约 y 0.30~0.37），只认实机 ROI 会读成 None 直接失败。
        """
        return self._market_price_now()[0]

    def _market_qty_plus_point(self) -> tuple[float, float] | None:
        """找数量「+」按钮的 OCR 中心（识别不到时调用方用锚点兜底）."""
        roi = A.ANCHORS["market"]["rois"]["qty"]
        for ln in self._market_lines_in(roi):
            if ln.text.strip() in ("+", "＋", "十"):
                if self.s._frame is not None:
                    return self.s._frame.ncenter(ln)
        return None

    def _market_cancel_confirm(self) -> None:
        """点购买确认弹窗的「取消」（只点按钮行，避开标题）。"""
        roi = A.ANCHORS["market"]["rois"]["confirm_buttons"]
        if not self._market_click(r"^取消$", roi, "market_cancel", timeout=0.8):
            self.s.click_norm(*A.ANCHORS["market"]["points"]["cancel"],
                              tag="market_cancel(anchor)")

    def type_text_ascii(self, text: str) -> bool:
        """交易行价格输入：只支持数字/字母（用 ctypes 发 VK，不涉及中文/IME）.

        干跑时只记录不发送；非法字符直接拒绝。
        """
        text = "" if text is None else str(text)
        if not text:
            return False
        if any((not ch.isascii()) or (not ch.isalnum()) for ch in text):
            self.log(f"type_text_ascii 只支持数字/字母，拒绝输入 {text!r}", "warning")
            return False
        if self.s.dry_run:
            self.log(f"[干跑] 将输入 {text!r}（不发送按键）", "debug")
            return True
        return self.s.type_ascii(text)

    def _type_price(self, price: int) -> str | None:
        """把价格敲进输入框，返回**实际发出的数字串**；失败返回 ``None``.

        只发纯数字：``.6947`` / ``6,947`` / ``6947.0`` 一律先清洗成 ``6947``。
        清洗后不是合法价格（空、有前导零、超长）→ 直接拒绝，绝不按键。
        这是 227 事故的第一道防线。
        """
        raw = sanitize_price(price)
        if not is_clean_price(raw):
            self.log(f"价格 {price!r} 清洗后为 {raw!r}，不是合法整数金额，拒绝输入",
                     "error")
            return None
        if not self.type_text_ascii(raw):
            return None
        return raw

    def market_buy(self, name: str, qty: int = 1, *, max_unit_price: int = 0,
                   max_total: int = 0, allow: bool = False) -> str:
        """交易行购买一个物品.

        Returns: bought / not_found / failed / disabled / over_budget
        安全阀：``max_unit_price`` 单价上限、``max_total`` 总价上限、确认弹窗总价
        二次核对；任何不确定状态返回 failed 并截图，绝不连点。
        """
        if not allow:
            self.log("交易行购买未开启（safety.allow_market_buy=false），已跳过", "warning")
            return "disabled"
        qty = max(1, int(qty))
        if not self._market_ensure("buy"):
            self.dump("market_buy_nav_fail")
            return "failed"
        baseline = self._market_records_snapshot()
        # 买入前游戏币余额 M0（用于与交易记录并列核验；读不到不影响主流程）
        m0_info = self.market_read_balance()
        m0 = m0_info.get("game_coin")
        hit = self.market_find_item(name, tab="buy")
        if hit is None:
            self.dump(f"market_buy_not_found_{name}")
            return "not_found"
        assert self.s._frame is not None
        nx, ny = self.s._frame.ncenter(hit)
        self.s.click_norm(nx, ny, tag=f"market_item={hit.text!r}")
        time.sleep(0.9)
        price = self._market_unit_price()
        self.log(f"交易行 {name} 详情单价={price}，计划数量={qty}")
        if price is None or price <= 0:
            self.dump(f"market_buy_price_unknown_{name}")
            return "failed"
        if max_unit_price and price > max_unit_price:
            self.log(f"单价 {price} 超过上限 {max_unit_price}，中止购买", "warning")
            return "over_budget"
        total = price * qty
        if max_total and total > max_total:
            self.log(f"总价 {total} 超过上限 {max_total}，中止购买", "warning")
            return "over_budget"
        # 数量：**读回校验**（2026-11-18 实机教训：盲点「+」把数量点到 23，真实扣币）
        got_qty = self._market_set_qty(qty)
        if got_qty is not None and int(got_qty) != qty:
            self.dump(f"market_buy_qty_mismatch_{name}_{got_qty}")
            self.log(f"数量调整失败：要 {qty} 实际 {got_qty}，中止购买", "warning")
            return "failed"
        bar_total = self._market_bar_total(expected=total)
        if bar_total is not None and bar_total != total:
            self.log(f"买条总价 {bar_total} 与预期 {total} 不一致，中止购买", "warning")
            self.dump(f"market_buy_bar_mismatch_{bar_total}_{total}")
            return "failed"
        guard_legacy_submit("S01", "buy", "market_buy",
                            dry_run=bool(getattr(self.s, "dry_run", True)))
        mode = self._market_commit_buy(expected_total=total)
        if mode == "aborted_total_mismatch":
            self.dump(f"market_buy_total_mismatch_{name}")
            return "failed"
        self.log(f"交易行提交购买（{mode}）: {name} x{qty} @ {price}", "info")
        # 游戏实机（2026-11-18）在买入成功后**不弹「购买成功」提示**，
        # 只写入「交易记录 → 购买记录」。因此先等短暂提示，再用交易记录核验，
        # 避免把已成交的真实买入误判为 failed 而导致重复下单。
        ok = self.s.wait_for("购买成功", timeout=2.0) is not None
        if not ok:
            ok = self._market_verify_buy_in_records(name, qty=qty, unit_price=price,
                                                    baseline=baseline)
        # 买入后余额 M1：与交易记录并列为核验标准之一（用户口径 2026-11-19）。
        # 仅当 M0/M1 都精确到元时才有意义；否则只记日志，不反转主判据。
        m1_info = self.market_read_balance()
        m1 = m1_info.get("game_coin")
        bal_ok = None
        if m0_info.get("precise") and m1_info.get("precise"):
            fee = float((self.cfg.get("market") or {}).get("fee_rate", 0.0) or 0.0)
            bal_ok = buy_balance_ok(m0, m1, total, fee_rate=fee)
            m0_s = f"{m0:,}" if m0 else str(m0)
            m1_s = f"{m1:,}" if m1 else str(m1)
            self.log(f"买入余额核验 M0={m0_s} → M1={m1_s}，预期扣 {total:,}"
                     f"（费率 {fee}）：{'吻合' if bal_ok is True else '不吻合' if bal_ok is False else '不判定'}",
                     "info" if bal_ok is not False else "warning")
        else:
            self.log(f"买入余额 M0={m0} M1={m1}（缩略值，精度不足，仅记录不判定）", "debug")
        if not ok:
            # 余额扣款吻合可作补强证据：交易记录 OCR 失败但余额确实少了预期金额
            if bal_ok is True:
                self.log(f"买入核验：交易记录未确认，但余额扣款吻合，判为成交", "info")
                ok = True
            else:
                self.dump(f"market_buy_unconfirmed_{name}")
                return "failed"
        self.log(f"交易行购买成功: {name} x{qty} @ {price}", "info")
        return "bought"

    # ---------------------------------------------------------------- 交易记录核验
    def _market_tabs_visible(self) -> bool:
        """列表页才有顶栏「购买/出售/交易记录」；详情页没有（实测）。"""
        try:
            roi = A.ANCHORS["market"]["rois"]["tabs"]
            lines = self._market_lines_in(roi)
        except Exception:  # noqa: BLE001
            return False
        return bool(self.ocr.one(lines, r"交易记录|购买记录|出售记录"))

    def _market_is_detail(self) -> bool:
        """详情页判定：有「在售最低价 / 平均单价 / 挂单数」等，且没有顶部 tab."""
        try:
            lines = self.s.read(force=True)
        except Exception:  # noqa: BLE001
            return False
        joined = " ".join(ln.text for ln in lines)
        return any(k in joined for k in ("在售最低价", "平均单价", "挂单数", "购买数"))

    def _market_leave_detail(self, tries: int = 3) -> bool:
        """商品详情页顶部是「在售最低价/购买数/挂单数」，没有记录 tab.

        核验记录前必须先 ESC 退回列表页，否则点「交易记录」永远点不到
        （2026-11-18 实机：买入成功但核验一直 miss 就是这个原因）。

        注意：ESC 只在**确认自己是详情页**时才按。全屏下在列表页狂按 ESC
        会把交易行整个退掉（搜索框先失焦、再退一层），后续所有点击都落到主菜单。
        """
        for _ in range(tries):
            if self._market_tabs_visible():
                return True
            if not self._market_is_detail():
                return False
            self.esc()
            time.sleep(0.7)
        return self._market_tabs_visible()

    def _market_on_list(self) -> bool:
        """是否停在交易行**列表页**（购买页或出售页），而不是详情/上架表单.

        出售页没有「交易记录/购买记录」顶栏，但有「上架数量 n/m」「等待上架」；
        上架表单则独有「参考价格 / 出售数量 / 预期收入」。三者一起判才不会误伤
        （2026-11-18 踩过：出售页带「你的挂单·挂单数」被误判成详情页，ESC 把
        交易行整个退掉，后续找不到物品 → market_sell not_found）。
        """
        if self._market_tabs_visible():
            return True
        try:
            lines = self.s.read(force=True)
        except Exception:  # noqa: BLE001
            return False
        joined = " ".join(ln.text for ln in lines)
        if any(k in joined for k in ("参考价格", "出售数量", "预期收入")):
            return False
        return any(k in joined for k in ("上架数量", "等待上架", "我的挂单"))

    def _market_close_sheet(self, tries: int = 2) -> bool:
        """关掉残留的「上架物品」浮层 / 商品详情，让顶栏 tab 重新可点.

        2026-11-18 实测踩过：上架表单没关就下一次导航，`_market_ensure('sell')`
        点「出售」全落在表单上，连点 3 次后 dump 出 `market_tab_sell_fail`
        （里面还是上一件的「参考价格/上架」）。所以每次导航前先把浮层清掉。

        只在**确认浮层存在**时才按 ESC——列表页狂按 ESC 会把交易行整个退掉。
        顶栏 tab 可见就说明已经在列表页（出售页也带「你的挂单·挂单数」字样，
        只按关键词判详情会误伤），先返回再说。
        """
        if self._market_on_list():
            return True
        for _ in range(tries):
            if not (self._market_sell_form_open() or self._market_is_detail()):
                # 没有浮层：只要还在交易行就算清干净了（ESC 过头会把交易行退掉）
                return self._market_tabs_visible() or self.screen() == "market"
            self.esc(times=1, wait=0.7)
            if not (self._market_sell_form_open() or self._market_is_detail()):
                return True
        # ESC 无效时点表单左下「返回」（实机 1600x900 在整幅左下方）
        if self._market_sell_form_open():
            try:
                if self.s.click_text("返回", timeout=1.0):
                    time.sleep(0.9)
            except Exception:  # noqa: BLE001
                pass
        return not (self._market_sell_form_open() or self._market_is_detail())

    def _market_records_visible(self) -> bool:
        """记录页判定：只有记录页有「购买记录 / 出售记录」两个表头.

        `_market_click` 的语义是「找到了就点」，不代表点完真的切页；
        这里必须回读确认，否则会在购买页上假装拿到了记录（实测踩过）。
        """
        try:
            lines = self.s.read(force=True)
        except Exception:  # noqa: BLE001
            return False
        joined = " ".join(ln.text for ln in lines)
        return "购买记录" in joined or "出售记录" in joined

    def _market_open_records(self) -> bool:
        """进入「交易记录」页（必要时先退出详情页），并确认真的切过去了."""
        if not self._market_leave_detail():
            return False
        if self._market_records_visible():
            return True
        roi = A.ANCHORS["market"]["rois"]["tabs"]
        for _ in range(2):
            clicked = self._market_click("交易记录", roi, "market_records_tab", timeout=1.0)
            if not clicked:
                clicked = self.s.click_text("交易记录", timeout=1.0)
            if not clicked:
                break
            time.sleep(1.2)
            if self._market_records_visible():
                return True
            time.sleep(0.6)
        return False

    def _market_buy_records(self, lines: list[TextLine]) -> list[dict]:
        """解析交易记录页左半屏的买入行（按 y 排序，最新在最前）.

        实机布局（1920x1080 全屏，2026-11-18）：一条记录是
        ``名称(y) / 日期(y+49) + 买入(y+68) / 数量N(y+117) + 单价``。
        **这些偏移在 960x540 窗口模式下是一半（33/58），不随分辨率等比，
        所以绝不能写死像素**（写死过：全屏后名称行落到窗口外，核验永远 miss）。

        改为结构化定位：以「买入」方向词为锚，
        - 名称 = 同一列里锚点上方、x 在左列且最近的一行（排除「数量N」）；
        - 数量 = 锚点下方最近的一行「数量N」；
        - 单价 = 与数量行同一水平、x 在 0.18~0.40w 的最大金额。

        注意：同一物品的记录会**聚合累加数量**（实测 29→30），所以数量是累计值，
        只能做「提交前后增量」核验。
        """
        if self.s._frame is None:
            return []
        w, h = self.s._frame.size
        left = [ln for ln in lines if ln.center[0] < 0.48 * w]
        dirs = [ln for ln in left
                if re.search(r"买入|买人|购入|购人|收购", ln.text)]
        qty_pat = re.compile(r"数量|教量|数童|数置|数章")
        recs: list[dict] = []
        for top in sorted(dirs, key=lambda ln: ln.center[1]):
            by = top.center[1]
            # 名称：锚点上方最近的一行（左列、非数量行）
            cands = [ln for ln in left
                     if ln.center[1] < by - 0.01 * h
                     and ln.center[0] < 0.20 * w
                     and not qty_pat.search(ln.text)]
            nm = max(cands, key=lambda ln: ln.center[1]) if cands else None
            # 数量：锚点下方最近的「数量N」
            qc = [ln for ln in left
                  if ln.center[1] > by
                  and ln.center[0] < 0.20 * w
                  and qty_pat.search(ln.text)]
            qrow = min(qc, key=lambda ln: ln.center[1]) if qc else None
            qty_val: int | None = None
            if qrow is not None:
                nums = re.findall(r"\d+", qrow.text)
                if nums:
                    qty_val = int(nums[0])
            price: int | None = None
            if qrow is not None:
                for ln in left:
                    if abs(ln.center[1] - qrow.center[1]) > 0.02 * h:
                        continue
                    if not (0.18 * w <= ln.center[0] <= 0.40 * w):
                        continue
                    v = _parse_money(ln.text)
                    if v and v > 0 and (price is None or v > price):
                        price = v
            recs.append({"name": nm.text if nm is not None else "", "qty": qty_val,
                         "price": price, "buy_y": by})
        return recs

    # 成交价与挂单价的合理区间（2026-11-28 实机标定）。
    # 挂单买入是「限价单」：成交价**可以低于**挂单价（撮合到更便宜的卖单），
    # 实跑记录里系统性低约 5%（30,502→29,047、36,553→34,888、358,xxx→341,942），
    # 所以原来「±2% 否则丢弃」的硬过滤会把真实成交全部判成「没买到」，
    # 进而每轮重复下单（海盗弯刀 23:28/23:43/23:51 连买 3 次就是这么来的）。
    #
    # 现在分两档：
    #   * 硬边界 [0.50, 1.05]：超出就认为不是这笔交易（认错物品 / OCR 崩），丢弃；
    #   * 合理带 [0.85, 1.02]：同档里优先，用来在多条同名记录中挑最像的。
    RECORD_PRICE_HARD_LOW = 0.50
    RECORD_PRICE_HARD_HIGH = 1.05
    RECORD_PRICE_LOW = 0.85
    RECORD_PRICE_HIGH = 1.02

    @classmethod
    def _market_record_price_tier(cls, price: int | None,
                                  unit_price: int | None) -> int:
        """单价与本次挂单价的吻合档位：2=合理带内，1=偏但可接受，0=矛盾.

        没给挂单价 / 记录里没读到价 → 按 2 处理（不判，名称仍是硬条件）。
        """
        if not unit_price or price is None:
            return 2
        try:
            p = int(price)
            u = int(unit_price)
        except (TypeError, ValueError):
            return 2
        if u <= 0:
            return 2
        if not (int(u * cls.RECORD_PRICE_HARD_LOW) <= p <= int(u * cls.RECORD_PRICE_HARD_HIGH)):
            return 0
        if int(u * cls.RECORD_PRICE_LOW) <= p <= int(u * cls.RECORD_PRICE_HIGH):
            return 2
        return 1

    @classmethod
    def _market_record_match(cls, recs: list[dict], name: str,
                             unit_price: int | None = None) -> dict | None:
        """在记录列表里找该物品（名称命中为准，单价用来排最优），返回最像的一条.

        判据顺序（2026-11-28 改）：
        1. 名称必须命中（原文包含 或 相似度 ≥0.55）——这是**唯一硬条件**；
        2. 单价矛盾的记录（见 :meth:`_market_record_price_tier` 返回 0）丢弃；
        3. 同档里取相似度最高、单价最接近的。

        不再「单价差超 2% 就整条丢弃」：限价单成交价天然低于挂单价，
        那样会把真实成交判成没买到，触发重复购买。
        """
        target = norm_text(name)
        cands: list[tuple[int, float, int, dict]] = []
        for rec in recs:
            rn = str(rec.get("name") or "")
            if not rn:
                continue
            ratio = _ratio(rn, name)
            if target not in norm_text(rn) and ratio < 0.55:
                continue
            tier = cls._market_record_price_tier(rec.get("price"), unit_price)
            if tier <= 0:
                continue
            try:
                gap = abs(int(rec.get("price") or 0) - int(unit_price or 0))
            except (TypeError, ValueError):
                gap = 0
            cands.append((tier, ratio, -gap, rec))
        if not cands:
            return None
        cands.sort(key=lambda t: (t[0], t[1], t[2]), reverse=True)
        return cands[0][3]

    @classmethod
    def _market_record_sum(cls, recs: list[dict], name: str,
                           unit_price: int | None = None) -> dict | None:
        """把该物品的**所有**记录行累计成一个数（数量相加，取最像那条的单价）.

        记录是「按物品 + 成交价」分行的（实测同一物品同时存在
        ``高精数显卡尺 13,508 数量1`` 与 ``14,073 数量2`` 两行），只比某一行的
        数量会漏掉新成交 → 又把买到的判成没买到。核验一律用累计值。

        返回 ``{"name", "qty", "rows", "price"}``；一行都没命中 → ``None``。
        """
        target = norm_text(name)
        total: int | None = None
        rows = 0
        best: dict | None = None
        best_key: tuple[int, float, int] | None = None
        for rec in recs:
            rn = str(rec.get("name") or "")
            if not rn:
                continue
            ratio = _ratio(rn, name)
            if target not in norm_text(rn) and ratio < 0.55:
                continue
            tier = cls._market_record_price_tier(rec.get("price"), unit_price)
            if tier <= 0:
                continue
            rows += 1
            try:
                q = rec.get("qty")
                if q is not None:
                    total = (total or 0) + int(q)
            except (TypeError, ValueError):
                pass
            try:
                gap = abs(int(rec.get("price") or 0) - int(unit_price or 0))
            except (TypeError, ValueError):
                gap = 0
            key = (tier, ratio, -gap)
            if best_key is None or key > best_key:
                best_key, best = key, rec
        if not rows:
            return None
        return {"name": name, "qty": total, "rows": rows,
                "price": (best or {}).get("price")}

    @staticmethod
    def _market_record_delta_ok(after: dict | None, before: dict | None,
                                qty: int = 0) -> bool:
        """本次买入是否被记录证实：同一物品的累计数量在提交后增加了."""
        if after is None:
            return False
        aq = after.get("qty")
        if before is not None:
            bq = before.get("qty")
            if aq is None or bq is None:
                return False
            return int(aq) > int(bq)
        if aq is None:
            return True                    # 名称+单价命中，且此前没有该物品记录
        return int(aq) >= max(1, int(qty or 1))

    def _market_records_snapshot(self) -> dict:
        """提交前读一次「购买记录」作为基线：记录行 + 页面文本指纹.

        不读基线就无法区分「这次真的买到了」与「历史同名记录还挂在那儿」。
        基线只在 find_item 阶段取一次，不花钱、只多几次页面切换。
        """
        try:
            if self.screen() != "market":
                return {}
            if not self._market_open_records():
                return {}
            # 刚切页时列表可能还没渲染完（OCR 只读到顶栏），空解析会毁掉基线。
            # 最多读 3 次，拿到记录行就停。
            lines: list[TextLine] = []
            recs: list[dict] = []
            sig = ""
            for attempt in range(3):
                lines = self.s.read(force=True)
                recs = self._market_buy_records(lines)
                sig = norm_text("".join(ln.text for ln in lines))
                if recs:
                    break
                if attempt == 0:
                    time.sleep(0.8)
            self._market_back_to_buy()
            self.log(f"T0 购买记录基线：{len(recs)} 条"
                     + (f"（{recs[0].get('name')} 累计 {recs[0].get('qty')}）" if recs else "（空）"),
                     "info" if recs else "warning")
            return {"recs": recs, "sig": sig}
        except Exception as exc:  # noqa: BLE001 - 基线拿不到就退化为「无基线」核验
            self.log(f"购买记录基线读取失败: {exc!r}", "warning")
            return {}

    def _market_verify_buy_in_records(self, name: str, qty: int = 0,
                                      unit_price: int | None = None,
                                      baseline: dict | list | None = None) -> bool:
        """到「交易记录 → 购买记录」核验本次买入是否真的成交.

        游戏买入成功后不弹「购买成功」，只写交易记录；而记录里的数量是
        **同物品累计值**（实测 23→24→25→26）。判据按可靠性排序：

        1. 该物品记录的累计数量比提交前增加（最强）；
        2. 记录页文本指纹相对基线发生变化，且最新一条就是该物品 + 该单价
           （OCR 偶尔把「数量26」读成「数量2日」，此时数量比不了，用指纹兜底）。

        两者都不成立 → False（调用方按 UNKNOWN 处理），**绝不因为核验不到而重试下单**。
        """
        base: dict = baseline if isinstance(baseline, dict) else {"recs": baseline or [],
                                                                  "sig": None}
        before_recs = base.get("recs") or []
        before_sig = base.get("sig")
        recs: list[dict] = []
        sig = ""
        try:
            if self.screen() != "market":
                if not self.open_market():
                    self.log(f"T1 买入记录核验 {name}: 无法回到交易行", "warning")
                    return False
            if not self._market_open_records():
                self.log(f"T1 买入记录核验 {name}: 打不开交易记录页（可能在详情页）", "warning")
                self.dump(f"market_buy_records_no_page_{name}")
                return False
            after: dict | None = None
            after_sum: dict | None = None
            before_sum: dict | None = None
            delta_ok = False
            for attempt in range(4):
                lines = self.s.read(force=True)
                recs = self._market_buy_records(lines)
                sig = norm_text("".join(ln.text for ln in lines))
                after = self._market_record_match(recs, name, unit_price)
                after_sum = self._market_record_sum(recs, name, unit_price)
                before_sum = self._market_record_sum(before_recs, name, unit_price)
                delta_ok = self._market_record_delta_ok(after_sum, before_sum, qty)
                # 记录页刚切过来时可能还是旧内容：23:28 那次就是「页面指纹变了就
                # break」，读到 before=1/after=1 判成没买到，实际已经买到 → 重复下单。
                # 现在只有**累计数量真的增长**才提前结束，否则多读几次（最多 4 次）。
                if delta_ok:
                    break
                if attempt == 0:
                    self.s.click_text("购买记录", timeout=1.0)
                time.sleep(1.2)
            page_changed = bool(before_sig) and sig != before_sig
            # 指纹兜底必须**最新那条就是该物品**：只凭"页面变了"就放行太松
            # （记录页带时钟/待领取横幅，指纹每帧都在变），会把没买到判成买到。
            newest_hit = bool(recs) and after is not None and after is recs[0]
            if delta_ok or (newest_hit and page_changed):
                self.log(f"T1 买入记录核验 {name}: 通过（delta={delta_ok} "
                         f"page_changed={page_changed} before={before_sum} "
                         f"after={after_sum}）", "info")
                self.dump(f"market_buy_records_ok_{name}")
                self._market_back_to_buy()
                return True
            self.log(f"T1 买入记录核验 {name}: 未见增量（before={before_sum} "
                     f"after={after_sum} rows={len(recs)} "
                     f"page_changed={page_changed}）", "warning")
            self.dump(f"market_buy_records_miss_{name}")
            self._market_back_to_buy()
            return False
        except Exception as exc:  # noqa: BLE001
            self.log(f"T1 买入记录核验异常: {exc!r}", "warning")
            try:
                self._market_back_to_buy()
            except Exception:  # noqa: BLE001
                pass
            return False

    def _market_back_to_buy(self) -> None:
        """核验完交易记录后回到「购买」tab，避免下一单在记录页上瞎点。"""
        try:
            if not self._market_leave_detail(tries=2):
                return
            roi = A.ANCHORS["market"]["rois"]["tabs"]
            if not self._market_click("^购买$", roi, "market_tab=buy", timeout=1.0):
                self.s.click_norm(*A.ANCHORS["market"]["points"]["buy_tab"],
                                  tag="market_tab=buy(anchor)")
            time.sleep(0.6)
        except Exception:  # noqa: BLE001 - 回退失败由下一单的 _market_ensure 兜底
            pass

    # ---------------------------------------------------------------- 货币余额（买入 M0/M1 核验）
    def market_read_balance(self, *, click: bool = True) -> dict:
        """读右上角游戏币余额（精确到元），用于买入前后 M0/M1 核验.

        用户口径（2026-11-19）：银币图标后的数值（缩略如 ``183M``）**悬停或点击**
        会弹出详细额度浮层，数额 > 1,000,000 的是游戏币，另一个是三角券。
        流程：读缩略值 → 悬停/点击货币值 → 读详细浮层（精确到元）→ ``classify_currency``。

        Returns ``{"game_coin", "coupon", "raw", "precise"}``；``precise=False``
        表示只读到 M 级缩略值（精度到百万，不足以做小额买入核验）。
        """
        out: dict = {"game_coin": None, "coupon": None, "raw": [], "precise": False}
        rois = A.ANCHORS["market"]["rois"]
        pts = A.ANCHORS["market"]["points"]

        def read_amounts(roi: tuple[float, float, float, float], scale: float):
            try:
                lines = self._market_lines_in(roi, scale=scale)
            except Exception:  # noqa: BLE001
                return [], []
            texts = [ln.text for ln in lines]
            vals = [parse_amount(ln.text) for ln in lines]
            return texts, [v for v in vals if v and v > 0]

        # 1) 缩略值（货币条 183M / 342）
        bar_roi = tuple(rois.get("currency_bar", (0.78, 0.01, 0.96, 0.08)))
        raw_bar, v_bar = read_amounts(bar_roi, 2.2)
        out["raw"].extend(raw_bar)
        # 2) 触发详细额度：优先点击（用户说点击也可触发），干跑时跳过真实输入
        try:
            cx, cy = pts.get("currency_game_coin", (0.817, 0.049))
            if click and not getattr(self.s, "dry_run", True):
                self.s.click_norm(cx, cy, tag="market_currency_detail")
            elif not getattr(self.s, "dry_run", True):
                # 悬停到货币值中心（只移动不点击）
                if self.s._frame is not None:
                    x, y = self.s.win.client_to_screen(cx, cy) if self.s.win else (0, 0)
                    if x and y:
                        winio.move_human(x, y)
            time.sleep(0.5)
        except Exception as exc:  # noqa: BLE001
            self.log(f"触发货币详细额度失败：{exc!r}", "warning")
        # 3) 读详细浮层（精确到元）
        det_roi = tuple(rois.get("currency_detail", (0.66, 0.05, 0.96, 0.30)))
        raw_det, v_det = read_amounts(det_roi, 2.2)
        out["raw"].extend(raw_det)

        all_vals = v_det or v_bar          # 详细值优先
        got = classify_currency(all_vals)
        out["game_coin"] = got["game_coin"]
        out["coupon"] = got["coupon"]
        # 详细值里若有 >=1,000,000 且不是 M 缩略（文本里没有 M/m），才算精确到元
        out["precise"] = bool(v_det and got["game_coin"] and
                              not any(re.search(r"\d\s*[Mm]", t) for t in raw_det))
        coin_s = f"{out['game_coin']:,}" if out["game_coin"] else str(out["game_coin"])
        self.log(f"货币余额：游戏币 {coin_s} / 券 {out['coupon']} "
                 f"（{'精确' if out['precise'] else '缩略'}；raw={out['raw'][:6]}）", "info")
        return out

    def _market_sell_listing_card_visible(self, name: str = "") -> bool:
        """挂单卡片判据（图4）：倒计时 ``HH:MM:SS`` 与「查看」「下架」同时存在.

        上架成功后左侧「等待上架」槽会出现该物品的卡片，卡片右侧有倒计时串和
        「查看」「下架」两个按钮。三者同屏才判挂单成功，避免把左侧背包里的同名
        物品（e2e 踩过）或常驻的「上架数量 n/m」当成成功。
        """
        roi = tuple(A.ANCHORS["market"]["rois"].get("sell_pending", (0.03, 0.16, 0.55, 0.75)))
        try:
            lines = self._market_lines_in(roi, scale=1.8)
        except Exception:  # noqa: BLE001
            return False
        joined = " ".join(ln.text for ln in lines)
        has_time = has_countdown(joined)
        has_view = "查看" in joined
        has_delist = "下架" in joined
        name_ok = (not name) or any(_ratio(name, ln.text) >= 0.5 for ln in lines)
        if has_time and has_view and has_delist:
            self.log(f"挂单卡片核验：倒计时+查看+下架同屏"
                     + (f"，命中 {name}" if name_ok else f"，未匹配 {name!r}"), "info")
            return has_time and has_view and has_delist and name_ok
        return False

    def _market_verify_sell_in_records(self, name: str, qty: int = 0,
                                       unit_price: int = 0) -> bool:
        """到「交易记录 → 出售记录」核对本次出售（图5：名称/金额/数量/日期）.

        用户口径（2026-11-19）：上架后**立即**做两次检查——挂单卡片 + 交易记录，
        因为可能仍在挂单、也可能已直接成交（上架页消失）。刚挂单时记录页通常为空，
        返回 False 不代表失败，调用方据此标注「挂单中，未成交」。
        """
        try:
            if not self._market_open_records():
                self.log("出售核验：打不开交易记录页", "warning")
                return False
            lines = self.s.read(force=True)
            joined = " ".join(ln.text for ln in lines)
            if "出售记录" not in joined:
                return False
            # 名称命中（归一化形如 300BLKTTV / 精英防弹背心）
            name_hit = any(_ratio(name, ln.text) >= 0.55 for ln in lines)
            # 金额命中：单价或数量×单价（OCR 千分位统一解析）
            amounts = {parse_amount(ln.text) for ln in lines}
            amounts.discard(None)
            price_hit = bool(unit_price and unit_price in amounts)
            qty_hit = True
            if qty and unit_price and (qty * unit_price) in amounts:
                qty_hit = True
            # 日期：出售记录右侧形如 2026/11/19；只要出现任一当日日期即可
            date_hit = bool(re.search(r"20\d{2}[/-]\d{1,2}[/-]\d{1,2}", joined))
            ok = name_hit and (price_hit or date_hit) and qty_hit
            self.log(f"出售记录核验 {name}: name={name_hit} price={price_hit} "
                     f"date={date_hit} qty={qty_hit} -> {ok}", "info")
            return bool(ok)
        except Exception as exc:  # noqa: BLE001
            self.log(f"出售记录核验异常: {exc!r}", "warning")
            return False

    def _market_sell_record_hit(self, name: str, qty: int = 0,
                                unit_price: int = 0) -> bool:
        """出售记录里是否已有**本单**成交（右半屏出售列，名称 + 金额 + 当天日期）.

        2026-11-28 新增。现场（战地医疗箱 23:30）：提交后**秒成交**——售位立刻
        释放回上架前的值、挂单卡片和「等待上架」都没有、也不弹成功提示，
        ``_market_sell_verify`` 的四条判据全部落空，于是把已经卖掉的一单判成
        failed，之后每 10 分钟重试一次「找不到物品」。这里补第条判据：
        交易记录 → 出售记录里出现 同名称 + 同金额 + 当天 的行，就算成交。

        只认右半屏（x > 0.5w）：左半屏是「购买记录」，同名买入行不能当卖出证据。
        金额必须精确等于 ``unit_price``（或 ``qty × unit_price``）。
        """
        if not name or unit_price <= 0:
            return False
        try:
            if not self._market_open_records():
                self.log("秒成交核验：打不开交易记录页", "warning")
                return False
            lines = self.s.read(force=True)
            if self.s._frame is None:
                return False
            w, h = self.s._frame.size
            right = [ln for ln in lines if ln.center[0] > 0.50 * w]
            today = time.strftime("%Y/%m/%d")
            today_alt = time.strftime("%Y-%m-%d")
            money_ok = {int(unit_price)}
            if qty and qty > 1:
                money_ok.add(int(unit_price) * int(qty))
            for ln in right:
                if _ratio(name, ln.text) < 0.55:
                    continue
                ny = float(ln.center[1])
                near = [o for o in right if abs(float(o.center[1]) - ny) <= 0.16 * h]
                amt_hit = any(parse_amount(o.text) in money_ok for o in near)
                date_hit = any(today in o.text or today_alt in o.text for o in near)
                if amt_hit and date_hit:
                    self.log(f"秒成交核验 {name}: 出售记录命中（行={ln.text!r} "
                             f"金额={unit_price:,}{'×' + str(qty) if qty > 1 else ''} "
                             f"日期={today}）", "info")
                    return True
            self.log(f"秒成交核验 {name}: 出售记录里没有本单（金额 {unit_price:,}"
                     f"{'×' + str(qty) if qty > 1 else ''}，{today}）", "warning")
            return False
        except Exception as exc:  # noqa: BLE001
            self.log(f"秒成交核验异常: {exc!r}", "warning")
            return False

    # ------------------------------------------------------------ 出售表单（1600x900 标定）
    def _market_sell_form_lines(self) -> list[TextLine]:
        """上架表单里的文字：数量行 + 价格行（局部放大读，小字更稳）."""
        rois = A.ANCHORS["market"]["rois"]
        out: list[TextLine] = []
        for key in ("sell_qty_row", "sell_price_row"):
            roi = rois.get(key)
            if not roi:
                continue
            try:
                out.extend(self._market_lines_in(tuple(roi), scale=1.8))
            except Exception:  # noqa: BLE001
                continue
        return out

    def _market_sheet_signals(self, lines: list[TextLine] | None = None) -> dict:
        """三锚点打分（包装模块函数 :func:`sheet_signals`，见其 docstring）."""
        if lines is None:
            try:
                lines = self.s.read(force=True)
            except Exception:  # noqa: BLE001
                lines = []
        return sheet_signals(lines, getattr(self.s, "_frame", None),
                             A.ANCHORS["market"]["rois"])

    def _market_sheet_judge(self, lines: list[TextLine] | None = None) -> bool:
        """表单是否已开：三锚点为主，读不到才退回「只属于表单」的词."""
        sig = self._market_sheet_signals(lines)
        if sig["open"]:
            return True
        return any(k in sig["joined"] for k in _SHEET_ONLY_WORDS)

    def _market_sell_form_open(self, lines: list[TextLine] | None = None) -> bool:
        """「上架物品」表单是否已弹出（三锚点判定，见 :func:`sheet_signals`）.

        2026-11-26 之前这里是**全帧关键词包含匹配**，其中「参考价格 / 预期收入」
        在新版干净的出售页列表态也会出现 → 列表页被判成表单，``_market_ensure``
        先按 ESC 把出售页退掉。现在主判据换成固定 ROI 的标题/绿色按钮，只有这两个
        都读不到时才退回「只出现在表单里」的那几个词。
        """
        return self._market_sheet_judge(lines)

    def _market_sell_read_qty(self) -> tuple[int | None, int | None]:
        """读「出售数量：N/M」→ (当前, 上限)；也接受「使用售位：N/M」不作为数量."""
        for ln in self._market_sell_form_lines():
            if "售位" in ln.text:
                continue
            m = re.search(r"(\d+)\s*/\s*(\d+)", ln.text)
            if m:
                cur, mx = int(m.group(1)), int(m.group(2))
                if mx > 0:
                    return cur, mx
        return None, None

    def _market_set_sell_qty(self, qty: int = 0) -> int | None:
        """把出售数量调到 ``qty``；``qty<=0`` 表示全选（N/M 的 N==M）.

        每一步都读回，点不动就停（与购买数量同一教训：盲点会超量）。
        返回最终读到的数量；读不到返回 None。
        """
        pts = A.ANCHORS["market"]["points"]
        cur, mx = self._market_sell_read_qty()
        if mx is None:
            # 上限读不到：只对「全选」做一次滑条右端点击，其余交给提交前复核
            if qty <= 0:
                self.s.click_norm(*pts.get("qty_slider_right", (0.754, 0.513)),
                                  tag="market_sell_qty_all(anchor)")
                time.sleep(0.5)
                cur2, _ = self._market_sell_read_qty()
                return cur2
            return None

        target = mx if qty <= 0 else min(int(qty), mx)
        if qty > 0 and int(qty) > mx:
            self.log(f"出售数量 {qty} 超过仓库可售上限 {mx}，按 {mx} 处理", "warning")

        lx, ly = pts.get("sell_qty_slider_l", (0.605, 0.512))
        rx, _ = pts.get("sell_qty_slider_r", (0.759, 0.512))

        def slider_x(want: int) -> float:
            """滑条上第 want 个刻度的归一化 x（1..mx 线性分布）."""
            span = max(1, mx - 1)
            frac = (min(max(want, 1), mx) - 1) / span
            return lx + frac * (rx - lx)

        # 一步跳到目标附近：连点 ± 会被游戏吞点击（2026-11-18 实测 28 次只生效 10 次）
        if cur is None or abs(cur - target) >= 3:
            # 表单刚弹出时第一次点击常被吞（实测「全选」第一次只到 80/360，第二次才 360），
            # 所以这里最多点 4 次，每次都回读，命中即停。
            # 2026-11-28：滑条必须**精确点固定点位**（jitter=0）。600 格的滑条只占
            # 约 177px，每格 0.3px，±2px 抖动就是 ±6 格；加上手柄有宽度、落在轨道
            # 内缘到不了 600，实测 4 次全卡在 579。这里每次落点右移约 1.6px 往末端压。
            for attempt in range(4):
                self.s.click_norm(min(0.995, slider_x(target) + 0.001 * attempt), ly,
                                  tag=f"market_sell_qty_slider={target}#{attempt}",
                                  jitter=0)
                time.sleep(0.6 + 0.25 * attempt)
                cur, mx3 = self._market_sell_read_qty()
                if mx3 is not None:
                    mx = mx3
                    target = min(target, mx)
                if cur is not None and abs(cur - target) < 3:
                    break
            if cur is not None and abs(cur - target) > 40:
                # 差得太多说明整下没压到末端：再补一次最右端，别用 + 号硬点几十下
                self.s.click_norm(min(0.995, slider_x(target) + 0.005), ly,
                                  tag="market_sell_qty_slider=retry", jitter=0)
                time.sleep(0.8)
                c2, _ = self._market_sell_read_qty()
                if c2 is not None:
                    cur = c2

        minus = pts.get("sell_qty_minus", (0.586, 0.513))
        plus = pts.get("sell_qty_plus", (0.778, 0.513))
        stuck = 0
        # 步数按差额给：原来硬编码 20 步，滑条停在 579/600 时点满 20 下到 599 就
        # 退出，差 1 发判 qty_mismatch 整单放弃（2026-11-28 实测 AP SX 600 发）。
        steps = 80 if cur is None else min(80, abs(int(target) - int(cur)) + 6)
        for _ in range(max(20, steps)):
            if cur is None or cur == target:
                break
            self.s.click_norm(*(minus if cur > target else plus),
                              tag="market_sell_qty_minus" if cur > target else "market_sell_qty_plus",
                              jitter=0)
            # 0.22s 会被吞点击；0.42s 与游戏按压动画同量级，实测每次都能生效
            time.sleep(0.42)
            new_cur, new_mx = self._market_sell_read_qty()
            if new_mx is not None:
                mx = new_mx
            if new_cur is None:
                break
            if new_cur == cur:      # 点击没生效：重试，连续两次不动才放弃
                stuck += 1
                if stuck >= 2:
                    break
                continue
            stuck = 0
            cur = new_cur
        return cur

    def _market_sell_slots(self) -> tuple[int | None, int | None]:
        """读「使用售位：N/M」."""
        for ln in self._market_sell_form_lines():
            if "售位" in ln.text:
                m = re.search(r"(\d+)\s*/\s*(\d+)", ln.text)
                if m:
                    return int(m.group(1)), int(m.group(2))
        return None, None

    def _market_sell_pending_has(self, name: str) -> bool:
        """左侧「等待上架」列表里是否出现该物品（上架成功的第一判据）."""
        roi = A.ANCHORS["market"]["rois"].get("sell_pending") or (0.03, 0.16, 0.55, 0.75)
        try:
            lines = self._market_lines_in(tuple(roi), scale=1.6)
        except Exception:  # noqa: BLE001
            return False
        return any(_ratio(name, ln.text) >= 0.55 for ln in lines)

    def _market_sell_slots_top(self) -> tuple[int | None, int | None]:
        """读已用售位/总售位.

        列表页是顶部「上架数量 n/m」，上架表单打开时变成表单里的「使用售位：n/m」
        （2026-11-18 实测：提交成功后表单不自动关，只认列表页 ROI 会读不到 → 假失败）。
        两种写法都认，按全帧找。
        """
        try:
            lines = self.s.read(force=True)
        except Exception:  # noqa: BLE001
            return None, None
        for ln in lines:
            if "使用售位" not in ln.text and "上架数量" not in ln.text:
                continue
            m = re.search(r"(\d+)\s*/\s*(\d+)", ln.text)
            if m:
                return int(m.group(1)), int(m.group(2))
        roi = A.ANCHORS["market"]["rois"].get("sell_slots") or (0.02, 0.12, 0.55, 0.18)
        # 「0/15」的小 0 在全帧 OCR 里会被读成「日」，放大 2.4 倍再试一次
        for scale in (1.6, 2.4):
            for ln in self._market_lines_in(tuple(roi), scale=scale):
                m = re.search(r"(\d+|\D)\s*/\s*(\d+)", ln.text)
                if m and m.group(1).isdigit():
                    return int(m.group(1)), int(m.group(2))
        return None, None

    # ---------------------------------------------------------------- 交易行收益领取
    # 实测（2026-12-01 00:06）：出售页顶部中间是「当前有 2 笔交易可领取」，
    # 文字右侧一枚小图标；点它弹出「领取完成」窗口（列出每笔金额，如 83.3K/532K），
    # 按空格关掉后回到出售页，文案变成「当前无交易收益」。
    _TRADE_CLAIM_POINT = (0.478, 0.140)
    _TRADE_CLAIM_ROI = (0.28, 0.10, 0.62, 0.18)

    def _market_trade_claim_hint(self) -> str:
        """读出售页顶部的交易收益提示（有货/无货两种文案）.

        取不到就返回空串 —— 调用方据此跳过，**不硬点**，避免点到别的东西。
        """
        try:
            for ln in self.s.read(force=True, roi=self._TRADE_CLAIM_ROI, scale=2.4):
                if "交易" in ln.text and ("领取" in ln.text or "收益" in ln.text):
                    return ln.text.strip()
        except Exception:  # noqa: BLE001
            pass
        return ""

    def market_claim_trades(self, rounds: int = 3) -> dict:
        """领交易行出售收益（成交后待领的钱）：点图标 → 等 1.2s → 空格关弹窗.

        只领钱，不提交任何买卖，失败也不影响对账。返回::

            {"claimed": 笔数, "amounts": ["83.3K", "532K"], "total": 615300,
             "hint": "当前无交易收益", "popup": [...]}

        ``amounts`` 保留 OCR 原文（便于回看），``total`` 是解析后的整数求和。
        """
        out: dict = {"claimed": 0, "amounts": [], "total": 0,
                     "hint": "", "popup": [], "rounds": 0}
        for _ in range(max(1, int(rounds))):
            hint = self._market_trade_claim_hint()
            out["hint"] = hint
            if not hint or "无" in hint:
                break
            m = re.search(r"(\d+)\s*笔", hint)
            n = int(m.group(1)) if m else 1
            out["rounds"] += 1
            self.s.click_norm(*self._TRADE_CLAIM_POINT, tag="market_trade_claim")
            time.sleep(1.2)
            texts = [ln.text.strip() for ln in self.s.read(force=True)]
            if not any("领取完成" in t for t in texts):
                # 没弹窗就收手：此时绝不能按空格（空格在出售页可能是别的功能）
                out["hint"] = f"{hint}｜点了没出领取弹窗"
                self.log(f"交易行收益领取：点了没出现「领取完成」（{hint}）", "warning")
                break
            got = [t for t in texts
                   if re.fullmatch(r"[\d.,]+\s*[KkMm万]?", t) and parse_amount(t)]
            out["popup"] = got
            out["amounts"].extend(got)
            out["total"] += sum(int(parse_amount(t) or 0) for t in got)
            out["claimed"] += n
            self.s.press("space")
            time.sleep(0.9)
            if any("领取完成" in ln.text for ln in self.s.read(force=True)):
                self.s.press("space")      # 实机偶尔要按两下才收干净
                time.sleep(0.7)
        return out

    def _market_reference_price(self) -> int | None:
        """读表单里的「参考价格」（游戏给出的均价，挂单价的下限）.

        定价规则（2026-11-18 用户口径）：挂单价 **不得低于参考价**，上限 ≈ 参考价
        ×105%。低于参考价会被游戏打回「最低允许价」（实测 184,000 → 8,406，
        以白菜价成交）。金额解析统一走 :func:`dfauto.money.parse_amount`：
        界面上的 ``184,176`` 被 OCR 读成 ``184.176`` 时按千分位还原，不会变成 184。
        """
        try:
            lines = self.s.read(force=True)
        except Exception:  # noqa: BLE001
            return None
        for i, ln in enumerate(lines):
            if "参考价格" not in ln.text:
                continue
            tail = ln.text.split("参考价格", 1)[1]
            v = _parse_money(tail)
            if v and v > 0:
                return v
            for other in lines[i + 1:i + 3]:
                t = other.text.strip()
                if not _AMOUNT_LINE_RE.fullmatch(t):
                    continue
                v = _parse_money(t)
                if v and v > 0:
                    return v
        return None

    def _market_lowest_price(self) -> int | None:
        """读「在售最低价 XXX」（上架表单左上 / 商品详情页顶部）.

        用作**参考价的交叉校验**：两者同屏时若差 20 倍以上，说明其中一个被 OCR
        少读了一位（``184,176`` → 184），由 :func:`dfauto.money.reconcile` 对齐到大值。
        定价本身以参考价为下限，不再拿最低价当硬约束。
        """
        try:
            lines = self.s.read(force=True)
        except Exception:  # noqa: BLE001
            return None
        for i, ln in enumerate(lines):
            if "在售最低价" not in ln.text:
                continue
            tail = ln.text.split("在售最低价", 1)[1]
            v = _parse_money(tail)
            if v and v > 0:
                return v
            for other in lines[i:i + 3]:
                if other is ln:
                    continue
                v = _parse_money(other.text)
                if v and v > 100:
                    return v
        return None

    def _market_sell_submit_click(self) -> bool:
        """点表单里的提交按钮（实机「上架」/旧版界面「确认上架」）.

        按文本找，不按坐标：两种界面按钮位置差很远（实机 1600x900 在 0.684/0.693，
        旧版在 0.868/0.890）。同名候选取**最靠下**那个（正文里的「上架」都在按钮
        上方），标题「上架物品」不会被全词正则匹配。
        """
        try:
            lines = self.s.read(force=True)
        except Exception:  # noqa: BLE001
            return False
        cands = [ln for ln in lines if re.fullmatch(r"(?:确认)?上架", ln.text.strip())]
        if not cands or self.s._frame is None:
            return False
        ln = max(cands, key=lambda item: item.center[1])
        fr = self.s._frame
        nx, ny = fr.ncenter(ln)
        # 2026-11-26 真机复核：这版界面「上架」文字**就在按钮内部**，旧版那条
        # 「文字贴着按钮上沿、往下偏 0.022」的补偿会把点击推到按钮下沿
        # （按钮 y 600..647，补偿后点 644，只剩 3px 余量，±2px 抖动会点空）。
        # 改为在文字周围找**绿色按钮包围盒**，点包围盒几何中心：位置(文字 ROI)+文字(全词)
        # +像素(绿色占比) 三重命中，既不受字号/分辨率影响，也不碰边框。
        center = self._market_green_btn_center(fr, ln)
        if center is not None:
            nx, ny = center
        self.s.click_norm(nx, ny, tag="market_sell_confirm")
        return True

    @staticmethod
    def _market_green_btn_center(frame, ln) -> tuple[float, float] | None:
        """在「上架」文字周围找绿色按钮的包围盒，返回其中心的归一化坐标.

        找不到足够的绿色像素（旧版界面/按钮不是绿的）时返回 ``None``，调用方退回文字中心。
        """
        try:
            import numpy as np
            img = frame.img
            h, w = img.shape[:2]
            # 优先用锚点里那条「表单提交按钮带」的 ROI（横向覆盖整个按钮，绿框四角都在里面）；
            # 没有锚点时退化为「文字框上下左右各放一圈」。
            roi = None
            rois_m = A.ANCHORS["market"]["rois"]
            for key in ("sell_action", "sell_form"):
                r = rois_m.get(key)
                if r:
                    roi = (int(r[0] * w), int(r[1] * h), int(r[2] * w), int(r[3] * h))
                    break
            if roi is None:
                x0, y0, x1, y1 = ln.box
                pad_x, pad_y = int(w * 0.040), int(h * 0.045)
                roi = (max(0, int(x0) - pad_x), max(0, int(y0) - pad_y),
                       min(w, int(x1) + pad_x), min(h, int(y1) + pad_y))
            rx0, ry0, rx1, ry1 = roi
            sub = img[ry0:ry1, rx0:rx1]              # BGR
            b = sub[:, :, 0].astype(int)
            g = sub[:, :, 1].astype(int)
            r = sub[:, :, 2].astype(int)
            mask = (g > 90) & (g - r > 35) & (g - b > 35)
            if mask.mean() < 0.02:                   # 绿色太少 = 不是这版绿色按钮
                return None
            ys, xs = np.where(mask)
            cx = rx0 + (xs.min() + xs.max()) / 2.0
            cy = ry0 + (ys.min() + ys.max()) / 2.0
            return (cx / w, cy / h)
        except Exception:  # noqa: BLE001
            return None

    def _market_sell_verify(self, name: str,
                            slots_before: tuple[int | None, int | None]) -> bool:
        """上架后的核验：成功提示 / 售位增加 / 「等待上架」槽里出现该物品.

        三个判据都有坑，必须按这个顺序排：
        * 「上架数量 n/m」是出售页**常驻**文本，不能当成功提示（曾因此假成功）；
        * 「等待上架」槽位判定只在页面确实有等待上架标题时才行，否则左侧背包里的
          同名物品会被当成已上架（2026-11-18 e2e 踩过：实际没提交却报 listed）；
        * 售位增加是最硬的证据（顶栏「上架数量 4/15」→ 5/15）。
        """
        if self.s.wait_for("上架成功|已上架|上架失败|无法上架", timeout=2.5) is not None:
            lines = self.s.read(force=True)
            if self.ocr.one(lines, "上架失败|无法上架|售位已满") is not None:
                return False
            if self.ocr.one(lines, "上架成功|已上架") is not None:
                return True
        # 表单还开着 = 没提交成功（按钮没点上 / 被游戏拒绝）。
        # 注意：**不能**拿表单里的「使用售位 1/15」当成功证据——它是「本次占用几个售位」，
        # 即便一次都没上架也显示 1（2026-11-18 踩过，误判了两次「上架成功」）。
        if self._market_sell_form_open():
            return False
        now_slots = self._market_sell_slots_top()
        b, _ = slots_before
        n, _ = now_slots
        slots_up = bool(b is not None and n is not None and n > b)
        if slots_up:
            self.log(f"上架核验：售位 {b} → {n}", "info")
        # 挂单卡片判据（2026-11-19 用户口径，图4）：倒计时 + 查看 + 下架 同屏
        if self._market_sell_listing_card_visible(name):
            return True
        if slots_up:
            return True
        if self._market_sell_pending_visible() and self._market_sell_pending_has(name):
            self.log("上架核验：左侧「等待上架」已出现该物品", "info")
            return True
        return False

    def market_sell_prepare(self, name: str, qty: int = 1, unit_price: int = 0, *,
                            min_unit_price: int = 0, allow: bool = False) -> dict:
        """打开上架表单、填好数量与价格并回读核对 —— **不提交**.

        与购买的 ``prepare_order`` 对称：Prepare 只把界面摆成「待提交」状态，
        真正点「上架」由 :meth:`market_sell_commit` 在提交闸门内完成。

        ``qty <= 0`` 表示**全部卖出**（按表单里「出售数量 N/M」的 M）。

        返回 ``{"ok", "reason", "name", "qty", "qty_max", "unit_price", "slots_before"}``；
        ``reason`` 取值同 :meth:`market_sell`（disabled/price_below_min/slots_full/
        not_found/qty_mismatch/failed）。
        """
        form: dict = {"ok": False, "reason": "failed", "name": name, "qty": 0,
                      "qty_max": None, "unit_price": int(unit_price or 0),
                      "slots_before": (None, None)}
        if not allow:
            self.log("交易行出售未开启（safety.allow_market_sell=false），已跳过", "warning")
            form["reason"] = "disabled"
            return form
        unit_price = int(unit_price or 0)
        given = unit_price                       # 调用方（行情/规则/手动）给的价，旧版界面兜底用
        form["unit_price"] = unit_price
        # unit_price <= 0 表示「按首次读到的在售最低价自动定价」（推荐路径）。
        # 真正的 0 价挂单在拿到最低价之后仍然会被拒绝：读不到最低价就不挂。
        if not self._market_ensure("sell"):
            self.dump("market_sell_nav_fail")
            return form
        _kind = self._market_page_kind()
        self.log(f"交易行页面判定：{_kind}", "info")
        if _kind == "buy":
            # 出售页坐标（容器条 x≈0.62 / 网格 x0≈0.66）在购买页上指向价格图与
            # 商品卡（数量 n/m + 平均单价 + 绿色价格按钮）。宁可这一轮不卖，
            # 也不要在购买页上继续点（2026-11-24 17:12 实跑）。
            self.log("当前在交易行「购买」页而不是出售页，拒绝上架", "error")
            self.dump("market_sell_wrong_page")
            form["reason"] = "wrong_page"
            return form
        # ---- 状态优先（2026-11-26）----
        # 表单**已经开着**就跳过找物品。理由有两条，都是踩过的：
        #   1) 弹窗盖住网格，market_find_item 的卡片坐标全点在弹窗上（连败现场）；
        #   2) 找不到物品时会走 detail_action 的「上架」兜底，那一刻数量还是
        #      1/4，等于按默认价先卖 1 件，再把表单按 4 件提交。
        form_open = self._market_sell_form_open()
        if form_open:
            # 2026-12-04 事故：03:26 那轮想卖「精英防弹背心（全新）」，位置上没有
            # 该物品 → 逐格找也失败，但**上一轮留下来的表单还开着**（里面是
            # SG552突击步枪-运动员，价 74,968）。这条分支不问里面是谁，直接
            # "按表单当前内容继续"，差一步就把一支枪当背心挂出去，只因数量核对
            # 1/15 不符才拦下（纯属撞运气）。
            # 因此开着的表单必须先读品名：读得出来且明显不是这一件 → 关掉重找。
            title = self._market_sell_form_title()
            if title and not _name_exact(title, name) and _ratio(title, name) < 0.6:
                self.log(f"开着的上架表单品名不符：「{title}」≠ 要卖的「{name}」，"
                         f"关掉表单重新找物品", "warning")
                self._market_close_sheet(tries=2)
                form_open = False
        if form_open:
            self.log("上架表单已经开着，跳过找物品，直接按表单当前内容继续", "info")
            # 表单里的「使用售位 1/15」是"本次占用几个"，不是已用售位，不能拿来
            # 判售位是否已满；这一轮就不做售位前置检查，交给提交后的核验。
            form["slots_before"] = (None, None)
        else:
            slots_before = self._market_sell_slots_top()
            form["slots_before"] = slots_before
            if slots_before[0] is not None and slots_before[1] is not None \
                    and slots_before[0] >= slots_before[1]:
                self.log(f"售位已满 {slots_before[0]}/{slots_before[1]}，先不新增挂单", "warning")
                form["reason"] = "slots_full"
                return form
            hit = self.market_find_item(name, tab="sell")
            if hit is not None:
                assert self.s._frame is not None
                nx, ny = self.s._frame.ncenter(hit)
                self.s.click_norm(nx, ny, tag=f"market_sell_item={hit.text!r}")
                time.sleep(1.0)
                form_open = self._market_sell_form_open()
                if form_open:
                    # 卡片上的弹药名被 UI 截断成「5.45x39」，BS/PS/PRS/T 四种子弹
                    # 截断后完全一样，按标签匹配会点错型号（2026-12-02 00:09 实跑：
                    # 要卖 5.45x39mmBS，拉起来的是 5.45x39mm PRS，在售最低价只有 40，
                    # 差一步就按 40/发把 240 发 5 级弹挂出去）。开表单后再读一次全名，
                    # 型号不符就关掉、改走逐格核对（market_find_item_by_form）。
                    title = self._market_sell_form_title()
                    if title and not _name_exact(title, name):
                        self.log(f"上架表单品名不符：「{title}」≠ 要卖的「{name}」，"
                                 f"关掉表单改逐格核对型号", "warning")
                        self._market_close_sheet(tries=1)
                        form_open = False
        if not form_open:
            # 老布局（离线夹具/早期版本）：点列表项只是**选中**，还要点右侧详情面板
            # 里的「上架」按钮才会弹表单。这一步必须在「逐格探测」之前，否则
            # mock/旧客户端会白白点几十个空格然后报 not_found（e2e 步骤 15 踩过）。
            rois_m = A.ANCHORS["market"]["rois"]
            for key in ("detail_action", "sell_form"):
                roi_try = rois_m.get(key)
                if not roi_try:
                    continue
                if self._market_click(r"^(?:确认)?上架$", tuple(roi_try),
                                      "market_sell_list", timeout=1.2):
                    time.sleep(0.9)
                    form_open = self._market_sell_form_open()
                    if form_open:
                        break
        if not form_open:
            # 标签定位失败：网格里的长名字被 UI 截断（弹药全变成 “.300 Blac…”），
            # 或者目标根本不在当前容器里（出售页默认停在医药箱）。
            self._market_close_sheet(tries=1)
            if ammo.is_ammo_name(name):
                # 弹药只装在「弹药箱」容器里，出售页默认停在背包/医药箱时就找不到：
                # 先按容器名切到弹药箱（悬停 tooltip 认名字），再逐格点开核对型号。
                if not self.market_open_container("弹药箱"):
                    self.log("没找到「弹药箱」容器，按当前容器继续找（可能已在该容器）",
                             "warning")
                form_open = self.market_find_item_by_form(name, rows=3)
            else:
                form_open = self.market_find_item_by_form(name, rows=5)
        if not form_open:
            self.dump(f"market_sell_not_found_{name}")
            form["reason"] = "not_found"
            return form
        # ---- 首次快照：表单刚打开就立刻读「在售最低价」----
        # 它才是**真实可售卖价**。参考价与它经常出入很大（实机 2026-11-18 截图：
        # 在售最低价 184,176 / 参考价 165,482），而且大涨潮时参考价会反向下降，
        # 所以定价只认这个首次快照，之后全程不再重读（行情跳动不影响判断）。
        lowest0 = self._market_lowest_price()
        ref0 = self._market_reference_price()
        form["lowest_price0"] = lowest0
        form["ref_price"] = ref0
        form["min_unit_price"] = int(min_unit_price or 0)
        # 两者量级差 20 倍以上 → 必有一个少读一位（184,176 读成 184）。
        # 这时不能只看最低价就挂，直接放弃本次（宁可少卖，不按 184 挂）。
        if suspect(lowest0, ref0):
            self.log(f"在售最低价 {lowest0:,} 与参考价 {ref0:,} 量级不符（相差 "
                     f"{(max(lowest0, ref0) / min(lowest0, ref0)):.0f} 倍），"
                     f"判为识别异常，本次不挂单", "error")
            self.dump(f"market_sell_price_suspect_{lowest0}_{ref0}")
            self._market_close_sheet(tries=1)
            form["reason"] = "price_ref_suspect"
            return form
        if lowest0:
            gap = ""
            if ref0 and ref0 != lowest0:
                gap = f"，参考价 {ref0:,}（与最低价差 {lowest0 / ref0 - 1:+.1%}，仅记录不参与定价）"
            self.log(f"首次快照：在售最低价 {lowest0:,}{gap}")
        else:
            self.log(f"首次快照读不到「在售最低价」（参考价 {ref0 or '无'}）", "warning")

        # ---- 数量：先定数量，再填价（填价后表单可能重排）----
        want = int(qty) if int(qty) > 0 else 0
        qty_read = self._market_set_sell_qty(want)
        _, qty_max = self._market_sell_read_qty()
        if qty_max is None:
            # 当前 UI 没有「出售数量」控件（旧版/离线夹具：只有价格框 + 确认上架）：
            # 按表单默认数量上架，数量以界面为准，不在这里硬造一个数字。
            self.log("出售表单无数量控件（旧版界面），按表单默认数量上架", "warning")
            qty_read = int(qty) if int(qty) > 0 else 1
            form["qty"] = qty_read
            form["qty_max"] = None
        else:
            expect = want if want > 0 else qty_max
            if qty_max is not None and expect is not None:
                # 库存不足时按可售上限成交（规则要的是「清掉这批」，不是硬要 10 个）
                expect = min(expect, qty_max)
            if expect is None or qty_read is None or qty_read != expect:
                self.log(f"出售数量核对失败：界面 {qty_read} / 期望 {expect}（qty={qty}），"
                         f"关闭表单不提交", "warning")
                self.dump(f"market_sell_qty_mismatch_{qty_read}_{expect}")
                self._market_close_sheet(tries=1)
                form["reason"] = "qty_mismatch"
                return form
            self.log(f"出售数量确认 {qty_read}/{qty_max}", "info")
            form["qty"] = int(qty_read)
            form["qty_max"] = qty_max

        # ---- 价格：默认值优先，**不主动改价**（2026-11-18 23:40 用户口径）----
        # 事故链（20 发 .300 BLK TTV 以 227/发 成交）：
        #   程序"自己填价" → 键入了带前导点的 ".69xx" → 游戏按小数解析 →
        #   静默跳回最低可挂单价 227 → 价格闸口没识别出来 → 点「上架」成交。
        # 现在的规则：
        #   1) 表单打开后读**当前默认价**（游戏给的，一定是合法档位）；
        #   2) 默认价通过闸口 → 原样上架，一个键都不敲；
        #   3) 默认价不通过 → 本次不挂，绝不"改价硬挂"；
        #   4) 只有读不到默认价时才允许用调用方给的价（先清洗成纯数字，回读必须一致）。
        base = int(lowest0 or ref0 or given or 0)
        if not base:
            self.log("读不到「在售最低价」也无参考价，无法核实挂单价，本次不挂", "error")
            self.dump(f"market_sell_price_unreadable_{name}")
            self._market_close_sheet(tries=1)
            form["reason"] = "price_unreadable"
            return form

        cur_price, cur_raw = self._market_price_now()
        form["default_price"] = cur_price
        form["default_price_raw"] = cur_raw
        self.log(f"表单默认价={cur_raw or '读不到'}"
                 f"（解析 {cur_price if cur_price else '—'}）；基准价 {base:,}")

        # 带前导点（.69xx）/ 真小数 / 混字母的界面值：是"上次输入残留"或"游戏重置值"，
        # 不能当默认价用。注意不能只看 _parse_money：它会把 ".6947" 里的 6947 捡出来，
        # 看起来"完全正常"，227 事故就是这样绕过闸口的。
        dirty = price_text_is_dirty(cur_raw)
        if dirty:
            self.log(f"默认价文本 {cur_raw!r} 含非法字符，判为脏值，不用它上架", "error")

        ok_default, why_default = check_sell_price(
            cur_price, base=base, ref=ref0, min_unit_price=min_unit_price,
            allow_above_ref=True)          # 默认价由游戏给出，允许高于参考价
        if dirty:
            ok_default, why_default = False, "price_dirty"

        if ok_default:
            unit_price = int(cur_price)
            form["price_source"] = "default"
            form["unit_price"] = unit_price
            form["floor_price"] = base
            form["cap_price"] = 0
            form["ok"] = True
            form["reason"] = ""
            self.log(f"默认价 {unit_price:,} 通过闸口，原样上架（不输入任何价格）")
            return form

        # ---- 默认价不可用：只有调用方明确给了合法价才改价 ----
        self.log(f"默认价不可用（{why_default}），尝试调用方给的价 {given:,}", "warning")
        target = int(given or 0)
        ok_given, why_given = check_sell_price(
            target, base=base, ref=ref0, min_unit_price=min_unit_price,
            allow_above_ref=False)         # 自己填的价不能超参考价×1.05，否则会被重置
        if not ok_given:
            self.log(f"调用方给的价也不合格（{why_given}），本次不挂单"
                     f"（不擅自改价，避免白菜价成交）", "error")
            self.dump(f"market_sell_price_reject_{why_default}_{why_given}"
                      f"_{cur_price}_{target}")
            self._market_close_sheet(tries=1)
            form["reason"] = why_given if why_given != "price_unreadable" else why_default
            form["floor_price"] = base
            return form

        # ---- 敲价：点输入框 → 清空 → **回读确认为空** → 敲纯数字 → 回读完全一致 ----
        price_roi = A.ANCHORS["market"]["rois"]["price_input"]
        pts = A.ANCHORS["market"]["points"]
        clicked = self._market_click(_AMOUNT_LINE_RE.pattern, price_roi,
                                   "market_price_input", timeout=0.6)
        if not clicked:
            clicked = self._market_click("输入单价", (0.50, 0.28, 0.95, 0.40),
                                         "market_price_input", timeout=0.6)
        if not clicked:
            self.s.click_norm(*pts["price_input"], tag="market_price_input(anchor)")
        time.sleep(0.4)

        # 清空并**确认真的空了**：残留字符 + 新数字会拼出 ".69xx" 这种非法值。
        cleared = False
        for attempt in range(3):
            try:
                self.s.clear_input()
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.25 + 0.15 * attempt)
            left, left_raw = self._market_price_now()
            if not left and not left_raw.strip(". ,\t"):
                cleared = True
                break
            self.log(f"输入框清空后仍读到 {left_raw!r}（第 {attempt + 1} 次），重试",
                     "warning")
        if not cleared:
            self.log("输入框清不干净，改价路径不安全，本次不挂单", "error")
            self.dump(f"market_sell_price_not_cleared_{name}")
            self._market_close_sheet(tries=1)
            form["reason"] = "price_not_cleared"
            return form

        sent = self._type_price(target)
        if sent is None or sent != str(target):
            self.dump(f"market_sell_input_fail_{sent}_{target}")
            self._market_close_sheet(tries=1)
            form["reason"] = "price_input_fail"
            return form
        time.sleep(0.5)
        shown, shown_raw = self._market_price_now()
        self.log(f"改价回读={shown_raw or '读不到'}（目标 {target}）")
        if shown != target:
            self.log(f"回读 {shown} 与目标 {target} 不一致，中止上架", "error")
            self.dump(f"market_sell_price_mismatch_{shown}_{target}")
            self._market_close_sheet(tries=1)
            form["reason"] = "price_mismatch"
            return form
        ok_shown, why_shown = check_sell_price(
            shown, base=base, ref=ref0, min_unit_price=min_unit_price,
            allow_above_ref=False)
        if not ok_shown:
            self.log(f"改价后闸口未通过（{why_shown}，界面 {shown:,}），中止上架", "error")
            self.dump(f"market_sell_price_gate_{why_shown}_{shown}")
            self._market_close_sheet(tries=1)
            form["reason"] = why_shown
            return form
        form["price_source"] = "input"
        form["floor_price"] = base
        form["cap_price"] = 0
        form["unit_price"] = int(shown)
        form["ok"] = True
        form["reason"] = ""
        return form

    def market_sell_commit(self, form: dict) -> str:
        """点唯一提交点「上架」并核验；``form`` 必须来自 ``market_sell_prepare``.

        Returns: listed / failed（以及 prepare 阶段的 reason 原样透传）
        """
        if not form.get("ok"):
            return str(form.get("reason") or "failed")
        name = str(form.get("name") or "")
        # 2026-12-04：提交前再核一次品名（错卖比少卖贵得多）。
        # prepare 已经拦过「开着的表单不是这一件」，但表单可能在两步之间被换掉，
        # 也可能 prepare 时标题没读出来。这里读得出来且明显不符就绝不点「上架」。
        title = self._market_sell_form_title()
        if title and not _name_exact(title, name) and _ratio(title, name) < 0.6:
            self.log(f"提交前品名闸口未通过：表单里是「{title}」，要卖的是「{name}」，"
                     f"中止上架", "error")
            self.dump(f"market_sell_name_mismatch_{name}")
            self._market_close_sheet(tries=1)
            self._last_sell = {"name": name, "qty": int(form.get("qty") or 0),
                               "price": int(form.get("unit_price") or 0),
                               "res": "name_mismatch"}
            return "name_mismatch"
        qty_read = int(form.get("qty") or 0)
        unit_price = int(form.get("unit_price") or 0)
        slots_before = tuple(form.get("slots_before") or (None, None))

        # ---- 提交前最后一道价格闸口（必须有）----
        # 227 事故就是漏在这里：输入框被打成 .69xx 后游戏把它跳成 227，
        # 而旧代码只比对「界面值 == 目标值」，目标值自己也是 227 就一路放行。
        # 现在除了相等，还要独立校验**量级 / 崩塌比例 / 业务下限**：
        # 在售最低价 6,947 却要挂 227（3.3%）→ 立刻 price_collapsed 中止。
        shown, shown_raw = self._market_price_now()
        base = int(form.get("floor_price") or 0)
        ref = int(form.get("ref_price") or 0)
        min_unit = int(form.get("min_unit_price") or 0)
        ok_price, why_price = check_sell_price(
            shown, base=base, ref=ref, min_unit_price=min_unit,
            allow_above_ref=True)      # 默认价由游戏给出，允许高于参考价
        if not ok_price:
            self.log(f"提交前价格闸口未通过（{why_price}）：界面 {shown_raw or '读不到'}"
                     f"（解析 {shown}）/ 基准价 {base:,} / 业务下限 {min_unit:,}，"
                     f"中止上架", "error")
            self.dump(f"market_sell_price_gate_commit_{why_price}_{shown}_{base}")
            self._market_close_sheet(tries=1)
            self._last_sell = {"name": name, "qty": qty_read, "price": shown or 0,
                               "res": why_price}
            return why_price
        if shown != unit_price:
            self.log(f"提交前价格复核不一致：界面 {shown:,} / 目标 {unit_price:,}，"
                     f"中止上架（不点「上架」，不擅自改价）", "error")
            self.dump(f"market_sell_price_reset_{shown}_{unit_price}")
            self._market_close_sheet(tries=1)
            self._last_sell = {"name": name, "qty": qty_read, "price": unit_price,
                               "res": "price_reset"}
            return "price_reset"

        guard_legacy_submit("S02", "sell", "market_sell",
                            dry_run=bool(getattr(self.s, "dry_run", True)))
        pts = A.ANCHORS["market"]["points"]
        if not self._market_sell_submit_click():
            act_roi = A.ANCHORS["market"]["rois"].get("sell_action") or \
                A.ANCHORS["market"]["rois"]["detail_action"]
            if self._market_click(r"^(?:确认)?上架$", tuple(act_roi),
                                  "market_sell_confirm", timeout=1.0):
                pass
            else:
                self.s.click_norm(*pts["confirm_sell"], tag="market_sell_confirm(anchor)")
        time.sleep(1.2)
        sold_fast = False
        if not self._market_sell_verify(name, slots_before):
            # 表单还开着 = 确实没提交（按钮没点上 / 被游戏拒绝），直接判失败。
            if self._market_sell_form_open():
                self.dump(f"market_sell_unconfirmed_{name}")
                self._market_close_sheet(tries=1)
                self._last_sell = {"name": name, "qty": qty_read,
                                   "price": unit_price, "res": "failed"}
                return "failed"
            # 表单已关却验不到：可能是**秒成交**（2026-11-28 战地医疗箱现场）。
            # 成交后售位立刻释放回上架前的值、挂单卡/等待上架都没有，四条判据全落空。
            # 到「交易记录 → 出售记录」右半屏找 同名称 + 同金额 + 当天 的行。
            if not self._market_sell_record_hit(name, qty=qty_read,
                                                unit_price=unit_price):
                self.dump(f"market_sell_unconfirmed_{name}")
                self._last_sell = {"name": name, "qty": qty_read,
                                   "price": unit_price, "res": "failed"}
                return "failed"
            sold_fast = True
            self.log(f"上架核验：售位未增，但出售记录已见本单成交（秒出）："
                     f"{name} x{qty_read} @ {unit_price:,}", "ok")
            self._market_back_to_buy()
        # 上架后表单不一定自动关（实机不关），收尾关掉，避免下一次导航点到浮层
        if self._market_sell_form_open():
            self._market_close_sheet(tries=1)
        # 双重保障（用户口径 2026-11-19）：挂单卡片已在 _market_sell_verify 判过；
        # 这里立刻再查一次交易记录的出售记录（名称/金额/数量/日期）。刚挂单通常未成交，
        # 记录页为空属正常——只记日志，不反转 listed，避免把成功挂单误判失败导致重复上架。
        # 秒成交那条路已经在 _market_sell_record_hit 里确认过，不再多跑一趟。
        sold_in_records = True if sold_fast else self._market_verify_sell_in_records(
            name, qty=qty_read, unit_price=unit_price)
        self.log(f"交易行上架成功: {name} x{qty_read} @ {unit_price}"
                 f"（出售记录{'已见成交' if sold_in_records else '暂未见，可能仍在挂单'}）", "info")
        self._last_sell = {"name": name, "qty": qty_read, "price": unit_price,
                           "res": "listed", "sold_in_records": bool(sold_in_records)}
        return "listed"

    def market_sell(self, name: str, qty: int = 1, unit_price: int = 0, *,
                    min_unit_price: int = 0, allow: bool = False,
                    rehearse: bool = False) -> str:
        """交易行上架出售（prepare + commit 的组合形态，保留给自动化主循环）.

        ``qty <= 0`` 表示**全部卖出**（按表单里「出售数量 N/M」的 M）。
        ``rehearse=True`` 走到「数量与价格都已回读核对」就停手并关闭表单，绝不点「上架」。

        Returns: listed / not_found / failed / disabled / price_below_min /
                 price_below_ref / price_above_cap / qty_mismatch / slots_full / rehearse
        风险控制：**优先原样采用表单默认价，程序不敲价格键**（2026-11-18 227 事故后的口径）；
        默认价不合法（低于 ``min_unit_price`` / 崩塌 / 带前导点）就不挂，绝不改价硬挂；
        兜底输入路径只发纯数字、清空后回读确认为空、回读必须与目标一致；
        提交前独立闸口按「量级 / 崩塌比例 / 业务下限」拦截，不连点。
        """
        form = self.market_sell_prepare(
            name, qty, unit_price, min_unit_price=min_unit_price, allow=allow)
        if not form.get("ok"):
            return str(form.get("reason") or "failed")
        if rehearse:
            self._market_close_sheet(tries=1)
            self.log(f"[演练] 数量 {form['qty']} 价格 {form['unit_price']} 已核对，"
                     f"未点「上架」（不占售位）", "info")
            self._last_sell = {"name": name, "qty": int(form["qty"]),
                               "price": int(form["unit_price"]), "res": "rehearse"}
            return "rehearse"
        return self.market_sell_commit(form)
