"""大厅/特勤处统一导航层。

目标分辨率：1600x900（归一化坐标实现，其它分辨率只作兼容，不作为验收基线）。

关键规则：
  * 「开始游戏」只有在下半屏（ny>=0.82, nx∈[0.40,0.60]）才是第一人称特勤处证据；
    顶栏的「开始游戏」（ny≈0.05）是大厅/总览页的正常入口，不能误判为 3D。
  * 「表情 + Alt」只作为辅助证据，不参与主判定；Alt 可被遮挡或漏识别。
  * 入口按钮必须精确等于目标文本，禁止用「包含」匹配命中「进入特勤处」。
  * 3D 到大厅用 TAB 切换，但必须先确认 3D，且只按一次；按后不验证通过就停。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Iterable

from . import anchors as A
from . import ui_map
from .ocr import TextLine, norm_text

TARGET_WIDTH = 1600
TARGET_HEIGHT = 900

LOBBY = "lobby"
SPECOPS_HUB = "specops_hub"
SPECOPS_3D = "specops_3d"
MODE_SELECT = "mode_select"
UNKNOWN = "unknown"

POPUP_STATES = {"replenish", "collect", "abort", "warehouse_full"}
KNOWN_STATES = {
    LOBBY, SPECOPS_HUB, SPECOPS_3D, MODE_SELECT, UNKNOWN,
    "production", "facility_detail", "department", "market", "warehouse", "operator",
} | POPUP_STATES

LEGACY_MAP = {
    SPECOPS_HUB: "specops_home",
    SPECOPS_3D: "unknown",
    MODE_SELECT: "unknown",
}

LAYER0_POSITIVE = ("行前备战", "仓库", "部门", "特战干员", "交易行", "改枪台")
HUB_ONLY = ("技术中心", "制药台", "防具台", "军需处", "进入特勤处")
MODE_TOKENS = ("烽火地带", "全面战场", "退出游戏")

# 内容型页面：这些页面顶栏同样常驻「仓库/部门/交易行/改枪台」，
# 不能仅凭 LAYER0 词就判成大厅（见 recognize 内的内容页优先规则）。
CONTENT_PAGES = {"market", "warehouse", "department", "production",
                 "facility_detail", "operator"} | {"replenish", "collect",
                                                   "abort", "warehouse_full"}

START_LOWER_REGION = (0.40, 0.82, 0.60, 0.98)
START_TOP_REGION = (0.00, 0.00, 1.00, 0.15)
EMOTE_REGION = (0.90, 0.82, 1.00, 0.98)
TOP_ENTRY_REGION = (0.20, 0.00, 0.80, 0.12)

# 顶栏入口的固定坐标（归一化，相对客户区）。
# 2026-11-28 用户口径：「直接做成坐标点击按钮，点击后再做页面识别」——
# 顶栏是大厅固定 UI，先 OCR 找「整行相等」经常落在还没渲染完的那一帧上
# （11-28 07:14-12:19 共 9 次「顶栏未找到精确入口」，每次退化重试多花 15-20s）。
# 数值来源：客户区 1600x900、原点 (309,31) 下实测点击点反推——
# 交易行 (905,78)、特勤处 (1010,79)、部门 (795,78)。分辨率/UI 缩放变了就靠 OCR 兜底。
TOP_ENTRY_POINTS: dict[str, tuple[float, float]] = {
    "交易行": (0.3725, 0.0522),
    "特勤处": (0.4381, 0.0533),
    "部门": (0.3038, 0.0522),
}


@dataclass
class Recognition:
    state: str
    legacy: str
    confidence: float
    evidence: list[str] = field(default_factory=list)
    layer0_hits: int = 0
    hub_hits: int = 0
    start_lower: bool = False
    start_top: bool = False

    @property
    def is_3d(self) -> bool:
        return self.state == SPECOPS_3D


def _norm(text: str) -> str:
    return norm_text(text)


def _in_region(nx: float, ny: float, region: tuple[float, float, float, float]) -> bool:
    return region[0] <= nx <= region[2] and region[1] <= ny <= region[3]


def find_exact(lines: Iterable[TextLine], text: str, *, width: int = TARGET_WIDTH,
               height: int = TARGET_HEIGHT,
               region: tuple[float, float, float, float] | None = None) -> list[TextLine]:
    """按归一化后整行相等查找，绝不使用子串/正则匹配。"""
    want = _norm(text)
    out: list[TextLine] = []
    for ln in lines:
        if _norm(ln.text) != want:
            continue
        if region is not None:
            nx, ny = ln.ncenter(width, height)
            if not _in_region(nx, ny, region):
                continue
        out.append(ln)
    return out


def _count_tokens(lines: list[TextLine], tokens: tuple[str, ...],
                  *, region: tuple[float, float, float, float] | None = None,
                  width: int = TARGET_WIDTH, height: int = TARGET_HEIGHT) -> int:
    joined = [(ln, _norm(ln.text)) for ln in lines]
    hits = 0
    for token in tokens:
        t = _norm(token)
        for ln, text in joined:
            if t not in text:
                continue
            if region is not None:
                nx, ny = ln.ncenter(width, height)
                if not _in_region(nx, ny, region):
                    continue
            hits += 1
            break
    return hits


def _screen_score(key: str, texts: list[str]) -> float:
    """取旧分类器里某个界面的得分（用于和内容页做比较，不单独下结论）。"""
    for sc in ui_map.SCREENS:
        if sc.key == key:
            try:
                return float(ui_map.score_screen(sc, texts))
            except Exception:  # noqa: BLE001
                return 0.0
    return 0.0


def recognize(lines: Iterable[TextLine], *, width: int = TARGET_WIDTH,
              height: int = TARGET_HEIGHT) -> Recognition:
    """纯识别函数：输入 OCR 行与画面尺寸，输出统一状态。"""
    lines = list(lines)
    texts = [ln.text for ln in lines]
    base_key, base_score = ui_map.classify(texts)

    start_lower = bool(find_exact(lines, "开始游戏", width=width, height=height,
                                  region=START_LOWER_REGION))
    start_top = bool(find_exact(lines, "开始游戏", width=width, height=height,
                                region=START_TOP_REGION))
    layer0_hits = _count_tokens(lines, LAYER0_POSITIVE, width=width, height=height)
    hub_hits = _count_tokens(lines, HUB_ONLY, width=width, height=height)
    emote_aux = bool(find_exact(lines, "表情", width=width, height=height,
                                region=EMOTE_REGION))

    evidence: list[str] = []
    if start_lower:
        evidence.append("开始游戏@下半屏")
    if start_top:
        evidence.append("开始游戏@顶栏")
    if emote_aux:
        evidence.append("表情@右下(辅助)")
    if layer0_hits:
        evidence.append(f"大厅正向词{layer0_hits}/{len(LAYER0_POSITIVE)}")
    if hub_hits:
        evidence.append(f"特勤处专属词{hub_hits}/{len(HUB_ONLY)}")

    # 冲突：下半屏「开始游戏」与大厅/特勤处专属词同时成立，绝不猜，停机留证。
    if start_lower and (layer0_hits >= 3 or hub_hits >= 2):
        return Recognition(UNKNOWN, UNKNOWN, 0.0, evidence + ["3D与大厅/特勤处证据冲突"],
                           layer0_hits, hub_hits, start_lower, start_top)

    # 3D：下半屏「开始游戏」是主证据；辅助「表情」只提高置信度。
    if start_lower and layer0_hits < 3:
        state = SPECOPS_3D
        confidence = 0.95 if emote_aux else 0.86
        return Recognition(state, LEGACY_MAP.get(state, state), confidence,
                           evidence, layer0_hits, hub_hits, start_lower, start_top)

    if _count_tokens(lines, MODE_TOKENS, width=width, height=height) >= 2:
        state = MODE_SELECT
        return Recognition(state, LEGACY_MAP.get(state, state), 0.85, evidence + ["模式选择页"],
                           layer0_hits, hub_hits, start_lower, start_top)

    if hub_hits >= 2:
        state = SPECOPS_HUB
        return Recognition(state, LEGACY_MAP.get(state, state), min(0.95, 0.6 + hub_hits * 0.1),
                           evidence, layer0_hits, hub_hits, start_lower, start_top)

    # 内容页优先：交易行/仓库/部门/制造/详情页的顶栏同样常驻「仓库/部门/交易行/改枪台」，
    # 只按 LAYER0 词会把这些页面误判成大厅（2026-11-19 实机：交易行页 layer0_hits=5
    # → 被判 lobby，导致 _market_ensure 反复点「交易行」并最终 nav_fail）。
    # 判据：旧分类器（ui_map）给出的内容页得分明显高于大厅得分时才采信。
    if base_key in CONTENT_PAGES:
        lobby_score = _screen_score("lobby", texts)
        if base_score >= 2 and base_score >= lobby_score + 3:
            return Recognition(base_key, base_key, min(0.95, 0.5 + base_score * 0.02),
                               evidence + [f"内容页优先:{base_key}"
                                           f"({base_score:.0f}>{lobby_score:.0f})"],
                               layer0_hits, hub_hits, start_lower, start_top)

    if layer0_hits >= 3:
        state = LOBBY
        return Recognition(state, state, min(0.95, 0.5 + layer0_hits * 0.1),
                           evidence, layer0_hits, hub_hits, start_lower, start_top)

    if base_key in POPUP_STATES:
        return Recognition(base_key, base_key, min(0.95, float(base_score) / 4),
                           evidence + [f"legacy:{base_key}"], layer0_hits, hub_hits,
                           start_lower, start_top)

    if base_key in KNOWN_STATES and base_key not in (LOBBY, SPECOPS_HUB) and base_score >= 1:
        return Recognition(base_key, base_key, min(0.9, float(base_score) / 4),
                           evidence + [f"legacy:{base_key}"], layer0_hits, hub_hits,
                           start_lower, start_top)

    return Recognition(UNKNOWN, UNKNOWN, 0.0, evidence + ["未满足任何状态判据"],
                       layer0_hits, hub_hits, start_lower, start_top)


class NavigationService:
    """统一导航服务：业务运行时只通过这里决定页面转换。"""

    def __init__(self, session) -> None:
        self.s = session

    def _log(self, msg: str, level: str = "info") -> None:
        emit = getattr(self.s, "_emit", None)
        if emit:
            emit(msg, level)

    def _size(self) -> tuple[int, int]:
        fr = getattr(self.s, "_frame", None)
        if fr is None:
            return (TARGET_WIDTH, TARGET_HEIGHT)
        return tuple(fr.size)  # type: ignore[return-value]

    def state(self, force: bool = True) -> Recognition:
        lines = self.s.read(force=force)
        w, h = self._size()
        return recognize(lines, width=w, height=h)

    def state_stable(self, gap: float = 0.35) -> Recognition:
        first = self.state(force=True)
        time.sleep(gap)
        second = self.state(force=True)
        if first.state == second.state:
            return second
        return Recognition(UNKNOWN, UNKNOWN, 0.0,
                           [f"两帧不一致: {first.state}->{second.state}"])

    def screen_key(self, force: bool = True) -> str:
        return self.state(force=force).legacy

    def dump(self, tag: str) -> None:
        try:
            self.s.screenshot(tag)
            self._log(f"导航失败现场已保存: {tag}", "warning")
        except Exception:
            pass

    def _dismiss_popup(self, st: Recognition) -> None:
        if st.state == "warehouse_full":
            self.s.press("esc")
        elif st.state == "collect":
            if not self.s.click_text("继续", timeout=0.8):
                self.s.click_text("确定", timeout=0.6)
        else:
            if not self.s.click_text("取消", timeout=0.8):
                if st.state in A.ANCHORS:
                    self.s.click_norm(*A.ANCHORS[st.state]["points"]["cancel"],
                                      tag=f"popup_cancel:{st.state}")
        time.sleep(0.8)

    def click_top_entry(self, text: str, *, on_lobby: bool | None = None,
                        force_ocr: bool = False) -> bool:
        """顶栏入口：**只走坐标点击**（2026-12-02 用户口径）。

        契约：返回 True 只代表「点了」，页面对不对由调用方识别（``open_market``
        轮询 screen、``ensure_specops_hub`` 用 ``_verify``）。这就是用户要的
        「点击后再做页面识别」，不要在这里再读一遍屏。

        ``on_lobby``：调用方刚识别过页面就传进来（省一次 OCR）。不给则自己识别
        一次——顶栏只在大厅存在，别的页同位置是内容控件（部门页那一排就是部门
        页签），盲点会点坏页面。
        ``force_ocr``：保留参数名兼容旧调用；现在含义变成「允许不在大厅也点一次」，
        不再触发文字搜索。

        为什么删掉 OCR 点字：旧实现在坐标不可用时做「3 次整屏 OCR + invalidate」精确
        匹配，每次 20–60 秒，而且命中率极低（日志里「顶栏未找到精确入口: 特勤处」
        全是这条路径），最后还是要靠坐标点一次才进去。既然结果是坐标点进去的，
        就别再付那 20–60 秒。
        """
        pt = TOP_ENTRY_POINTS.get(text)
        if pt is None:
            self._log(f"顶栏入口「{text}」没有校准坐标，拒绝盲点", "warning")
            return False
        if on_lobby is None:
            on_lobby = (self.screen_key() == LOBBY)
        if not on_lobby and not force_ocr:
            self._log(f"不在大厅，暂不点顶栏「{text}」（等回到大厅再点）", "debug")
            return False
        self.s.click_norm(pt[0], pt[1], tag=f"top_entry_coord:{text}")
        self._log(f"顶栏坐标点击「{text}」({pt[0]:.3f},{pt[1]:.3f})，点后验页面",
                  "debug")
        return True

    def ensure_specops_hub(self, max_steps: int = 7) -> bool:
        """确保进入特勤处部门/总览页（legacy: specops_home）."""
        unknown_esc = 0
        for _ in range(max_steps):
            st = self.state_stable()
            if st.state == SPECOPS_HUB:
                return True
            if st.state == SPECOPS_3D:
                self._log("检测到第一人称特勤处 → TAB 返回大厅", "warning")
                self.s.press("tab")
                time.sleep(1.2)
                self.s.invalidate()
                if not self._verify(LOBBY):
                    self.dump("nav_specops_3d_tab_fail")
                    return False
                continue
            if st.state == LOBBY:
                if not self.click_top_entry("特勤处", on_lobby=True):
                    self.dump("nav_specops_entry_missing")
                    return False
                time.sleep(1.7)
                if self._verify(SPECOPS_HUB):
                    return True
                # 坐标没进去 → 精确入口再点一次（坐标在别的 UI 缩放下会偏）
                if self.click_top_entry("特勤处", on_lobby=True, force_ocr=True):
                    time.sleep(1.7)
                    if self._verify(SPECOPS_HUB):
                        return True
                self.dump("nav_specops_entry_fail")
                return False
            if st.state in POPUP_STATES:
                self._dismiss_popup(st)
                continue
            if st.state in KNOWN_STATES and st.state != UNKNOWN:
                self.s.press("esc")
                time.sleep(0.8)
                continue
            if st.state == UNKNOWN:
                # 停在交易行「上架」面板、部门军需处等子页面时，分类器会返回 unknown。
                # 无人值守时直接放弃会让整轮领取失败（2026-11-20 01:10 连续 5 次）。
                # 允许 ESC 后退两次重新判定；仍 unknown 才放弃（不盲点）。
                if unknown_esc < 2:
                    unknown_esc += 1
                    self._log(f"界面无法识别，ESC 后退后重判（{unknown_esc}/2）", "warning")
                    self.s.press("esc")
                    time.sleep(0.9)
                    self.s.invalidate()
                    continue
                self.dump("nav_specops_unknown")
                return False
        self.dump("nav_specops_timeout")
        return False

    def return_home(self, max_steps: int = 4) -> bool:
        """逐步回大厅；3D 只按一次 TAB，unknown 即停。"""
        for _ in range(max_steps):
            st = self.state_stable()
            if st.state == LOBBY:
                return True
            if st.state == SPECOPS_3D:
                self._log("3D → TAB 回大厅（只按一次）", "warning")
                self.s.press("tab")
                time.sleep(1.2)
                self.s.invalidate()
                if not self._verify(LOBBY):
                    self.dump("nav_return_home_tab_fail")
                    return False
                return True
            if st.state == MODE_SELECT:
                if not self.s.click_text("前往游玩", timeout=0.8):
                    self.dump("nav_mode_select_entry_missing")
                    return False
                time.sleep(1.5)
                continue
            if st.state in POPUP_STATES:
                self._dismiss_popup(st)
                continue
            if st.state in KNOWN_STATES and st.state != UNKNOWN:
                self.s.press("esc")
                time.sleep(0.8)
                continue
            self.dump("nav_return_home_unknown")
            return False
        self.dump("nav_return_home_timeout")
        return False

    def _verify(self, want: str, attempts: int = 2) -> bool:
        for _ in range(attempts):
            time.sleep(0.35)
            if self.state(force=True).state == want:
                return True
        return False
