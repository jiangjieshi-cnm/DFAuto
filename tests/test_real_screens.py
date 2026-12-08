"""用 2026-11-14 用户提供的真实游戏截图（960x540）离线验证 flows 的界面判断逻辑.

覆盖：
  1. 特勤处总览：四个设施卡片状态识别（空闲中/倒计时）
  2. 设施详情（中转页）：is_facility_detail() 判定 + 右下「制造」按钮定位
无需真实游戏窗口，不发送任何键鼠。

用法: python tests/test_real_screens.py
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import cv2  # noqa: E402

from dfauto import anchors as A  # noqa: E402
from dfauto import ui_map  # noqa: E402
from dfauto.flows import GameFlows  # noqa: E402
from dfauto.ocr import Ocr, TextLine  # noqa: E402
from dfauto.session import Frame  # noqa: E402

REAL = ROOT / "_shots" / "real"


class FakeSession:
    """只读会话：喂一张截图，记录点击意图，不触碰真实窗口."""

    def __init__(self, img_path: Path) -> None:
        self.img = cv2.imread(str(img_path))
        assert self.img is not None, img_path
        self.ocr = Ocr()
        self.lines: list[TextLine] = self.ocr.read(self.img)
        h, w = self.img.shape[:2]
        self._frame = Frame(img=self.img, ts=time.time(), size=(w, h), lines=self.lines)
        self._frame.screen, self._frame.screen_score = ui_map.classify([ln.text for ln in self.lines])
        self.clicks: list[tuple[float, float, str]] = []
        self.dry_run = True
        self.cfg = {"automation": {"dry_run": True, "action_delay_ms": [0, 0],
                                   "click_jitter_px": 0, "max_actions_per_minute": 999}}
        self.stopped = threading.Event()
        self.win = None
        self.logs: list[str] = []

    # -- 会话接口 --
    def read(self, force: bool = False, roi=None, scale: float = 1.0):
        if roi is None and scale == 1.0:
            return self.lines
        # 与真实 GameSession 一致：ROI/缩放识别，坐标还原到整帧
        return self.ocr.read(self.img, roi=roi, scale=scale)

    def classify(self, force: bool = False) -> str:
        return self._frame.screen

    def screen(self) -> str:  # pragma: no cover
        return self._frame.screen

    def texts(self):
        return [ln.text for ln in self.lines]

    def click_norm(self, nx, ny, tag="", button="left") -> None:
        self.clicks.append((nx, ny, tag))

    def click_text(self, pattern, **kw) -> bool:
        hit = self.ocr.one(self.lines, pattern)
        if hit is None:
            return False
        nx, ny = hit.ncenter(*self._frame.size)
        self.clicks.append((nx, ny, f"text:{hit.text}"))
        return True

    def press(self, key: str) -> None:
        self.clicks.append((-1, -1, f"key:{key}"))

    def scroll(self, notches: int, at=None) -> None:
        self.scrolls = getattr(self, "scrolls", [])
        self.scrolls.append((notches, at))

    def wait_for(self, pattern, timeout=1.0, interval=0.2, min_score=0.45):
        return self.ocr.one(self.lines, pattern)

    def screenshot(self, tag: str):
        return None

    def _emit(self, msg: str, level: str = "info") -> None:
        self.logs.append(f"{level}: {msg}")


def main() -> int:
    passed = failed = 0

    # ---- 1. 特勤处总览：槽位状态 ----
    s = FakeSession(REAL / "overview_960.png")
    f = GameFlows(s)
    slots = {x.facility: x for x in f.scan_home_slots()}
    print("总览分类:", s._frame.screen, "槽位:", {k: (v.state, v.seconds_left) for k, v in slots.items()})
    ok = (slots.get("tech") and slots["tech"].state == "idle"
          and slots.get("workbench") and slots["workbench"].state == "working"
          and slots.get("pharmacy") and slots["pharmacy"].state == "working"
          and slots.get("armory") and slots["armory"].state == "working")
    print(f"{'PASS' if ok else 'FAIL'} 总览槽位：技术中心=空闲中，工作台/制药台/防具台=倒计时")
    passed += ok
    failed += not ok

    # ---- 1b. 特勤处总览：四台「已完工待领取」（2026-11-23 实机） ----
    # 完工卡片没有状态文字，只有「产物图 + 品名 + 金色边框」；旧逻辑全判 unknown
    # → 对账 hold → 10:30 那轮 0 领取。这张 1600x900 截图是当时现场。
    s1b = FakeSession(REAL / "overview_done_1600.png")
    f1b = GameFlows(s1b)
    slots1b = {x.facility: x for x in f1b.scan_home_slots()}
    ok = (len(slots1b) == 4
          and all(v.state == "done" for v in slots1b.values()))
    print(f"{'PASS' if ok else 'FAIL'} 完工待领取：四台都识别为 done "
          f"{ {k: v.state for k, v in slots1b.items()} }")
    passed += ok
    failed += not ok

    # ---- 2. 设施详情（中转页）----
    s2 = FakeSession(REAL / "facility_detail_960.png")
    f2 = GameFlows(s2)
    ok = f2.is_facility_detail()
    print(f"{'PASS' if ok else 'FAIL'} 设施详情页判定（screen={s2._frame.screen}）")
    passed += ok
    failed += not ok

    # 详情页上应能定位到右下「制造」
    hits = [ln for ln in s2.lines if ln.text.strip() == "制造"]
    if hits:
        nx, ny = hits[0].ncenter(*s2._frame.size)
        ok2 = nx > 0.60 and ny > 0.70
        print(f"{'PASS' if ok2 else 'FAIL'} 详情页「制造」按钮位置=({nx:.3f},{ny:.3f})（期望右下）")
    else:
        ok2 = False
        print("FAIL 详情页未 OCR 到「制造」")
    passed += ok2
    failed += not ok2

    # ---- 2b. 制造页（制药台实机截图）：右下角「收货」按钮识别 ----
    s3 = FakeSession(REAL / "production_pharmacy_960.png")
    f3 = GameFlows(s3)
    scr3 = s3._frame.screen
    kind, ln = f3.action_kind()
    ok = scr3 == "production" and kind in ("claim", "replenish", "craft")
    print(f"{'PASS' if ok else 'FAIL'} 制造页分类={scr3}，右下角主按钮 OCR={kind}"
          + (f"（{ln.text!r}）" if ln else ""))
    passed += ok
    failed += not ok

    # 固定坐标兜底：锚点必须落在按钮矩形内（实机按钮 x 0.80~0.94, y 0.84~0.92）
    ax, ay = A.ANCHORS["production"]["points"]["action"]
    ok = 0.79 <= ax <= 0.95 and 0.82 <= ay <= 0.94
    print(f"{'PASS' if ok else 'FAIL'} 主按钮固定坐标 ({ax:.3f},{ay:.3f}) 在实机按钮范围内")
    passed += ok
    failed += not ok

    # ---- 2c. 找不到配方时：滚轮必须落在左侧列表上（此前落在屏幕中间 → 列表不滚 → 卡死）----
    s4 = FakeSession(REAL / "production_armory_empty_958.png")
    f4 = GameFlows(s4)
    miss = not f4.select_recipe("GT5野战背包", max_scroll=1)
    scrolls = [sc for sc in getattr(s4, "scrolls", []) if sc[1] is not None]
    in_list = bool(scrolls) and all(
        0.03 <= at[0] <= 0.32 and 0.13 <= at[1] <= 0.96 for _n, at in scrolls)
    ok = miss and in_list and any("没有" in m for m in s4.logs)
    print(f"{'PASS' if ok else 'FAIL'} 配方不在列表时滚动落点在列表上={in_list}，"
          f"且明确报 skip（调用 {len(scrolls)} 次滚轮）")
    passed += ok
    failed += not ok

    # ---- 3. 总览卡片点击坐标（用锚点应落在卡片内）----
    ok3 = True
    for fac in ("tech", "workbench", "pharmacy", "armory"):
        x, y = A.ANCHORS["specops_home"]["points"][fac]
        r = A.ANCHORS["specops_home"]["rois"][fac]
        if not (r[0] <= x <= r[2] and r[1] <= y <= r[3]):
            ok3 = False
            print(f"  FAIL 锚点 {fac} {x,y} 不在卡片 {r} 内")
    print(f"{'PASS' if ok3 else 'FAIL'} 总览设施锚点落在卡片范围内")
    passed += ok3
    failed += not ok3

    print(f"\n{passed}/{passed + failed} passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
