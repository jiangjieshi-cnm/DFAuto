# -*- coding: utf-8 -*-
"""离线 Mock 游戏界面：`三角洲行动-MOCK`.

用途
----
在没有真实游戏（且绝不触碰真实游戏进程）的情况下，替代《三角洲行动》特勤处界面，
用来端到端验证「截图 → OCR → 界面识别 → 点击 → 状态流转」整条链路。

实现
----
* tkinter 单窗口（默认 960x540，可设 1920x1080），标题固定 ``三角洲行动-MOCK``。
* 纯黑/深色背景，所有中文元素用 PIL ``ImageFont.truetype("C:/Windows/Fonts/msyh.ttc")``
  绘制到 PIL Image，再贴到 Canvas 上（字体可控、可复用同一套绘制代码做截图分析）。
* 元素位置取自 ``dfauto.anchors`` 的归一化坐标（同一套 0..1 客户区坐标），
  保证 ``flows`` 里的锚点点击能命中。
* Canvas ``<Button-1>`` 用 **归一化坐标** 判定命中区域并切换状态重绘；
  ``<Escape>`` 返回上一级；``<MouseWheel>`` 滚动配方列表。
* 进程普通权限（Medium 完整性），窗口置顶（topmost），保证截图/前台化可靠。
* 线程安全编程接口（``start()`` + ``call()/inject_*``），供 ``test_e2e_mock.py`` 在
  主线程驱动、而 tkinter mainloop 在后台线程运行。

独立运行（人工看）::

    python tests/mock_game.py                 # 960x540
    python tests/mock_game.py --size 1920x1080

界面状态机
----------
    lobby ──[特勤处]──> specops_home ──[设施卡片]──> production
                                                      ├─[生产]      -> 设施进入倒计时
                                                      ├─[一键补齐]  -> replenish 弹窗
                                                      ├─[领取]      -> collect 弹窗
                                                      └─[中止]      -> 设施空闲
    lobby ──[部门]──> department ──[一键补齐]──> collect 弹窗
    lobby ──[交易行]──> market ──[购买 tab]──> 选物品 -> 「购买」 -> 确认订单弹窗 -> 购买成功
                                └─[出售 tab]──> 选背包物品 -> 「上架」 -> 键盘输入价格
                                                -> 「确认上架」 -> 上架成功
    ESC: production -> specops_home -> lobby；market -> lobby；弹窗 -> 关闭弹窗
"""
from __future__ import annotations

import argparse
import pathlib
import queue
import random
import sys
import threading
import time
import tkinter as tk

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from PIL import Image, ImageDraw, ImageFont, ImageTk  # noqa: E402

from dfauto import anchors as A  # noqa: E402

TITLE = "三角洲行动-MOCK"
FONT_PATH = "C:/Windows/Fonts/msyh.ttc"

# ---------------------------------------------------------------- 颜色
BG = (14, 18, 24)
PANEL = (28, 34, 44)
PANEL2 = (38, 46, 58)
PANEL_HL = (58, 70, 88)
BORDER = (74, 88, 104)
FG = (236, 239, 242)
DIM = (150, 160, 172)
FAINT = (96, 106, 120)
ACCENT = (232, 184, 92)
GREEN = (120, 220, 150)
RED = (232, 104, 104)
BTN = (58, 96, 140)
BTN_HL = (78, 126, 180)

# ---------------------------------------------------------------- 数据
FACILITY_KEYS = ["tech", "workbench", "pharmacy", "armory"]

RECIPES = [
    "5.56x45mm M995",
    "4.6x30mm AP SX",
    ".45 ACP Super",
    "9x19mm PBP",
    "7.62x39mm AP",
    "5.45x39mm BS",
    "12.7x55mm PS12",
    "6.8x43mm SPC",
    ".300 BLK TTV",
    ".338 Lapua AP",
    "7.62x51mm M61",
    "5.8x42mm DBP",
]
# 列表可见行数 / 行高（归一化）
LIST_FIRST_CY = 0.2306
LIST_ROW_H = 0.1056
LIST_VISIBLE = 7
LIST_MAX_OFFSET = max(0, len(RECIPES) - LIST_VISIBLE)

MATERIALS = [
    ("高级燃料", 2),
    ("初级子弹生产零件", 1),
    ("低级燃料", 3),
    ("角磨机", 1),
]

DEPT_TABS = ["战斗部门", "医疗部门", "后勤部门", "战术部门", "研发部门"]
DEPT_SUBS = ["药品", "收集品", "材料箱", "医药箱", "特殊道具"]
DEPT_ITEMS = [
    "高级燃料", "燃油", "中级子弹生产零件", "海盗弯刀",
    "盒装挂耳咖啡", "钛合金", "防弹陶瓷", "高分子布料",
    "工具箱", "机械工蜂模型", "火药", "精密零件",
]
DEPT_PRICE = 25614          # 25,614
REPLENISH_TOTAL = 252027    # 252,027

# ---------------------------------------------------------------- 交易行（Mock）
# 购买 tab：名称 + 单价（高级燃料故意定价 93,000，便于验证「单价上限拦截」）
MARKET_BUY_ITEMS: list[tuple[str, int]] = [
    ("高级燃料", 93000),
    ("航天冷却剂", 344000),
    (".300 BLK TTV", 19000),
    ("角磨机", 52000),
    ("钛合金", 8800),
    ("防弹陶瓷", 26500),
    ("高分子布料", 12400),
    ("精密零件", 41000),
    ("火药", 3200),
    ("工具箱", 17600),
    ("机械工蜂模型", 68000),
    ("盒装挂耳咖啡", 4200),
    ("海盗弯刀", 3900),
]
# 出售 tab：背包物品（名称 + 库存数量）
MARKET_SELL_ITEMS: list[tuple[str, int]] = [
    (".300 BLK TTV", 120),
    ("高级燃料", 6),
    ("钛合金", 40),
    ("防弹陶瓷", 12),
    ("高分子布料", 25),
    ("精密零件", 8),
    ("火药", 60),
    ("角磨机", 2),
    ("工具箱", 3),
    ("机械工蜂模型", 1),
]
MARKET_ROW_FIRST = 0.235    # 第一行中心 y（归一化）
MARKET_ROW_H = 0.083        # 行高
MARKET_VISIBLE = 8          # 可见行数
MARKET_SEARCH_PLACEHOLDER = "请输入想要查找的商品"   # 真实交易行搜索框占位文案（也是 tab 判据）



