"""游戏内高层流程：大厅 → 特勤处 → 设施制造 → 领取；部门兑换/购买；交易行（部分）.

所有流程都是"识别-动作-校验"三段式，失败即落盘截图+OCR 转储，绝不盲目连点。
坐标全部来自 anchors.py（归一化），文本定位优先。
"""
from __future__ import annotations

import difflib
import pathlib
import re
import time
from dataclasses import dataclass

from . import anchors as A
from . import ammo
from . import vision
from .ocr import Ocr, TextLine, norm_text, parse_duration, parse_int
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


@dataclass
class SlotState:
    facility: str
    state: str            # idle / working / done / unknown
    seconds_left: int | None = None
    text: str = ""


class GameFlows:
    def __init__(self, session: GameSession) -> None:
        self.s = session
        self.ocr: Ocr = session.ocr
        self._action_point: tuple[float, float] | None = None   # 最近一次主按钮的归一化落点
        self._tpl = None                                        # 模板匹配器（懒加载）
        self.last_claimed = False                               # 最近一次 open_facility 是否顺手领取了产物

    # ---------------------------------------------------------------- 基础
    def screen(self, force: bool = True) -> str:
        return self.s.classify(force=force)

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
        for _ in range(max_esc + 3):
            # 设施详情页（中转页）容易和总览混淆：它的设施名会让分类器误判为总览
            if self.is_facility_detail():
                self.esc()
                continue
            scr = self.screen()
            if scr == "specops_home":
                return True
            if scr == "lobby":
                # 优先 OCR 找"特勤处"文字，找不到用锚点
                if not self.s.click_text("特勤处", timeout=0.0):
                    self.s.click_norm(*A.ANCHORS["lobby"]["points"]["specops_entry"], tag="specops_entry(anchor)")
                time.sleep(1.8)
                continue
            if self.popup():
                self.dismiss_any_popup()
                continue
            if scr in ("production", "facility_detail", "department", "market", "warehouse"):
                self.esc()
                continue
            # unknown: 可能是过场/弹窗
            self.esc()
        self.dump("ensure_specops_fail")
        return self.screen() == "specops_home"

    def ensure_lobby(self, max_esc: int = 6) -> bool:
        for _ in range(max_esc):
            scr = self.screen()
            if scr == "lobby":
                return True
            if self.popup():
                self.dismiss_any_popup()
                continue
            self.esc()
        return self.screen() == "lobby"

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

    def open_facility(self, facility: str) -> bool:
        """总览点设施卡片 -> 设施详情（中转页）-> 点右下「制造」-> 配方列表页.

        真实游戏（S12）不是一步到位：点设施名会先进 3D 房间预览页，再点绿色「制造」
        才进入配方列表。旧逻辑只等"全部类型"会卡在详情页，这里已改为两段式。
        """
        fac = FACILITY_ALIASES.get(facility, facility)
        if not self.ensure_specops_home():
            return False
        self.last_claimed = False
        # 万一上次没退干净，已在详情页
        if self.is_facility_detail():
            if self._claim_on_detail_if_any():
                return False
            return self.click_make_on_detail(fac)
        name = A.FACILITY_NAMES.get(fac, "")
        clicked = False
        if name:
            clicked = self.s.click_text(name, timeout=0.0)
        if not clicked:
            pt = A.ANCHORS["specops_home"]["points"].get(fac)
            if not pt:
                self.dump(f"open_facility_{fac}_no_anchor")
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
        _cal, variant = parsed
        token = self._norm_chars(variant).replace("_", "")
        if not token:
            return []
        out: list[TextLine] = []
        for ln in lines:
            norm = self._norm_chars(ln.text)
            if token in norm and ("300" in norm or "BLK" in norm):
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
        post_timer = self._read_timer()
        if started and pre_timer is not None and post_timer is not None and abs(post_timer - pre_timer) < 5:
            # 点击前就已经在倒计时（该设施本来就在制造），不能算我们开工
            self.log("该设施本来就在制造中（倒计时未变化），跳过", "warning")
            return "already"
        if started:
            self.log("制造已开始（倒计时/中止按钮已出现）", "info")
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
    def open_department(self, department: str = "医疗部门", sub_tab: str = "收集品") -> bool:
        """从大厅打开部门(军需处)并切到指定部门/二级分类.

        大厅顶栏顺序（资料）：开始游戏/仓库/特战干员/部门/交易行/特勤处/改枪台。
        部门页结构：部门任务 / 赛季任务 / 军需处 -> 战斗/医疗/后勤/战术(+研发)部门 -> 二级分类。
        """
        for _ in range(6):
            scr = self.screen()
            if scr == "department":
                break
            if scr != "lobby":
                self.esc()
                continue
            if not self.s.click_text("部门", timeout=0.0):
                pt = A.ANCHORS["lobby"]["points"]["department_entry"]
                self.s.click_norm(*pt, tag="department_entry(anchor)")
            time.sleep(1.5)
        if self.screen() != "department":
            self.dump("open_department_fail")
            return False
        # 部分版本多一层"军需处"页签（没有就跳过）
        self.s.click_text("军需处", timeout=0.8)
        time.sleep(0.6)
        # 部门
        if not self.s.click_text(department, timeout=1.2):
            pt = A.ANCHORS["department"]["points"]["tabs"].get(department)
            if pt:
                self.s.click_norm(*pt, tag=f"tab={department}")
        time.sleep(0.8)
        # 二级分类：先点指定项，失败再依次试该部门其它分类
        candidates = [sub_tab] + [x for x in DEPARTMENT_SUBTABS.get(department, []) if x != sub_tab]
        for cand in candidates:
            if self.s.click_text(cand, timeout=0.8):
                time.sleep(0.7)
                return True
        pt = A.ANCHORS["department"]["points"]["sub_tabs"].get(sub_tab)
        if pt:
            self.s.click_norm(*pt, tag=f"subtab={sub_tab}")
            time.sleep(0.7)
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

    def _market_lines_in(self, roi: tuple[float, float, float, float]) -> list[TextLine]:
        """取当前帧里中心点落在归一化 ROI 内的 OCR 行."""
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
            # 真实交易行购买页有搜索框占位「请输入想要查找的商品」；Mock 同款文案。
            return any(k in joined for k in ("查找商品", "请输入", "商品列表", "单价", "总价"))
        return ("背包" in joined) or ("库存" in joined)

    def _market_ensure(self, tab: str = "buy") -> bool:
        """确保当前在交易行的指定 tab（购买/出售）."""
        want = "sell" if tab in ("sell", "出售", "上架") else "buy"
        if not self.open_market():
            return False
        if self._market_tab_ready(want):
            return True
        label = "购买" if want == "buy" else "出售"
        roi = A.ANCHORS["market"]["rois"]["tabs"]
        pt = A.ANCHORS["market"]["points"]["buy_tab" if want == "buy" else "sell_tab"]
        for _ in range(3):
            if not self._market_click(label, roi, tag=f"market_tab={label}", timeout=0.6):
                self.s.click_norm(*pt, tag=f"market_tab={label}(anchor)")
            time.sleep(0.9)
            if self._market_tab_ready(want):
                return True
        self.dump(f"market_tab_{want}_fail")
        return False

    def open_market(self) -> bool:
        """从大厅点顶栏「交易行」进入交易行；失败落盘截图."""
        for _ in range(8):
            scr = self.screen()
            if scr == "market":
                return True
            if scr == "lobby":
                clicked = self.s.click_text("交易行", timeout=0.0)
                if not clicked:
                    pt = A.ANCHORS["lobby"]["points"]["market_entry"]
                    self.s.click_norm(*pt, tag="market_entry(anchor)")
                    # 记录一次点击（便于测试断言"确实点了入口"）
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

    def market_find_item(self, name: str, max_scroll: int = 8,
                         tab: str = "buy") -> TextLine | None:
        """在交易行物品列表里模糊查找目标物品（OCR + 滚轮），结构参考 find_department_item."""
        if not self._market_ensure(tab):
            return None
        roi = A.ANCHORS["market"]["rois"]["list"]
        at = ((roi[0] + roi[2]) / 2.0, min(0.75, max(0.25, (roi[1] + roi[3]) / 2.0)))
        # 先滚回列表顶部：上一次查找失败会把列表留在底部，否则视口上方的目标永远找不到
        for _ in range(6):
            self.s.scroll(4, at=at)
            time.sleep(0.12)
        for _ in range(max_scroll + 1):
            hit = best_line(name, self._market_lines_in(roi), threshold=0.55)
            if hit is not None:
                return hit
            self.s.scroll(-4, at=at)
            time.sleep(0.45)
        return None

    def _market_unit_price(self) -> int | None:
        """读右侧详情里的单价（优先「单价/价格」行，其次取 ROI 内最大金额）."""
        roi = A.ANCHORS["market"]["rois"]["price"]
        lines = self._market_lines_in(roi)
        for i, ln in enumerate(lines):
            if "单价" in ln.text or "价格" in ln.text:
                v = parse_int(ln.text)
                if v and v > 0:
                    return v
                for other in lines[i + 1:i + 3]:
                    v = parse_int(other.text)
                    if v and v > 0:
                        return v
        best: int | None = None
        for ln in lines:
            v = parse_int(ln.text)
            if v and v > 100 and (best is None or v > best):
                best = v
        return best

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
                v = parse_int(ln.text)
                if v and v > 0:
                    return v
        best: int | None = None
        for ln in inside:
            v = parse_int(ln.text)
            if v and v > 100 and (best is None or v > best):
                best = v
        return best

    def _market_read_price_input(self) -> int | None:
        """读出售价格输入框里已输入的金额（用于回读校验）."""
        roi = A.ANCHORS["market"]["rois"]["price_input"]
        for ln in self._market_lines_in(roi):
            v = parse_int(ln.text)
            if v and v > 0:
                return v
        return None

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
        # 数量：优先「+」按钮点 qty-1 次，找不到用锚点
        if qty > 1:
            pt = self._market_qty_plus_point()
            for _ in range(qty - 1):
                if pt is not None:
                    self.s.click_norm(*pt, tag="market_qty_plus")
                else:
                    self.s.click_norm(*A.ANCHORS["market"]["points"]["qty_plus"],
                                      tag="market_qty_plus(anchor)")
                time.sleep(0.3)
        # 点「购买」（只点右下详情按钮区，避免点到顶部同名 tab）
        act_roi = A.ANCHORS["market"]["rois"]["detail_action"]
        if not self._market_click(r"^购买$", act_roi, "market_buy_button", timeout=0.8):
            self.s.click_norm(*A.ANCHORS["market"]["points"]["buy_button"],
                              tag="market_buy_button(anchor)")
        time.sleep(1.0)
        lines = self.s.read(force=True)
        if not (self.ocr.one(lines, "确认") or self.ocr.one(lines, "确定")):
            # 动画/网络延迟：等确认弹窗出现，但只等待文本，不重复点击
            if self.s.wait_for("确认|确定", timeout=2.5) is None:
                self.dump(f"market_buy_confirm_missing_{name}")
                return "failed"
            lines = self.s.read()
        confirm_total = self._market_popup_total(lines)
        if confirm_total is not None and max_total and confirm_total > max_total:
            self.log(f"确认弹窗总价 {confirm_total} 超过上限 {max_total}，取消", "warning")
            self._market_cancel_confirm()
            return "over_budget"
        if confirm_total is not None and confirm_total != total:
            self.dump(f"market_buy_total_mismatch_{confirm_total}_{total}")
            self._market_cancel_confirm()
            return "failed"
        guard_legacy_submit("S01", "buy", "market_buy",
                            dry_run=bool(getattr(self.s, "dry_run", True)))
        btn_roi = A.ANCHORS["market"]["rois"]["confirm_buttons"]
        if not self._market_click(r"^确认$", btn_roi, "market_confirm_ok", timeout=1.0):
            if not self._market_click(r"^确定$", btn_roi, "market_confirm_ok", timeout=1.0):
                self.s.click_norm(*A.ANCHORS["market"]["points"]["confirm"],
                                  tag="market_confirm_ok(anchor)")
        if self.s.wait_for("购买成功", timeout=6.0) is None:
            self.dump(f"market_buy_unconfirmed_{name}")
            return "failed"
        self.log(f"交易行购买成功: {name} x{qty} @ {price}", "info")
        return "bought"

    def market_sell(self, name: str, qty: int = 1, unit_price: int = 0, *,
                    min_unit_price: int = 0, allow: bool = False) -> str:
        """交易行上架出售.

        Returns: listed / not_found / failed / disabled / price_below_min
        风险控制：单价必须 > 0（拒绝 0 价挂单）；低于 ``min_unit_price`` 直接拒绝；
        输入后**回读校验**价格；本方法不自动改价，不连点。
        """
        if not allow:
            self.log("交易行出售未开启（safety.allow_market_sell=false），已跳过", "warning")
            return "disabled"
        qty = max(1, int(qty))
        unit_price = int(unit_price or 0)
        if unit_price <= 0:
            self.log("上架单价必须 > 0（拒绝 0 价挂单，避免手续费/保证金损失）", "error")
            self.dump("market_sell_bad_price")
            return "failed"
        if min_unit_price and unit_price < min_unit_price:
            self.log(f"上架单价 {unit_price} 低于最低价 {min_unit_price}，拒绝上架", "warning")
            return "price_below_min"
        if not self._market_ensure("sell"):
            self.dump("market_sell_nav_fail")
            return "failed"
        hit = self.market_find_item(name, tab="sell")
        if hit is None:
            self.dump(f"market_sell_not_found_{name}")
            return "not_found"
        assert self.s._frame is not None
        nx, ny = self.s._frame.ncenter(hit)
        self.s.click_norm(nx, ny, tag=f"market_sell_item={hit.text!r}")
        time.sleep(0.9)
        act_roi = A.ANCHORS["market"]["rois"]["detail_action"]
        if not self._market_click(r"^上架$", act_roi, "market_sell_list", timeout=0.8):
            self.s.click_norm(*A.ANCHORS["market"]["points"]["sell_button"],
                              tag="market_sell_list(anchor)")
        time.sleep(1.0)
        lines = self.s.read(force=True)
        if not (self.ocr.one(lines, "价格") or self.ocr.one(lines, "确认上架")
                or self.ocr.one(lines, "输入单价")):
            # 等上架表单出现（只等待文本，不重复点击「上架」）
            if self.s.wait_for("价格|确认上架|输入单价", timeout=2.0) is None:
                self.dump(f"market_sell_form_missing_{name}")
                return "failed"
        price_roi = A.ANCHORS["market"]["rois"]["price_input"]
        if not self._market_click("输入单价", price_roi, "market_price_input", timeout=0.6):
            self.s.click_norm(*A.ANCHORS["market"]["points"]["price_input"],
                              tag="market_price_input(anchor)")
        time.sleep(0.4)
        if not self.type_text_ascii(str(unit_price)):
            self.dump("market_sell_input_fail")
            return "failed"
        time.sleep(0.5)
        shown = self._market_read_price_input()
        self.log(f"上架价格输入框回读={shown}（目标 {unit_price}）")
        if shown is None:
            self.dump(f"market_sell_price_unreadable_{name}")
            return "failed"
        if shown != unit_price:
            self.dump(f"market_sell_price_mismatch_{shown}_{unit_price}")
            return "failed"
        if min_unit_price and shown < min_unit_price:
            self.log(f"回读单价 {shown} 低于最低价 {min_unit_price}，中止上架", "warning")
            return "price_below_min"
        guard_legacy_submit("S02", "sell", "market_sell",
                            dry_run=bool(getattr(self.s, "dry_run", True)))
        if not self._market_click("确认上架", act_roi, "market_sell_confirm", timeout=1.0):
            self.s.click_norm(*A.ANCHORS["market"]["points"]["confirm_sell"],
                              tag="market_sell_confirm(anchor)")
        if self.s.wait_for("上架成功", timeout=6.0) is None:
            self.dump(f"market_sell_unconfirmed_{name}")
            return "failed"
        self.log(f"交易行上架成功: {name} x{qty} @ {unit_price}", "info")
        return "listed"