class MockGame:
    """可编程的 Mock 游戏窗口（tkinter 线程 + 线程安全命令队列）."""

    def __init__(self, width: int = 960, height: int = 540, seed: int | None = None,
                 topmost: bool = True, start_state: str = "lobby") -> None:
        self.width = int(width)
        self.height = int(height)
        self.scale = self.height / 540.0
        self.topmost = topmost
        self._rng = random.Random(seed)
        self._cmd_q: "queue.Queue" = queue.Queue()
        self._ready = threading.Event()
        self._closed = threading.Event()
        self._thread: threading.Thread | None = None
        self._root: tk.Tk | None = None
        self._canvas: tk.Canvas | None = None
        self._photo = None
        self._fonts: dict[int, ImageFont.FreeTypeFont] = {}
        self._clicks: list[dict] = []
        self._last_xy = (0.5, 0.5)
        self._startup_error: BaseException | None = None

        # ---- 状态机模型 ----
        self.state = start_state
        self.popup: str | None = None           # None | replenish | collect
        self.facility: str | None = None
        self.recipe: str | None = None
        self.scroll = 0
        self.materials_ok = False               # False: 点"生产"变"一键补齐"
        self.department = "医疗部门"
        self.sub_tab = "特殊道具"
        self.dept_item: str | None = None
        self.collect_note = "获得物品 奖励"
        # ---- 交易行模型 ----
        self.market_tab = "buy"                  # buy / sell
        self.market_item: str | None = None      # 当前选中的物品名
        self.market_qty = 1                      # 购买数量
        self.market_scroll: dict[str, int] = {"buy": 0, "sell": 0}
        self.market_note = ""                    # "购买成功" / "上架成功" 提示
        self.market_listing: dict | None = None  # {"item": str, "price": str} 上架表单
        self.market_pending: tuple | None = None  # (kind, name, qty, unit_price) 待确认
        self.market_bought: list[dict] = []
        self.market_listed: list[dict] = []
        # 四个设施槽位：state / remaining
        states = {f: self._rng.choice(["idle", "working", "done"]) for f in FACILITY_KEYS}
        states["workbench"] = "idle"            # 工作台保持空闲，便于走"制造"流程
        if "done" not in states.values():
            states["tech"] = "done"
        if "working" not in states.values():
            states["pharmacy"] = "working"
        self.slots: dict[str, dict] = {
            f: {"state": states[f], "remaining": 28790 if states[f] == "working" else None}
            for f in FACILITY_KEYS
        }

    # ============================================================ 生命周期
    def start(self, timeout: float = 20.0) -> "MockGame":
        """后台线程创建窗口并进入 mainloop（供自动化测试驱动）."""
        self._thread = threading.Thread(target=self._run_tk, name="mock-game", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            raise RuntimeError("Mock 窗口启动超时")
        if self._startup_error is not None:
            raise RuntimeError(f"Mock 窗口创建失败: {self._startup_error!r}") from self._startup_error
        if self._root is None:
            raise RuntimeError("Mock 窗口创建失败")
        return self

    def run(self) -> None:
        """前台独立运行（人工看界面），阻塞直到关窗."""
        self._run_tk()

    def close(self, timeout: float = 8.0) -> None:
        """销毁窗口并等待 tk 线程退出（可重复调用）."""
        if self._closed.is_set():
            return
        try:
            if self._root is not None:
                # 关键：destroy 与 tkinter 对象引用清空都在 tk 线程内完成，
                # 否则退出时主线程释放 Tk 对象会触发 Tcl_AsyncDelete 崩溃。
                self.call(self._teardown_in_tk, timeout=timeout)
        except Exception:  # noqa: BLE001
            pass
        if self._thread is not None:
            self._thread.join(timeout)

    def _teardown_in_tk(self) -> None:
        """在 tk 线程内销毁窗口并清空所有 tkinter 引用."""
        root = self._root
        self._root = None
        self._canvas = None
        self._photo = None
        if root is not None:
            try:
                root.destroy()
            except tk.TclError:
                pass

    @property
    def is_closed(self) -> bool:
        return self._closed.is_set()

    def _run_tk(self) -> None:
        try:
            root = tk.Tk()
            root.title(TITLE)
            # 大于屏幕可用区域时（例如 1920x1080 客户区 + 边框），改用无边框窗口铺满左上角，
            # 保证客户区完整落在屏幕内（否则截图会有黑边、OCR 会漏读底部按钮）。
            sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
            if self.width >= sw or self.height >= sh - 60:
                root.overrideredirect(True)
                root.geometry(f"{self.width}x{self.height}+0+0")
            else:
                root.geometry(f"{self.width}x{self.height}+16+56")
            root.resizable(False, False)
            root.configure(bg="#0e1218")
            canvas = tk.Canvas(root, width=self.width, height=self.height,
                               highlightthickness=0, bg="#0e1218")
            canvas.pack(fill="both", expand=True)
            canvas.bind("<Button-1>", self._on_click)
            canvas.bind("<MouseWheel>", self._on_wheel)
            root.bind("<Escape>", self._on_escape)
            root.bind("<Key>", self._on_key)
            if self.topmost:
                root.attributes("-topmost", True)
            root.update_idletasks()
            try:
                root.focus_force()
            except tk.TclError:
                pass
            self._root = root
            self._canvas = canvas
            self._redraw()
            self._ready.set()
            root.after(25, self._poll)
            root.mainloop()
        except Exception as exc:  # noqa: BLE001
            print(f"[mock] 窗口异常: {exc!r}", file=sys.stderr)
            self._startup_error = exc
            self._ready.set()
        finally:
            # 所有 tkinter 引用只在 tk 线程内清理（防止退出时主线程释放 Tk 对象崩溃）
            self._root = None
            self._canvas = None
            self._photo = None
            self._closed.set()

    # ------------------------------------------------------------ 命令队列
    def _poll(self) -> None:
        """tk 线程内执行外部投递的命令（避免跨线程直接调 tkinter）."""
        if self._root is None:
            return
        try:
            while True:
                fn, box, ev = self._cmd_q.get_nowait()
                try:
                    box["val"] = fn()
                except BaseException as exc:  # noqa: BLE001
                    box["err"] = exc
                finally:
                    ev.set()
        except queue.Empty:
            pass
        if self._root is None:
            return
        try:
            self._root.after(25, self._poll)
        except tk.TclError:
            pass

    def call(self, fn, timeout: float = 15.0):
        """在 tk 线程执行 fn 并同步取回结果（线程安全）."""
        box: dict = {}
        ev = threading.Event()
        self._cmd_q.put((fn, box, ev))
        if not ev.wait(timeout):
            raise TimeoutError("Mock 命令执行超时")
        if "err" in box:
            raise box["err"]
        return box.get("val")

    # ============================================================ 编程接口
    def snapshot(self) -> dict:
        """当前状态快照（测试断言用）."""
        return self.call(lambda: {
            "state": self.state,
            "popup": self.popup,
            "facility": self.facility,
            "recipe": self.recipe,
            "action": self._action(),
            "slots": {f: dict(v) for f, v in self.slots.items()},
            "scroll": self.scroll,
            "materials_ok": self.materials_ok,
            "department": self.department,
            "sub_tab": self.sub_tab,
            "dept_item": self.dept_item,
            "market_tab": self.market_tab,
            "market_item": self.market_item,
            "market_qty": self.market_qty,
            "market_scroll": dict(self.market_scroll),
            "market_note": self.market_note,
            "market_listing": dict(self.market_listing) if self.market_listing else None,
            "market_bought": [dict(x) for x in self.market_bought],
            "market_listed": [dict(x) for x in self.market_listed],
            "click_count": len(self._clicks),
            "recent_clicks": [dict(c) for c in self._clicks[-10:]],
        })

    def click_log(self) -> list[dict]:
        return self.call(lambda: [dict(c) for c in self._clicks])

    def set_materials(self, ok: bool = True) -> None:
        """切换 Mock 里的材料储备（False=点生产按钮显示"一键补齐"）."""
        self.call(lambda: self._set_materials_inner(ok))

    def _set_materials_inner(self, ok: bool) -> None:
        self.materials_ok = bool(ok)
        self._redraw()

    def inject_click_norm(self, nx: float, ny: float) -> None:
        """注入一次"画布点击"（归一化坐标）——模拟真实鼠标点击 Canvas."""
        def fn() -> None:
            x = int(round(nx * self.width))
            y = int(round(ny * self.height))
            x = max(0, min(self.width - 1, x))
            y = max(0, min(self.height - 1, y))
            self._canvas.event_generate("<Button-1>", x=x, y=y, when="now")
            self._root.update_idletasks()

        self.call(fn)

    def inject_key(self, key: str = "Escape") -> None:
        """注入一次按键（只用于 Mock 自己）。"""
        def fn() -> None:
            self._root.event_generate(f"<{key}>", when="now")
            self._root.update_idletasks()

        self.call(fn)

    def inject_char(self, ch: str) -> None:
        """注入一次字符按键（数字/字母；交易行价格输入用）."""
        def fn() -> None:
            self._root.event_generate("<KeyPress>", keysym=str(ch), when="now")
            self._root.update_idletasks()

        self.call(fn)

    def inject_wheel(self, delta: int) -> None:
        """注入一次滚轮事件（delta: 120 向上 / -120 向下）."""
        def fn() -> None:
            x = int(self._last_xy[0] * self.width)
            y = int(self._last_xy[1] * self.height)
            self._canvas.event_generate("<MouseWheel>", delta=delta, x=x, y=y, when="now")
            self._root.update_idletasks()

        self.call(fn)

    def _set_materials(self, ok: bool) -> None:  # pragma: no cover - 兼容旧调用
        self.set_materials(ok)

    # ============================================================ 事件处理
    def _on_click(self, event: "tk.Event") -> None:
        nx = event.x / float(self.width)
        ny = event.y / float(self.height)
        self._last_xy = (nx, ny)
        self._dispatch(nx, ny)

    def _on_wheel(self, event: "tk.Event") -> None:
        if self.popup:
            return
        notches = int(event.delta / 120) if event.delta else 0
        if notches == 0:
            return
        step = abs(notches)
        if self.state == "production":
            self.scroll = max(0, min(LIST_MAX_OFFSET, self.scroll + (step if notches < 0 else -step)))
            self._redraw()
        elif self.state == "market":
            if self.market_listing is not None:
                return
            tab = self.market_tab
            items = self._market_items()
            max_off = max(0, len(items) - MARKET_VISIBLE)
            cur = int(self.market_scroll.get(tab, 0))
            self.market_scroll[tab] = max(0, min(max_off, cur + (step if notches < 0 else -step)))
            self._redraw()

    def _on_escape(self, _event=None) -> None:
        if self.popup == "market_confirm":
            self.popup = None
            self.market_pending = None
        elif self.popup is not None:
            self.popup = None
        elif self.state == "market":
            if self.market_listing is not None:
                self.market_listing = None       # 先取消上架表单
            else:
                self.state = "lobby"             # 交易行 ESC 返回大厅
        elif self.state == "production":
            self.state = "specops_home"
            self.facility = None
        elif self.state == "facility_detail":
            self.state = "specops_home"
            self.facility = None
        elif self.state in ("specops_home", "department"):
            self.state = "lobby"
        self._redraw()

    def _on_key(self, event: "tk.Event") -> None:
        """交易行出售价格输入：数字键盘输入的字符追加到价格框."""
        if self.popup is not None or self.state != "market" or self.market_listing is None:
            return
        ch = getattr(event, "char", "") or ""
        if ch.isdigit():
            if len(self.market_listing["price"]) < 9:
                self.market_listing["price"] += ch
                self._redraw()

    # ------------------------------------------------------------ 命中与动作
    # ------------------------------------------------------------ 交易行辅助
    def _market_items(self) -> list[tuple[str, int]]:
        return MARKET_BUY_ITEMS if self.market_tab == "buy" else MARKET_SELL_ITEMS

    def _market_scroll_of(self, tab: str | None = None) -> int:
        return int(self.market_scroll.get(tab or self.market_tab, 0))

    def _market_row_rect(self, i: int) -> tuple[float, float, float, float]:
        cy = MARKET_ROW_FIRST + i * MARKET_ROW_H
        return (0.040, cy - 0.037, 0.460, cy + 0.037)

    def _market_action_rect(self) -> tuple[float, float, float, float]:
        return (0.790, 0.855, 0.945, 0.925)

    def _market_regions(self) -> list[tuple[str, tuple[float, float, float, float]]]:
        out: list[tuple[str, tuple[float, float, float, float]]] = []
        for label, key in (("buy", "buy_tab"), ("sell", "sell_tab")):
            x, y = A.ANCHORS["market"]["points"][key]
            out.append((f"market_tab_{label}", (x - 0.055, y - 0.028, x + 0.055, y + 0.028)))
        items = self._market_items()
        off = self._market_scroll_of()
        for i in range(MARKET_VISIBLE):
            idx = off + i
            if idx >= len(items):
                break
            out.append((f"market_item_{idx}", self._market_row_rect(i)))
        if self.market_listing is not None:
            out.append(("market_price_box", (0.510, 0.280, 0.950, 0.390)))
            out.append(("market_sell_cancel", (0.600, 0.855, 0.720, 0.925)))
            out.append(("market_sell_confirm", self._market_action_rect()))
        elif self.market_tab == "buy" and self.market_item is not None:
            qmin = A.ANCHORS["market"]["points"]["qty_minus"]
            qplus = A.ANCHORS["market"]["points"]["qty_plus"]
            out.append(("market_qty_minus",
                        (qmin[0] - 0.022, qmin[1] - 0.025, qmin[0] + 0.022, qmin[1] + 0.025)))
            out.append(("market_qty_plus",
                        (qplus[0] - 0.022, qplus[1] - 0.025, qplus[0] + 0.022, qplus[1] + 0.025)))
            out.append(("market_buy_button", self._market_action_rect()))
        elif self.market_tab == "sell" and self.market_item is not None:
            out.append(("market_sell_list", self._market_action_rect()))
        return out

    def _regions(self) -> list[tuple[str, tuple[float, float, float, float]]]:
        """当前状态下的可点击区域（归一化 x0,y0,x1,y1）——按绘制顺序，后绘制优先."""
        out: list[tuple[str, tuple[float, float, float, float]]] = []
        if self.popup == "market_confirm":
            return [
                ("market_confirm_cancel", (0.400, 0.675, 0.480, 0.735)),
                ("market_confirm_ok", (0.520, 0.675, 0.600, 0.735)),
            ]
        if self.popup == "replenish":
            return [
                ("replenish_cancel", (0.30, 0.665, 0.42, 0.735)),
                ("replenish_buy", (0.44, 0.665, 0.56, 0.735)),
            ]
        if self.popup == "collect":
            return [("collect_dismiss", (0.40, 0.915, 0.60, 0.998))]
        if self.state == "lobby":
            return [
                ("specops_entry", (0.3625, 0.0227, 0.5125, 0.0787)),
                ("department_entry", (0.575, 0.022, 0.665, 0.078)),
                ("market_entry", (0.665, 0.022, 0.775, 0.078)),
                ("start_battle", (0.795, 0.866, 0.965, 0.926)),
            ]
        if self.state == "specops_home":
            out = [(f"facility_{f}", self._facility_rect(f)) for f in FACILITY_KEYS]
            return out
        if self.state == "facility_detail":
            # 真实游戏：点设施卡片先进入 3D 房间预览页，右下角绿色「制造」才进配方页
            return [("detail_make", (0.700, 0.775, 0.930, 0.895))]
        if self.state == "market":
            return self._market_regions()
        if self.state == "production":
            for i in range(LIST_VISIBLE):
                idx = self.scroll + i
                if idx >= len(RECIPES):
                    break
                cy = LIST_FIRST_CY + i * LIST_ROW_H
                out.append((f"recipe_{idx}", (0.046, cy - 0.048, 0.300, cy + 0.048)))
            out.append(("production_action", (0.825, 0.845, 0.985, 0.925)))
            return out
        if self.state == "department":
            for name in DEPT_TABS:
                x, y = A.ANCHORS["department"]["points"]["tabs"][name]
                out.append((f"dept_tab_{name}", (x - 0.031, y - 0.022, x + 0.031, y + 0.022)))
            for name in DEPT_SUBS:
                x, y = A.ANCHORS["department"]["points"]["sub_tabs"][name]
                out.append((f"dept_sub_{name}", (x - 0.028, y - 0.020, x + 0.028, y + 0.020)))
            for i, _name in enumerate(DEPT_ITEMS):
                out.append((f"dept_item_{i}", self._item_rect(i)))
            out.append(("dept_buy", (0.755, 0.820, 0.985, 0.895)))
            return out
        return out

    def _dispatch(self, nx: float, ny: float) -> str | None:
        hit = None
        for name, (x0, y0, x1, y1) in reversed(self._regions()):
            if x0 <= nx <= x1 and y0 <= ny <= y1:
                hit = name
                break
        self._clicks.append({
            "nx": round(nx, 4), "ny": round(ny, 4),
            "state_before": self.state, "popup_before": self.popup, "hit": hit,
        })
        if hit is not None:
            self._handle(hit)
            self._redraw()
        return hit

    def _handle(self, name: str) -> None:
        if name == "specops_entry":
            self.state = "specops_home"
        elif name == "department_entry":
            self.state = "department"
        elif name == "market_entry":
            self.state = "market"
            self.popup = None
            self.market_tab = "buy"
            self.market_item = None
            self.market_qty = 1
            self.market_note = ""
            self.market_listing = None
            self.market_scroll = {"buy": 0, "sell": 0}
        elif name == "market_tab_buy":
            self.market_tab = "buy"
            self.market_item = None
            self.market_qty = 1
            self.market_listing = None
            self.market_note = ""
        elif name == "market_tab_sell":
            self.market_tab = "sell"
            self.market_item = None
            self.market_qty = 1
            self.market_listing = None
            self.market_note = ""
        elif name.startswith("market_item_"):
            idx = int(name[len("market_item_"):])
            items = self._market_items()
            if 0 <= idx < len(items):
                self.market_item = items[idx][0]
                self.market_qty = 1
        elif name == "market_qty_plus":
            if self.market_tab == "buy" and self.market_item is not None:
                self.market_qty = min(99, self.market_qty + 1)
        elif name == "market_qty_minus":
            if self.market_tab == "buy" and self.market_item is not None:
                self.market_qty = max(1, self.market_qty - 1)
        elif name == "market_buy_button":
            self._do_market_buy_click()
        elif name == "market_sell_list":
            self._do_market_sell_list_click()
        elif name == "market_price_box":
            pass                                    # Mock 无需额外聚焦状态
        elif name == "market_sell_confirm":
            self._do_market_sell_confirm()
        elif name == "market_sell_cancel":
            self.market_listing = None
        elif name == "market_confirm_ok":
            self._do_market_confirm(True)
        elif name == "market_confirm_cancel":
            self._do_market_confirm(False)
        elif name.startswith("facility_"):
            # 两段式：卡片 -> 设施详情（中转页）-> 绿色「制造」-> 配方页
            self.state = "facility_detail"
            self.facility = name.split("_", 1)[1]
            self.popup = None
        elif name == "detail_make":
            self._open_production(self.facility)
        elif name.startswith("recipe_"):
            self.recipe = RECIPES[int(name.split("_", 1)[1])]
        elif name == "production_action":
            self._do_production_action()
        elif name == "replenish_cancel":
            self.popup = None
        elif name == "replenish_buy":
            self.materials_ok = True
            self.popup = "collect"
            self.collect_note = "获得物品 奖励"
        elif name == "collect_dismiss":
            self.popup = None
        elif name.startswith("dept_tab_"):
            self.department = name[len("dept_tab_"):]
        elif name.startswith("dept_sub_"):
            self.sub_tab = name[len("dept_sub_"):]
        elif name.startswith("dept_item_"):
            self.dept_item = DEPT_ITEMS[int(name[len("dept_item_"):])]
        elif name == "dept_buy":
            self.popup = "collect"
            self.collect_note = "获得物品 奖励"

    # ------------------------------------------------------------ 交易行动作
    def _market_buy_price(self, name: str) -> int:
        return dict(MARKET_BUY_ITEMS).get(name, 0)

    def _do_market_buy_click(self) -> None:
        if self.market_tab != "buy" or self.market_item is None:
            return
        price = self._market_buy_price(self.market_item)
        if price <= 0:
            return
        self.market_pending = ("buy", self.market_item, self.market_qty, price)
        self.popup = "market_confirm"

    def _do_market_confirm(self, ok: bool) -> None:
        pending = self.market_pending
        self.popup = None
        self.market_pending = None
        if not ok or pending is None:
            return
        _kind, name, qty, price = pending
        self.market_bought.append({
            "name": name, "qty": qty, "unit_price": price, "total": price * qty,
        })
        self.market_note = "购买成功"
        self.market_qty = 1

    def _do_market_sell_list_click(self) -> None:
        if self.market_tab != "sell" or self.market_item is None:
            return
        self.market_listing = {"item": self.market_item, "price": ""}
        self.market_note = ""

    def _do_market_sell_confirm(self) -> None:
        if self.market_listing is None:
            return
        raw = str(self.market_listing.get("price") or "")
        if not raw.isdigit() or int(raw) <= 0:
            return                                   # 无有效价格不确认（Mock 拒绝 0 价挂单）
        name = self.market_listing["item"]
        price = int(raw)
        qty = dict(MARKET_SELL_ITEMS).get(name, 1)
        self.market_listed.append({"name": name, "qty": qty, "unit_price": price})
        self.market_note = "上架成功"
        self.market_listing = None

    def _open_production(self, facility: str) -> None:
        self.state = "production"
        self.facility = facility
        self.recipe = None
        self.scroll = 0
        self.popup = None

    def _action(self) -> str | None:
        """主按钮语义：claim / abort / craft / replenish（无按钮返回 None）."""
        if self.popup is not None:
            return None
        if self.state != "production" or not self.facility:
            return None
        slot = self.slots[self.facility]
        if slot["state"] == "done":
            return "claim"
        if slot["state"] == "working":
            return "abort"
        if self.recipe is None:
            return "craft"
        return "craft" if self.materials_ok else "replenish"

    def _do_production_action(self) -> None:
        act = self._action()
        if act is None or not self.facility:
            return
        slot = self.slots[self.facility]
        if act == "claim":
            slot["state"] = "idle"
            slot["remaining"] = None
            self.popup = "collect"
            self.collect_note = f"{self.recipe or '产物'} 已领取"
        elif act == "craft":
            slot["state"] = "working"
            slot["remaining"] = 28790
        elif act == "replenish":
            self.popup = "replenish"
        elif act == "abort":
            slot["state"] = "idle"
            slot["remaining"] = None

    # ============================================================ 绘制
    def _font(self, size: float) -> ImageFont.FreeTypeFont:
        px = max(8, int(round(size * self.scale)))
        if px not in self._fonts:
            self._fonts[px] = ImageFont.truetype(FONT_PATH, px)
        return self._fonts[px]

    def _t(self, d: ImageDraw.ImageDraw, xy, text: str, size: float = 16,
           fill=FG, anchor: str = "mm") -> None:
        d.text(xy, text, font=self._font(size), fill=fill, anchor=anchor)

    def _button(self, d: ImageDraw.ImageDraw, rect, text: str, size: float = 17,
                fill=BTN, fg=FG) -> None:
        W, H = self.width, self.height
        x0, y0, x1, y1 = rect
        d.rounded_rectangle((x0 * W, y0 * H, x1 * W, y1 * H), radius=int(6 * self.scale),
                            fill=fill, outline=BORDER, width=max(1, int(1 * self.scale)))
        self._t(d, ((x0 + x1) / 2 * W, (y0 + y1) / 2 * H), text, size, fill=fg)

    def _panel(self, d: ImageDraw.ImageDraw, rect, fill=PANEL, outline=BORDER) -> None:
        W, H = self.width, self.height
        x0, y0, x1, y1 = rect
        d.rounded_rectangle((x0 * W, y0 * H, x1 * W, y1 * H),
                            radius=int(8 * self.scale), fill=fill,
                            outline=outline, width=max(1, int(self.scale)))

    def _facility_rect(self, fac: str):
        return A.ANCHORS["specops_home"]["rois"][fac]

    def _item_rect(self, i: int):
        r, c = divmod(i, 4)
        x0 = 0.035 + c * 0.17125
        y0 = 0.160 + r * 0.19333
        return (x0, y0, x0 + 0.17125, y0 + 0.19333)

    def _redraw(self) -> None:
        W, H = self.width, self.height
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        if self.state == "lobby":
            self._draw_lobby(d)
        elif self.state == "specops_home":
            self._draw_specops_home(d)
        elif self.state == "production":
            self._draw_production(d)
        elif self.state == "facility_detail":
            self._draw_facility_detail(d)
        elif self.state == "department":
            self._draw_department(d)
        elif self.state == "market":
            self._draw_market(d)
        else:
            self._t(d, (W / 2, H / 2), f"unknown state: {self.state}", 20, fill=RED)
        if self.popup is not None:
            # 弹窗：先压暗底层（真实游戏弹窗会 dim 背景；压暗也能避免 OCR 误读底层文字）
            base = img.convert("RGBA")
            overlay = Image.new("RGBA", (W, H), (3, 4, 7, 232))
            img = Image.alpha_composite(base, overlay).convert("RGB")
            d = ImageDraw.Draw(img)
            if self.popup == "replenish":
                self._draw_replenish(d)
            elif self.popup == "collect":
                self._draw_collect(d)
            elif self.popup == "market_confirm":
                self._draw_market_confirm(d)
        if self._root is not None:
            self._photo = ImageTk.PhotoImage(img)
            self._canvas.delete("all")
            self._canvas.create_image(0, 0, anchor="nw", image=self._photo)
            self._canvas.update_idletasks()

    # ------------------------------------------------------------ lobby
    def _draw_lobby(self, d: ImageDraw.ImageDraw) -> None:
        W, H = self.width, self.height
        d.text((int(10 * self.scale), int(8 * self.scale)), "MOCK", font=self._font(11),
               fill=FAINT, anchor="la")
        self._t(d, (W / 2, H * 0.30), "三角洲行动", 30, fill=FG)
        self._t(d, (W / 2, H * 0.38), "离线 Mock 大厅", 15, fill=DIM)
        # 顶部入口（锚点）
        sx, sy = A.ANCHORS["lobby"]["points"]["specops_entry"]
        self._button(d, (0.3625, 0.0227, 0.5125, 0.0787), "特勤处", 17)
        dx, dy = A.ANCHORS["lobby"]["points"]["department_entry"]
        self._button(d, (0.575, 0.022, 0.665, 0.078), "部门", 15)
        mx, my = A.ANCHORS["lobby"]["points"]["market_entry"]
        self._button(d, (0.665, 0.022, 0.775, 0.078), "交易行", 15)
        # 右下"行前备战"（大厅稳定探针）
        self._button(d, (0.795, 0.866, 0.965, 0.926), "行前备战", 18, fill=BTN_HL)

    # ------------------------------------------------------------ specops home
    def _draw_specops_home(self, d: ImageDraw.ImageDraw) -> None:
        W, H = self.width, self.height
        # 左上"升级制造"探针（DeltaCrafting probe roi 0.06,0.075,0.14,0.07）
        self._button(d, (0.058, 0.078, 0.212, 0.145), "升级制造", 14, fill=PANEL2, fg=ACCENT)
        self._t(d, (W * 0.5, H * 0.055), "特勤处", 18, fill=FG)
        for fac in FACILITY_KEYS:
            x0, y0, x1, y1 = self._facility_rect(fac)
            px, py = A.ANCHORS["specops_home"]["points"][fac]
            d.rounded_rectangle((x0 * W, y0 * H, x1 * W, y1 * H), radius=int(8 * self.scale),
                                fill=PANEL, outline=BORDER, width=max(1, int(self.scale)))
            self._t(d, (px * W, py * H), A.FACILITY_NAMES[fac], 18, fill=FG)
            slot = self.slots[fac]
            sy = py + 0.065
            if slot["state"] == "idle":
                self._t(d, (px * W, sy * H), "空闲中", 15, fill=DIM)
            elif slot["state"] == "done":
                self._button(d, (px - 0.045, sy - 0.022, px + 0.045, sy + 0.022),
                             "领取", 15, fill=(46, 84, 58), fg=GREEN)
            else:
                self._t(d, (px * W, sy * H), "07:59:50", 15, fill=ACCENT)

    # ------------------------------------------------------------ facility detail
    def _draw_facility_detail(self, d: ImageDraw.ImageDraw) -> None:
        """设施详情（中转页）：右侧标题 + 「满级奖励生产图纸」+ 右下绿色「制造」。

        对照 960x540 真实截图：标题 (0.678,0.104)、Lv (0.683,0.170)、
        「满级奖励生产图纸」(0.679,0.222)、「制造」按钮中心 ≈ (0.795,0.824)。
        """
        W, H = self.width, self.height
        fac = self.facility or "tech"
        name = A.FACILITY_NAMES.get(fac, fac)
        # 左侧 3D 房间预览占位
        d.rounded_rectangle((W * 0.08, H * 0.20, W * 0.54, H * 0.78),
                            radius=int(10 * self.scale), fill=(20, 26, 34),
                            outline=BORDER, width=max(1, int(self.scale)))
        self._t(d, (W * 0.31, H * 0.49), "设施预览（Mock）", 16, fill=FAINT)
        # 右侧信息
        self._t(d, (W * 0.70, H * 0.104), name, 20, fill=FG)
        self._t(d, (W * 0.703, H * 0.170), "Lv.3（满级）", 14, fill=ACCENT)
        self._t(d, (W * 0.679, H * 0.222), "满级奖励生产图纸", 14, fill=DIM)
        # 右下绿色「制造」
        self._button(d, (0.715, 0.795, 0.880, 0.860), "制造", 18,
                     fill=(30, 92, 62), fg=GREEN)

    # ------------------------------------------------------------ production
    def _draw_production(self, d: ImageDraw.ImageDraw) -> None:
        W, H = self.width, self.height
        self._t(d, (W * 0.60, H * 0.105), A.FACILITY_NAMES.get(self.facility or "", "制造"),
                18, fill=FG)
        # 左上"全部类型"（probe）
        self._button(d, (0.075, 0.083, 0.275, 0.152), "全部类型", 15, fill=PANEL2)
        # 左侧配方列表
        self._panel(d, (0.040, 0.150, 0.306, 0.940), fill=(24, 29, 37))
        for i in range(LIST_VISIBLE):
            idx = self.scroll + i
            if idx >= len(RECIPES):
                break
            cy = LIST_FIRST_CY + i * LIST_ROW_H
            sel = self.recipe == RECIPES[idx]
            d.rounded_rectangle((0.046 * W, (cy - 0.048) * H, 0.300 * W, (cy + 0.048) * H),
                                radius=int(4 * self.scale),
                                fill=PANEL_HL if sel else (PANEL2 if idx % 2 else PANEL),
                                outline=ACCENT if sel else BORDER, width=max(1, int(self.scale)))
            self._t(d, (0.056 * W, cy * H), RECIPES[idx], 15,
                    fill=FG if not sel else ACCENT, anchor="lm")
        # 滚动条
        track_y0, track_y1 = 0.178, 0.920
        bar_h = (track_y1 - track_y0) * LIST_VISIBLE / len(RECIPES)
        bar_y = track_y0 + (track_y1 - track_y0 - bar_h) * (self.scroll / max(1, LIST_MAX_OFFSET))
        d.rectangle((0.3005 * W, bar_y * H, 0.3045 * W, (bar_y + bar_h) * H),
                    fill=FAINT)
        # 右侧详情
        self._panel(d, (0.315, 0.140, 0.99, 0.940), fill=(24, 29, 37))
        title = self.recipe or "未选择配方"
        self._t(d, (0.329 * W, 0.176 * H), title, 18, fill=FG, anchor="lm")
        if self.recipe:
            body = [
                ("单次产量", "120"),
                ("耗时", "8小时01分"),
                ("所需材料", ""),
                *[(n, f"x{q}") for n, q in MATERIALS],
            ]
            y = 0.250
            for left, right in body:
                self._t(d, (0.330 * W, y * H), left, 15, fill=DIM, anchor="lm")
                if right:
                    self._t(d, (0.480 * W, y * H), right, 15, fill=FG, anchor="lm")
                y += 0.055
        else:
            self._t(d, (W * 0.63, H * 0.45), "选择左侧配方查看详情", 15, fill=FAINT)
        # 制造中倒计时
        if self.facility and self.slots[self.facility]["state"] == "working":
            self._t(d, (0.880 * W, 0.818 * H), "07:59:50", 15, fill=ACCENT)
        # 右下主按钮
        act = self._action()
        label, fill = {
            "craft": ("生产", BTN_HL),
            "replenish": ("一键补齐", BTN),
            "claim": ("领取", (46, 84, 58)),
            "abort": ("中止", (96, 48, 48)),
        }.get(act, ("生产", BTN))
        self._button(d, (0.825, 0.845, 0.985, 0.925), label, 18, fill=fill)

    # ------------------------------------------------------------ replenish 弹窗
    def _draw_replenish(self, d: ImageDraw.ImageDraw) -> None:
        W, H = self.width, self.height
        self._panel(d, (0.22, 0.14, 0.78, 0.88), fill=PANEL)
        self._t(d, (0.5 * W, 0.205 * H), "补齐清单", 20, fill=FG)
        y = 0.30
        for name, qty in MATERIALS:
            self._t(d, (0.280 * W, y * H), name, 16, fill=FG, anchor="lm")
            self._t(d, (0.700 * W, y * H), f"x{qty}", 16, fill=DIM, anchor="rm")
            y += 0.058
        self._t(d, (0.280 * W, 0.605 * H), f"合计 {REPLENISH_TOTAL:,}", 18,
                fill=ACCENT, anchor="lm")
        self._button(d, (0.44, 0.665, 0.56, 0.735), "购买", 18, fill=BTN_HL)
        self._button(d, (0.30, 0.665, 0.42, 0.735), "取消", 18, fill=PANEL2)

    # ------------------------------------------------------------ collect 弹窗
    def _draw_collect(self, d: ImageDraw.ImageDraw) -> None:
        W, H = self.width, self.height
        self._panel(d, (0.28, 0.18, 0.72, 0.99), fill=PANEL)
        self._t(d, (0.5 * W, 0.265 * H), "获得物品 奖励", 20, fill=FG)
        self._t(d, (0.5 * W, 0.335 * H), "领取成功", 16, fill=GREEN)
        self._t(d, (0.5 * W, 0.44 * H), self.collect_note, 15, fill=DIM)
        self._button(d, (0.40, 0.915, 0.60, 0.998), "确定", 18, fill=BTN_HL)

    # ------------------------------------------------------------ department
    def _draw_department(self, d: ImageDraw.ImageDraw) -> None:
        W, H = self.width, self.height
        self._t(d, (0.50 * W, 0.062 * H), "军需处", 15, fill=DIM)
        # 部门 tab
        for name in DEPT_TABS:
            x, y = A.ANCHORS["department"]["points"]["tabs"][name]
            active = name == self.department
            self._button(d, (x - 0.031, y - 0.022, x + 0.031, y + 0.022), name, 12,
                         fill=BTN_HL if active else PANEL2,
                         fg=FG if active else DIM)
        # 二级 tab
        for name in DEPT_SUBS:
            x, y = A.ANCHORS["department"]["points"]["sub_tabs"][name]
            active = name == self.sub_tab
            self._button(d, (x - 0.028, y - 0.020, x + 0.028, y + 0.020), name, 12,
                         fill=PANEL_HL if active else PANEL2,
                         fg=ACCENT if active else DIM)
        # 物品格子（4 列）
        self._panel(d, (0.030, 0.150, 0.725, 0.750), fill=(22, 27, 35))
        for i, name in enumerate(DEPT_ITEMS):
            x0, y0, x1, y1 = self._item_rect(i)
            sel = name == self.dept_item
            d.rounded_rectangle((x0 * W, y0 * H, x1 * W, y1 * H), radius=int(6 * self.scale),
                                fill=PANEL_HL if sel else PANEL,
                                outline=ACCENT if sel else BORDER, width=max(1, int(self.scale)))
            self._t(d, ((x0 + x1) / 2 * W, (y0 + y1) / 2 * H), name, 14,
                    fill=ACCENT if sel else FG)
        # 右侧详情
        self._panel(d, (0.735, 0.140, 0.995, 0.750), fill=(24, 29, 37))
        name = self.dept_item or "未选择物品"
        self._t(d, (0.750 * W, 0.200 * H), name, 17, fill=FG, anchor="lm")
        if self.dept_item:
            self._t(d, (0.750 * W, 0.560 * H), "价格", 15, fill=DIM, anchor="lm")
            self._t(d, (0.750 * W, 0.630 * H), f"{DEPT_PRICE:,}", 22, fill=ACCENT, anchor="lm")
        # 右下"一键补齐"
        self._button(d, (0.755, 0.820, 0.985, 0.895), "一键补齐", 17, fill=BTN_HL)

    # ------------------------------------------------------------ market 交易行
    def _draw_market(self, d: ImageDraw.ImageDraw) -> None:
        W, H = self.width, self.height
        self._t(d, (W * 0.5, H * 0.045), "交易行", 20, fill=FG)
        for label, key, active in (("购买", "buy_tab", self.market_tab == "buy"),
                                   ("出售", "sell_tab", self.market_tab == "sell")):
            x, y = A.ANCHORS["market"]["points"][key]
            self._button(d, (x - 0.055, y - 0.028, x + 0.055, y + 0.028), label, 15,
                         fill=BTN_HL if active else PANEL2, fg=FG if active else DIM)
        # 左侧列表
        self._panel(d, (0.040, 0.195, 0.460, 0.930), fill=(22, 27, 35))
        if self.market_tab == "buy":
            # 搜索框（真实交易行有「请输入想要查找的商品」占位；同时作为购买 tab 的 OCR 判据）
            d.rounded_rectangle((0.050 * W, 0.135 * H, 0.450 * W, 0.182 * H),
                                radius=int(5 * self.scale), fill=PANEL2,
                                outline=BORDER, width=max(1, int(self.scale)))
            self._t(d, (0.062 * W, 0.1585 * H), MARKET_SEARCH_PLACEHOLDER, 14,
                    fill=DIM, anchor="lm")
        else:
            self._t(d, (0.060 * W, 0.160 * H), "背包", 15, fill=FG, anchor="lm")
        items = self._market_items()
        off = self._market_scroll_of()
        for i in range(MARKET_VISIBLE):
            idx = off + i
            if idx >= len(items):
                break
            x0, y0, x1, y1 = self._market_row_rect(i)
            sel = items[idx][0] == self.market_item
            d.rounded_rectangle((x0 * W, y0 * H, x1 * W, y1 * H), radius=int(4 * self.scale),
                                fill=PANEL_HL if sel else (PANEL2 if idx % 2 else PANEL),
                                outline=ACCENT if sel else BORDER, width=max(1, int(self.scale)))
            cy = (y0 + y1) / 2
            name, meta = items[idx]
            self._t(d, (0.060 * W, cy * H), name, 15,
                    fill=ACCENT if sel else FG, anchor="lm")
            if self.market_tab == "buy":
                self._t(d, (0.440 * W, cy * H), f"{meta:,}", 14, fill=ACCENT, anchor="rm")
            else:
                self._t(d, (0.440 * W, cy * H), f"x{meta}", 14, fill=DIM, anchor="rm")
        # 滚动条
        max_off = max(1, len(items) - MARKET_VISIBLE)
        if max_off > 1:
            track_y0, track_y1 = 0.205, 0.920
            bar_h = (track_y1 - track_y0) * MARKET_VISIBLE / max(1, len(items))
            bar_y = track_y0 + (track_y1 - track_y0 - bar_h) * (off / max_off)
            d.rectangle((0.4605 * W, bar_y * H, 0.4645 * W, (bar_y + bar_h) * H), fill=FAINT)
        # 右侧详情
        self._panel(d, (0.500, 0.150, 0.960, 0.940), fill=(24, 29, 37))
        if self.market_tab == "buy":
            self._draw_market_buy_detail(d)
        else:
            self._draw_market_sell_detail(d)
        if self.market_note:
            self._t(d, (0.530 * W, 0.700 * H), self.market_note, 18, fill=GREEN, anchor="lm")

    def _draw_market_buy_detail(self, d: ImageDraw.ImageDraw) -> None:
        W, H = self.width, self.height
        if self.market_item is None:
            self._t(d, (0.730 * W, 0.500 * H), "选择左侧商品查看详情", 15, fill=FAINT)
            return
        price = self._market_buy_price(self.market_item)
        self._t(d, (0.530 * W, 0.205 * H), self.market_item, 20, fill=FG, anchor="lm")
        self._t(d, (0.530 * W, 0.285 * H), "单价", 15, fill=DIM, anchor="lm")
        self._t(d, (0.530 * W, 0.335 * H), f"{price:,}", 24, fill=ACCENT, anchor="lm")
        self._t(d, (0.530 * W, 0.460 * H), "数量", 15, fill=DIM, anchor="lm")
        qmin = A.ANCHORS["market"]["points"]["qty_minus"]
        qplus = A.ANCHORS["market"]["points"]["qty_plus"]
        self._button(d, (qmin[0] - 0.022, qmin[1] - 0.025, qmin[0] + 0.022, qmin[1] + 0.025),
                     "-", 16, fill=PANEL2)
        self._t(d, (0.775 * W, qmin[1] * H), str(self.market_qty), 20, fill=FG)
        self._button(d, (qplus[0] - 0.022, qplus[1] - 0.025, qplus[0] + 0.022, qplus[1] + 0.025),
                     "+", 16, fill=PANEL2)
        self._t(d, (0.530 * W, 0.560 * H), f"总价 {price * self.market_qty:,}", 16,
                fill=ACCENT, anchor="lm")
        self._button(d, self._market_action_rect(), "购买", 18, fill=BTN_HL)

    def _draw_market_sell_detail(self, d: ImageDraw.ImageDraw) -> None:
        W, H = self.width, self.height
        if self.market_item is None:
            self._t(d, (0.730 * W, 0.500 * H), "选择左侧背包物品", 15, fill=FAINT)
            return
        self._t(d, (0.530 * W, 0.205 * H), self.market_item, 20, fill=FG, anchor="lm")
        self._t(d, (0.530 * W, 0.285 * H),
                f"库存 x{dict(MARKET_SELL_ITEMS).get(self.market_item, 0)}", 15,
                fill=DIM, anchor="lm")
        if self.market_listing is not None:
            self._t(d, (0.530 * W, 0.335 * H), "价格", 15, fill=DIM, anchor="lm")
            d.rounded_rectangle((0.620 * W, 0.300 * H, 0.930 * W, 0.370 * H),
                                radius=int(5 * self.scale), fill=(18, 22, 29),
                                outline=ACCENT, width=max(1, int(self.scale)))
            raw = self.market_listing.get("price") or ""
            self._t(d, (0.660 * W, 0.335 * H), raw or "输入单价", 22,
                    fill=ACCENT if raw else FAINT, anchor="lm")
            self._button(d, (0.600, 0.855, 0.720, 0.925), "取消", 16, fill=PANEL2)
            self._button(d, self._market_action_rect(), "确认上架", 17, fill=BTN_HL)
        else:
            self._button(d, self._market_action_rect(), "上架", 18, fill=BTN_HL)

    def _draw_market_confirm(self, d: ImageDraw.ImageDraw) -> None:
        W, H = self.width, self.height
        self._panel(d, (0.30, 0.40, 0.70, 0.78), fill=PANEL)
        self._t(d, (0.500 * W, 0.462 * H), "购买订单", 20, fill=FG)
        pending = self.market_pending
        name = pending[1] if pending else ""
        qty = pending[2] if pending else 1
        price = pending[3] if pending else 0
        self._t(d, (0.500 * W, 0.520 * H), f"{name} x{qty}", 15, fill=DIM)
        self._t(d, (0.500 * W, 0.578 * H), f"总价 {price * qty:,}", 18, fill=ACCENT)
        self._button(d, (0.400, 0.675, 0.480, 0.735), "取消", 16, fill=PANEL2)
        self._button(d, (0.520, 0.675, 0.600, 0.735), "确认", 16, fill=BTN_HL)


# ================================================================ 手工运行
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="离线 Mock 游戏界面（三角洲行动-MOCK）")
    ap.add_argument("--size", default="960x540", help="窗口尺寸，如 960x540 / 1920x1080")
    ap.add_argument("--seed", type=int, default=None, help="随机种子（槽位状态）")
    ap.add_argument("--no-topmost", action="store_true", help="不置顶窗口")
    args = ap.parse_args(argv)
    try:
        w, h = (int(x) for x in args.size.lower().split("x"))
    except Exception:  # noqa: BLE001
        print(f"无法解析尺寸: {args.size}", file=sys.stderr)
        return 2
    game = MockGame(width=w, height=h, seed=args.seed, topmost=not args.no_topmost)
    print(f"[mock] {TITLE} {w}x{h} 已启动；点击界面元素/ESC 返回，关窗退出。", flush=True)
    game.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
