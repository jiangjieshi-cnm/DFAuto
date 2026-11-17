"""tkinter 主界面（中文 / 深色 / 1280x800 起）.

设计要点:
  * **绝不阻塞 UI**：行情/计划/窗口检测/自动化启停全部走后台线程，
    结果经 :class:`queue.Queue` 回到主线程（``after(80ms)`` 泵）。
  * **不碰游戏进程**：只读窗口标题/尺寸用于状态展示；自动化动作由
    ``dfauto.automation`` 模块负责，本界面只在用户点击按钮时惰性导入。
  * **模块未就绪也要能跑**：行情/计划/自动化三个模块都是惰性 import，
    缺失时在日志里明确写"未就绪"，界面其它功能照常可用。
"""
from __future__ import annotations

import ctypes
import inspect
import os
import queue
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

import tkinter as tk
import tkinter.font as tkfont
from tkinter import messagebox, ttk

from . import __version__, config as config_mod
from . import elevate, winio
from .safety import GlobalHotkeys, Safety, SafetyError
from .supervisor.modes import ModeController, SupervisorMode
from .supervisor.gui_bridge import (decide_gui_start, format_status_summary,
                                    set_mode, switch_mode_allowed)

# ---------------------------------------------------------------- 常量 / 配色
APP_TITLE = "DFAuto · 三角洲行动特勤处自动制造"
MIN_W, MIN_H = 1280, 800

COLORS: dict[str, str] = {
    "bg": "#17181d",
    "panel": "#1f2026",
    "panel2": "#282a32",
    "panel3": "#30323b",
    "border": "#3a3d48",
    "fg": "#e4e6eb",
    "muted": "#9aa0ab",
    "accent": "#4c9aff",
    "accent_dark": "#2d5f99",
    "ok": "#4fd18b",
    "warn": "#f5c451",
    "err": "#ff6b6b",
    "btn": "#2e3039",
    "btn_active": "#3c3f4b",
    "start": "#2f7d4f",
    "start_active": "#3a9660",
    "stop": "#8a3b3b",
    "stop_active": "#a84747",
    "odd": "#23242b",
    "even": "#1f2026",
}


# ---------------------------------------------------------------- 异常类型
class MarketUnavailable(RuntimeError):
    """行情模块不可用 / 拉取失败。"""


class PlannerUnavailable(RuntimeError):
    """计划模块不可用 / 生成失败。"""


# ---------------------------------------------------------------- 模块适配层
def _get(obj: Any, key: str, default: Any = None) -> Any:
    """同时支持 dict 与 dataclass 对象取字段。"""
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _fnum(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _coerce_quote(name: str, value: Any) -> Any:
    """把行情源的任意形态统一成 :class:`models.ItemQuote`。"""
    from .models import ItemQuote

    if isinstance(value, ItemQuote):
        return value
    if isinstance(value, (int, float)):
        return ItemQuote(name=name, price=int(value), source="unknown")
    if isinstance(value, Mapping):
        price = value.get("price", value.get("sell_price", value.get("unit_price")))
        if price is None:
            return None
        return ItemQuote(
            name=str(value.get("name") or name),
            price=int(price or 0),
            source=str(value.get("source") or "unknown"),
            ts=float(value.get("ts") or time.time()),
            change_1d=_fnum(value.get("change_1d", value.get("bl"))),
            change_7d=_fnum(value.get("change_7d", value.get("day_7_bl"))),
            change_30d=_fnum(value.get("change_30d", value.get("day_30_bl"))),
            volume=int(value["volume"]) if value.get("volume") not in (None, "") else None,
        )
    if hasattr(value, "price"):
        try:
            return ItemQuote(
                name=str(getattr(value, "name", name)),
                price=int(getattr(value, "price")),
                source=str(getattr(value, "source", "unknown")),
                ts=float(getattr(value, "ts", time.time()) or time.time()),
                change_1d=_fnum(getattr(value, "change_1d", None)),
                change_7d=_fnum(getattr(value, "change_7d", None)),
                change_30d=_fnum(getattr(value, "change_30d", None)),
            )
        except (TypeError, ValueError):
            return None
    return None


def _coerce_quotes(raw: Any) -> dict[str, Any]:
    """把 ``fetch_all()`` 的返回统一成 ``dict[name, ItemQuote]``。"""
    if not raw:
        return {}
    table: Mapping[Any, Any]
    if isinstance(raw, Mapping):
        table = raw
    elif isinstance(raw, (list, tuple)):
        table = {}
        for item in raw:
            key = _get(item, "name")
            if key:
                table[str(key)] = item
    else:
        return {}
    out: dict[str, Any] = {}
    for key, value in table.items():
        quote = _coerce_quote(str(key), value)
        if quote is not None and quote.price > 0:
            out[quote.name] = quote
    return out


def _source_of(quotes: Mapping[str, Any], default: str = "") -> str:
    counts: dict[str, int] = {}
    for q in quotes.values():
        src = str(_get(q, "source", "") or "")
        if src:
            counts[src] = counts.get(src, 0) + 1
    if not counts:
        return default
    return max(counts, key=counts.__getitem__)


def _call_market_source(msrc: Any, cfg: Mapping[str, Any], name: str) -> tuple[Any, str, float] | None:
    """调用 ``sources`` 里的一个取数函数，返回 ``(raw_quotes, source, updated_at)``。"""
    fn = getattr(msrc, name, None)
    if not callable(fn):
        return None
    raw: Any = None
    for call_args in ((cfg,), ()):  # 兼容 f(cfg) / f()
        try:
            raw = fn(*call_args)
            break
        except TypeError:
            continue
    if raw is None:
        return None
    source_hint = ""
    if isinstance(raw, tuple) and len(raw) >= 2:
        first, second = raw[0], raw[1]
        if isinstance(second, Mapping):
            source_hint = str(second.get("source") or "")
            updated_at = float(second.get("updated_at") or 0.0)
        else:
            source_hint = str(second or "")
            updated_at = 0.0
        raw = first
    else:
        updated_at = 0.0
    quotes = _coerce_quotes(raw)
    if not quotes:
        return None
    source = (source_hint
              or str(getattr(msrc, "last_source", "") or "")
              or _source_of(quotes, "market.sources"))
    updated_at = updated_at or float(getattr(msrc, "last_updated", 0.0) or 0.0) or time.time()
    return quotes, source, updated_at


def load_market_sync(cfg: dict[str, Any] | None = None,
                     timeout: float = 20.0,
                     allow_fallback: bool = True) -> tuple[dict[str, Any], str, float]:
    """同步拉行情（供 GUI 线程 / ``--plan`` 复用）。

    Returns:
        ``(quotes, source, updated_at)``；失败抛 :class:`MarketUnavailable`。

    探测顺序（与 market-planner 的约定一致）：
      1. ``dfauto.market.sources.fetch_all_detailed(cfg)`` —— 全量行情 + 元信息（约 13s，含涨跌/保值分）
      2. ``dfauto.market.sources.fetch_all(cfg)`` —— 全量行情（约 13s）
      3. ``dfauto.market.sources.fetch_core(cfg)`` —— 只取配方相关物品（<2s，无涨跌数据，作为降级）
      4. ``dfauto.market.zxfps_client`` 抓子弹实时价（``allow_fallback=True`` 时的兜底）

    ``allow_fallback=False`` 供命令行 ``--plan`` 快速失败，避免卡在慢网络兜底。
    """
    cfg = cfg or {}
    errors: list[str] = []
    try:
        from .market import sources as msrc  # type: ignore[attr-defined]
    except Exception as exc:  # noqa: BLE001 - 模块可能尚未实现
        msrc = None
        errors.append(f"market.sources 不可用（{type(exc).__name__}: {exc}）")

    if msrc is not None:
        for func_name in ("fetch_all_detailed", "fetch_all", "fetch_core"):
            try:
                result = _call_market_source(msrc, cfg, func_name)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{func_name} 失败（{type(exc).__name__}: {exc}）")
                continue
            if result is not None:
                return result
            errors.append(f"{func_name} 未返回有效行情")

    if not allow_fallback:
        raise MarketUnavailable("行情模块未就绪：" + "；".join(errors))

    # -- 兜底：直接抓 zxfps 子弹行情，至少让界面有数据 ---------------------
    try:
        from .market.zxfps_client import ZxfpsClient

        client = ZxfpsClient(timeout=min(15.0, timeout))
        rows = client.fetch_ammo_prices()
        now = time.time()
        quotes: dict[str, Any] = {}
        for row in rows or []:
            name = str(row.get("name") or "").strip()
            price = int(row.get("price") or 0)
            if not name or price <= 0:
                continue
            q = _coerce_quote(name, {**row, "price": price, "source": "zxfps", "ts": now})
            if q is not None:
                quotes[q.name] = q
        if quotes:
            return quotes, "zxfps(子弹)", now
        errors.append("zxfps 返回空行情")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"zxfps 兜底失败（{type(exc).__name__}: {exc}）")

    raise MarketUnavailable("行情模块未就绪：" + "；".join(errors))


# -- 计划适配 ---------------------------------------------------------------
_PLANNER_ENTRY_NAMES = ("generate_plan", "build_plan", "make_plan", "create_plan", "build", "plan")
_PLANNER_QUOTE_HINTS = ("quote", "price", "market", "snapshot")
_PLANNER_CFG_HINTS = ("cfg", "config", "conf", "settings", "opt", "options")


def _smart_call(fn: Callable[..., Any], cfg: Mapping[str, Any], quotes: Any) -> Any:
    """按参数名传 ``cfg`` / ``quotes``，兼容位置参数与关键字参数签名。

    目标签名（market-planner 约定）::

        generate_plan(cfg=None, quotes=None, store=None, save=False) -> Plan
        build_plan(quotes, store=None, cfg=None, recipes=None, exchanges=None) -> Plan

    做法：先按参数名把能识别的 ``cfg`` / ``quotes`` 以关键字传入；如有必填参数
    无法识别，退回位置参数调用 ``fn(cfg, quotes)``。
    """
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return fn(cfg, quotes)
    positional = [
        p for p in sig.parameters.values()
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    kwargs: dict[str, Any] = {}
    ambiguous = False
    for param in positional:
        pname = param.name.lower()
        if any(h in pname for h in _PLANNER_QUOTE_HINTS):
            kwargs[param.name] = quotes
        elif any(h in pname for h in _PLANNER_CFG_HINTS):
            kwargs[param.name] = cfg
        elif param.default is inspect.Parameter.empty:
            ambiguous = True
    if not ambiguous:
        try:
            return fn(**kwargs)
        except TypeError:
            pass  # 例如仅位置参数，退回位置调用
    required = [p for p in positional if p.default is inspect.Parameter.empty]
    if len(required) > 2:
        return fn(cfg, quotes)
    if not required:
        return fn()
    values: list[Any] = [None] * len(required)
    unknown = False
    for idx, param in enumerate(required):
        pname = param.name.lower()
        if any(h in pname for h in _PLANNER_QUOTE_HINTS):
            values[idx] = quotes
        elif any(h in pname for h in _PLANNER_CFG_HINTS):
            values[idx] = cfg
        else:
            unknown = True
    if unknown or any(v is None for v in values):
        return fn(cfg, quotes) if len(required) > 1 else fn(cfg)
    return fn(*values)


def _coerce_plan(raw: Any) -> Any:
    """把任意返回统一成 :class:`models.Plan`（失败返回 None）。"""
    from .models import Plan

    if raw is None:
        return None
    if isinstance(raw, tuple) and raw:
        raw = raw[0]
    if isinstance(raw, Plan):
        return raw
    if hasattr(raw, "options") and hasattr(raw, "buy_list"):
        return raw  # duck-typed Plan
    if isinstance(raw, Mapping):
        if "plan" in raw:
            return _coerce_plan(raw["plan"])
        if not any(k in raw for k in ("options", "slots", "buy_list", "report_md")):
            return None
        try:
            return Plan(
                generated_at=float(raw.get("generated_at") or time.time()),
                quotes=dict(raw.get("quotes") or {}),
                options=list(raw.get("options") or []),
                slots=dict(raw.get("slots") or {}),
                buy_list=list(raw.get("buy_list") or []),
                report_md=str(raw.get("report_md") or ""),
                warnings=list(raw.get("warnings") or []),
            )
        except Exception:  # noqa: BLE001
            return None
    return None


def build_plan_sync(cfg: Mapping[str, Any], quotes: Any = None) -> Any:
    """同步生成计划（供 GUI 线程 / ``--plan`` 复用）。

    探测顺序：模块级函数 ``generate_plan/build_plan/...`` → ``Planner`` 类实例方法。
    全部失败时抛 :class:`PlannerUnavailable`，消息可直接展示给用户。
    """
    errors: list[str] = []
    try:
        from . import planner  # type: ignore[attr-defined]
    except Exception as exc:  # noqa: BLE001
        raise PlannerUnavailable(
            f"计划模块未就绪：dfauto.planner 导入失败（{type(exc).__name__}: {exc}）"
        ) from None

    for name in _PLANNER_ENTRY_NAMES:
        fn = getattr(planner, name, None)
        if not callable(fn):
            continue
        try:
            plan = _coerce_plan(_smart_call(fn, cfg, quotes))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{name}() 调用失败（{type(exc).__name__}: {exc}）")
            continue
        if plan is not None:
            return plan
        errors.append(f"{name}() 返回类型无法识别")

    cls = getattr(planner, "Planner", None)
    if isinstance(cls, type):
        try:
            try:
                obj = cls(dict(cfg))  # type: ignore[call-arg]
            except TypeError:
                obj = cls()  # type: ignore[call-arg]
            for mname in ("generate", "generate_plan", "build", "build_plan", "make_plan", "run"):
                method = getattr(obj, mname, None)
                if not callable(method):
                    continue
                try:
                    plan = _coerce_plan(_smart_call(method, cfg, quotes))
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"Planner.{mname}() 失败（{type(exc).__name__}: {exc}）")
                    continue
                if plan is not None:
                    return plan
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Planner 类实例化失败（{type(exc).__name__}: {exc}）")

    detail = "；".join(errors) if errors else "planner 模块中没有可用的入口函数"
    raise PlannerUnavailable(f"计划模块未就绪或生成失败：{detail}")


def _module_available(dotted: str) -> tuple[bool, str]:
    """探测模块是否存在，返回 ``(可用, 说明)``。"""
    import importlib.util

    try:
        spec = importlib.util.find_spec(dotted)
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"
    return (spec is not None), "" if spec is not None else "模块文件不存在"


# ---------------------------------------------------------------- GUI 主体
class DFAutoApp(tk.Tk):
    """DFAuto 主窗口。"""

    COLUMNS = (
        # (key, 标题, 宽度, 对齐)
        ("facility", "设施", 58, "center"),
        ("output", "产物", 150, "w"),
        ("qty", "数量", 48, "center"),
        ("minutes", "耗时(min)", 72, "e"),
        ("material_cost", "材料成本", 80, "e"),
        ("gross", "售价", 84, "e"),
        ("fee", "手续费", 72, "e"),
        ("profit", "利润", 86, "e"),
        ("pph", "小时利润", 92, "e"),
        ("trend", "保值分", 62, "center"),
    )

    def __init__(self, cfg: dict[str, Any] | None = None) -> None:
        super().__init__()
        self.cfg = cfg or config_mod.load()
        self.safety = Safety.from_config(self.cfg)
        # 阶段 5E：所有 F9 启动走 SupervisorRuntime（默认 OFF；本阶段仅 dry-run）
        self.mode_controller = ModeController(
            config_mod.ROOT / "data" / "supervisor" / "gui_mode.json")
        self.mode_controller.startup_effective_mode("off")
        self.supervisor_runtime: Any = None
        self.supervisor_meta: dict[str, Any] = {}
        self.quotes: dict[str, Any] = {}
        self.market_source = ""
        self.market_ts = 0.0
        self.plan: Any = None
        self.runner: Any = None
        self._runner_running = False
        self._win_info: dict[str, Any] = {"found": False}
        self._q: queue.Queue[tuple[Any, ...]] = queue.Queue()
        self._busy: dict[str, bool] = {"market": False, "plan": False, "window": False,
                                       "automation": False, "probe": False, "record": False}
        self._tick_count = 0
        self._closing = False
        self._hotkeys: GlobalHotkeys | None = None
        self._last_log_error = ""
        self._error_seq = 0
        self._start_error_seq = 0
        self._record_proc: Any = None
        self.is_admin = elevate.is_admin()
        self.font_family = "Microsoft YaHei UI"
        self._mono_family = "Consolas"

        self._setup_window()
        self._setup_fonts()
        self._setup_style()
        self._build_ui()
        self._log_intro()
        self._start_hotkeys()
        self.after(80, self._drain_queue)
        self.after(1000, self._tick)
        self._scan_game_async()
        self.after(120, self._layout_sash)
        self.after(1500, self._warmup_async)

    # ================================================================ 窗口
    def _setup_window(self) -> None:
        self.title(APP_TITLE)
        self.configure(bg=COLORS["bg"])
        self.minsize(MIN_W, MIN_H)
        try:
            sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        except Exception:  # noqa: BLE001
            sw, sh = 1920, 1080
        w = max(MIN_W, min(1440, sw - 100))
        h = max(MIN_H, min(920, sh - 100))
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 3)
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        # 尽量沿用 DPI 感知（winio 导入时已 SetProcessDpiAwarenessContext）
        try:
            dpi = int(ctypes.windll.user32.GetDpiForSystem())
            if dpi and abs(dpi - 96) > 1:
                self.tk.call("tk", "scaling", dpi / 72.0)
        except Exception:  # noqa: BLE001
            pass
        icon = config_mod.ROOT / "assets" / "icon.ico"
        if icon.exists():
            try:
                self.iconbitmap(str(icon))
            except Exception:  # noqa: BLE001
                pass

    def _setup_fonts(self) -> None:
        try:
            families = set(tkfont.families(self))
        except Exception:  # noqa: BLE001
            families = set()
        for cand in ("Microsoft YaHei UI", "Microsoft YaHei", "Noto Sans CJK SC",
                     "Source Han Sans SC", "SimHei", "Segoe UI"):
            if cand in families:
                self.font_family = cand
                break
        self._mono_family = "Consolas" if "Consolas" in families else self.font_family
        for named in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
            try:
                tkfont.nametofont(named).configure(family=self.font_family, size=10)
            except Exception:  # noqa: BLE001
                pass
        self.option_add("*Font", (self.font_family, 10))
        self.option_add("*TCombobox*Listbox.font", (self.font_family, 10))

    def _setup_style(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:  # noqa: BLE001
            pass
        fam = self.font_family
        style.configure(
            ".",
            background=COLORS["bg"],
            foreground=COLORS["fg"],
            fieldbackground=COLORS["panel2"],
            bordercolor=COLORS["border"],
            lightcolor=COLORS["panel2"],
            darkcolor=COLORS["panel2"],
            troughcolor=COLORS["bg"],
            focuscolor=COLORS["accent"],
            font=(fam, 10),
        )
        style.configure("Treeview",
                        background=COLORS["panel"], fieldbackground=COLORS["panel"],
                        foreground=COLORS["fg"], rowheight=27, borderwidth=0,
                        font=(fam, 9))
        style.map("Treeview",
                  background=[("selected", COLORS["accent_dark"])],
                  foreground=[("selected", "#ffffff")])
        style.configure("Treeview.Heading",
                        background=COLORS["panel3"], foreground=COLORS["muted"],
                        relief="flat", borderwidth=0, font=(fam, 9, "bold"), padding=(2, 6))
        style.map("Treeview.Heading",
                  background=[("active", COLORS["border"])],
                  foreground=[("active", COLORS["fg"])])
        style.configure("Vertical.TScrollbar",
                        background=COLORS["panel3"], troughcolor=COLORS["bg"],
                        bordercolor=COLORS["bg"], arrowcolor=COLORS["muted"],
                        darkcolor=COLORS["panel3"], lightcolor=COLORS["panel3"], width=12)
        style.map("Vertical.TScrollbar", background=[("active", COLORS["border"])])
        style.configure("Horizontal.TScrollbar",
                        background=COLORS["panel3"], troughcolor=COLORS["bg"],
                        bordercolor=COLORS["bg"], arrowcolor=COLORS["muted"],
                        darkcolor=COLORS["panel3"], lightcolor=COLORS["panel3"])
        style.configure("TPanedwindow", background=COLORS["bg"])
        style.configure("Sash", sashthickness=7, background=COLORS["border"])

    def _layout_sash(self) -> None:
        try:
            width = self.main.winfo_width()
            if width > 400:
                self.main.sashpos(0, int(width * 0.615))
        except Exception:  # noqa: BLE001
            pass

    # ================================================================ 构建 UI
    def _build_ui(self) -> None:
        self.grid_rowconfigure(0, weight=0)
        self.grid_rowconfigure(1, weight=1)
        self.grid_rowconfigure(2, weight=0)
        self.grid_columnconfigure(0, weight=1)
        self._build_status_bar()
        self._build_main()
        self._build_bottom_bar()

    # -- 顶部状态条 --------------------------------------------------------
    def _build_status_bar(self) -> None:
        bar = tk.Frame(self, bg=COLORS["panel"], highlightthickness=1,
                       highlightbackground=COLORS["border"])
        bar.grid(row=0, column=0, sticky="ew", padx=10, pady=(10, 0))
        bar.grid_columnconfigure(0, weight=11, uniform="stat")
        bar.grid_columnconfigure(1, weight=13, uniform="stat")
        bar.grid_columnconfigure(2, weight=12, uniform="stat")
        bar.grid_columnconfigure(3, weight=14, uniform="stat")

        # 1) 管理员权限
        card, head, val = self._make_card(bar, 0, "管理员权限")
        self.card_admin_val = val
        self.btn_restart = self._small_button(head, "以管理员重启", self.on_restart_admin,
                                              bg=COLORS["accent_dark"])
        if self.is_admin:
            self.btn_restart.pack_forget()
            val.configure(text="✓ 已提权（管理员）", fg=COLORS["ok"])
        else:
            self.btn_restart.pack(side="right")
            val.configure(text="✗ 非管理员（输入可能被拦截）", fg=COLORS["err"])

        # 2) 游戏窗口
        card, head, val = self._make_card(bar, 1, "游戏窗口")
        self.card_game_val = val
        self._small_button(head, "刷新", self._scan_game_async).pack(side="right")
        val.configure(text="检测中…", fg=COLORS["muted"])

        # 3) 行情数据
        card, head, val = self._make_card(bar, 2, "行情数据")
        self.card_market_val = val
        val.configure(text="未更新（点击「更新行情」）", fg=COLORS["muted"])

        # 4) 运行模式
        card, head, val = self._make_card(bar, 3, "运行模式")
        self.card_mode_val = val
        val.configure(text="干跑 DRY-RUN · F9 开始 / F12 急停", fg=COLORS["warn"])

        # 状态提示行（显示最近一次任务结果/错误，等价于状态栏）
        self.status_msg = tk.Label(
            bar, text="就绪 · 建议先「更新行情」→「生成计划」，首次使用请保持干跑",
            bg=COLORS["panel"], fg=COLORS["muted"], anchor="w",
            font=(self.font_family, 9))
        self.status_msg.grid(row=1, column=0, columnspan=4, sticky="ew",
                             padx=12, pady=(0, 4))
        sup = tk.Frame(bar, bg=COLORS["panel"])
        sup.grid(row=2, column=0, columnspan=4, sticky="ew", padx=12, pady=(0, 6))
        self.btn_sup_mode = self._small_button(
            sup, "模式：OFF（点击切换 OBSERVE）", self.on_cycle_supervisor_mode,
            bg=COLORS["accent_dark"])
        self.btn_sup_mode.pack(side="left")
        self.btn_sup_unlock = self._small_button(
            sup, "解锁（需确认）", self.on_supervisor_unlock, bg=COLORS["stop"])
        self.btn_sup_unlock.pack(side="left", padx=(6, 0))
        self.sup_status = tk.Label(
            sup, text="Supervisor：未启动（默认 OFF · dry-run 锁定）",
            bg=COLORS["panel"], fg=COLORS["muted"], anchor="w",
            font=(self.font_family, 9))
        self.sup_status.pack(side="left", padx=(10, 0))

    def _make_card(self, parent: tk.Widget, col: int, title: str) -> tuple[tk.Frame, tk.Frame, tk.Label]:
        card = tk.Frame(parent, bg=COLORS["panel2"], highlightthickness=1,
                        highlightbackground=COLORS["border"])
        card.grid(row=0, column=col, sticky="nsew",
                  padx=(8 if col == 0 else 4, 8 if col == 3 else 4), pady=8)
        card.grid_columnconfigure(0, weight=1)
        head = tk.Frame(card, bg=COLORS["panel2"])
        head.grid(row=0, column=0, sticky="ew", padx=9, pady=(6, 0))
        tk.Label(head, text=title, bg=COLORS["panel2"], fg=COLORS["muted"],
                 font=(self.font_family, 9)).pack(side="left")
        val = tk.Label(card, text="—", bg=COLORS["panel2"], fg=COLORS["fg"],
                       font=(self.font_family, 10, "bold"), anchor="w", justify="left")
        val.grid(row=1, column=0, sticky="ew", padx=9, pady=(1, 7))
        return card, head, val

    def _small_button(self, parent: tk.Widget, text: str, command: Callable[[], None],
                      bg: str | None = None) -> tk.Button:
        btn = tk.Button(
            parent, text=text, command=command,
            bg=bg or COLORS["btn"], fg=COLORS["fg"],
            activebackground=COLORS["btn_active"], activeforeground=COLORS["fg"],
            relief="flat", bd=0, padx=8, pady=1, cursor="hand2",
            font=(self.font_family, 8), highlightthickness=0,
        )
        return btn

    # -- 主区域（左计划 / 右日志）------------------------------------------
    def _build_main(self) -> None:
        self.main = ttk.PanedWindow(self, orient="horizontal")
        self.main.grid(row=1, column=0, sticky="nsew", padx=10, pady=8)
        left = tk.Frame(self.main, bg=COLORS["panel"], highlightthickness=1,
                        highlightbackground=COLORS["border"])
        right = tk.Frame(self.main, bg=COLORS["panel"], highlightthickness=1,
                         highlightbackground=COLORS["border"])
        self.main.add(left, weight=3)
        self.main.add(right, weight=2)
        self._build_plan_pane(left)
        self._build_log_pane(right)

    def _build_plan_pane(self, parent: tk.Frame) -> None:
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(1, weight=3, minsize=220)
        parent.grid_rowconfigure(3, weight=2, minsize=130)

        header = tk.Frame(parent, bg=COLORS["panel"])
        header.grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 4))
        header.grid_columnconfigure(1, weight=1)
        tk.Label(header, text="今日制造计划", bg=COLORS["panel"], fg=COLORS["fg"],
                 font=(self.font_family, 11, "bold")).grid(row=0, column=0, sticky="w")
        self.plan_sum_label = tk.Label(header, text="尚未生成计划", bg=COLORS["panel"],
                                       fg=COLORS["muted"], font=(self.font_family, 9))
        self.plan_sum_label.grid(row=0, column=1, sticky="e")

        holder = tk.Frame(parent, bg=COLORS["panel"])
        holder.grid(row=1, column=0, sticky="nsew", padx=(10, 6), pady=(0, 4))
        holder.grid_rowconfigure(0, weight=1)
        holder.grid_columnconfigure(0, weight=1)

        self.tree = ttk.Treeview(holder, columns=[c[0] for c in self.COLUMNS],
                                 show="headings", selectmode="browse")
        for key, title, width, anchor in self.COLUMNS:
            self.tree.heading(key, text=title, anchor=anchor)
            self.tree.column(key, width=width, minwidth=max(42, width - 24),
                             anchor=anchor, stretch=(key == "output"))
        self.tree.tag_configure("odd", background=COLORS["odd"])
        self.tree.tag_configure("even", background=COLORS["even"])
        self.tree.tag_configure("pos", foreground=COLORS["ok"])
        self.tree.tag_configure("neg", foreground=COLORS["err"])
        self.tree.tag_configure("warnrow", foreground=COLORS["warn"])
        self.tree.tag_configure("empty", foreground=COLORS["muted"])
        vsb = ttk.Scrollbar(holder, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")

        self.empty_hint = tk.Label(
            holder, text="尚未生成计划\n① 更新行情  ② 生成计划",
            bg=COLORS["panel"], fg=COLORS["muted"],
            font=(self.font_family, 12), justify="center",
        )
        self.empty_hint.place(relx=0.5, rely=0.5, anchor="center")

        buy_head = tk.Frame(parent, bg=COLORS["panel"])
        buy_head.grid(row=2, column=0, sticky="ew", padx=10, pady=(4, 2))
        tk.Label(buy_head, text="建议采购清单", bg=COLORS["panel"], fg=COLORS["fg"],
                 font=(self.font_family, 10, "bold")).pack(side="left")
        self.buy_count_label = tk.Label(buy_head, text="", bg=COLORS["panel"],
                                        fg=COLORS["muted"], font=(self.font_family, 9))
        self.buy_count_label.pack(side="right")
        buy_holder = tk.Frame(parent, bg=COLORS["panel"])
        buy_holder.grid(row=3, column=0, sticky="nsew", padx=(10, 6), pady=(0, 10))
        buy_holder.grid_rowconfigure(0, weight=1)
        buy_holder.grid_columnconfigure(0, weight=1)
        self.buy_text = self._make_text(buy_holder, height=7)
        self.buy_text.grid(row=0, column=0, sticky="nsew")
        buy_vsb = ttk.Scrollbar(buy_holder, orient="vertical", command=self.buy_text.yview)
        self.buy_text.configure(yscrollcommand=buy_vsb.set)
        buy_vsb.grid(row=0, column=1, sticky="ns")
        self._set_text(self.buy_text,
                       "暂无采购需求。\n生成计划后，这里会列出需要买入/兑换的材料及最高可接受单价。")

    def _build_log_pane(self, parent: tk.Frame) -> None:
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(1, weight=1)
        header = tk.Frame(parent, bg=COLORS["panel"])
        header.grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 4))
        header.grid_columnconfigure(0, weight=1)
        tk.Label(header, text="运行日志", bg=COLORS["panel"], fg=COLORS["fg"],
                 font=(self.font_family, 11, "bold")).grid(row=0, column=0, sticky="w")
        self.btn_probe = self._header_button(header, "识别当前界面", self.on_probe_screen)
        self.btn_probe.grid(row=0, column=1, sticky="e", padx=(0, 6))
        self.btn_record = self._header_button(header, "录制界面样本(120s)", self.on_record_screens)
        self.btn_record.grid(row=0, column=2, sticky="e", padx=(0, 6))
        self.btn_debug = self._header_button(header, "打开调试窗口", self.on_open_debug_console)
        self.btn_debug.grid(row=0, column=3, sticky="e", padx=(0, 6))
        self.btn_clear_log = self._header_button(header, "清空", self.on_clear_log)
        self.btn_clear_log.grid(row=0, column=4, sticky="e")

        holder = tk.Frame(parent, bg=COLORS["panel"])
        holder.grid(row=1, column=0, sticky="nsew", padx=(8, 6), pady=(0, 10))
        holder.grid_rowconfigure(0, weight=1)
        holder.grid_columnconfigure(0, weight=1)
        self.log_text = self._make_text(holder, height=20, wrap="word")
        self.log_text.grid(row=0, column=0, sticky="nsew")
        vsb = ttk.Scrollbar(holder, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=vsb.set)
        vsb.grid(row=0, column=1, sticky="ns")
        self._setup_log_tags()

    def _header_button(self, parent: tk.Widget, text: str,
                       command: Callable[[], None]) -> tk.Button:
        return tk.Button(parent, text=text, command=command, bg=COLORS["btn"],
                         fg=COLORS["muted"], activebackground=COLORS["btn_active"],
                         activeforeground=COLORS["fg"], relief="flat", bd=0, padx=10, pady=1,
                         cursor="hand2", font=(self.font_family, 8))

    def _make_text(self, parent: tk.Widget, height: int = 8, wrap: str = "word") -> tk.Text:
        return tk.Text(
            parent, height=height, wrap=wrap, bg=COLORS["bg"], fg=COLORS["fg"],
            insertbackground=COLORS["fg"], selectbackground=COLORS["accent_dark"],
            relief="flat", bd=0, padx=9, pady=7, spacing1=1, spacing3=1,
            highlightthickness=1, highlightbackground=COLORS["border"],
            highlightcolor=COLORS["border"], font=(self.font_family, 9),
        )

    def _setup_log_tags(self) -> None:
        self.log_text.tag_configure("ts", foreground="#6f7580")
        self.log_text.tag_configure("info", foreground="#cfd3da")
        self.log_text.tag_configure("ok", foreground=COLORS["ok"])
        self.log_text.tag_configure("warn", foreground=COLORS["warn"])
        self.log_text.tag_configure("error", foreground=COLORS["err"])
        self.log_text.tag_configure("action", foreground="#6cb6ff")
        self.log_text.tag_configure("debug", foreground="#8b8f98")
        self._set_text_state(self.log_text, "disabled")

    # -- 底部按钮 ----------------------------------------------------------
    def _build_bottom_bar(self) -> None:
        bar = tk.Frame(self, bg=COLORS["bg"])
        bar.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 10))
        for col in range(9):
            bar.grid_columnconfigure(col, weight=0)
        bar.grid_columnconfigure(7, weight=1)

        self.btn_market = self._big_button(bar, "更新行情", self.on_update_market, col=0)
        self.btn_plan = self._big_button(bar, "生成计划", self.on_generate_plan, col=1)
        self.btn_start = self._big_button(bar, "开始自动制造 (F9)", self.on_start_automation,
                                          col=2, bg=COLORS["start"], active=COLORS["start_active"])
        self.btn_stop = self._big_button(bar, "暂停/停止 (F12)", self.on_stop_automation,
                                         col=3, bg=COLORS["stop"], active=COLORS["stop_active"])
        self.btn_dry = self._big_button(bar, "", self.on_toggle_dry_run, col=4)
        self.btn_data = self._big_button(bar, "打开数据目录", self.on_open_data, col=5)
        self.btn_settings = self._big_button(bar, "设置", self.on_settings, col=6)
        self.btn_quit = self._big_button(bar, "退出", self._on_close, col=8, bg=COLORS["btn"],
                                         active=COLORS["btn_active"])
        self._refresh_dry_button()

    def _big_button(self, parent: tk.Widget, text: str, command: Callable[[], None],
                    col: int, bg: str | None = None, active: str | None = None) -> tk.Button:
        btn = tk.Button(
            parent, text=text, command=command,
            bg=bg or COLORS["btn"], fg=COLORS["fg"],
            activebackground=active or COLORS["btn_active"], activeforeground=COLORS["fg"],
            disabledforeground="#6b7080", relief="flat", bd=0,
            padx=13, pady=6, cursor="hand2", font=(self.font_family, 10, "bold"),
            highlightthickness=0,
        )
        btn.grid(row=0, column=col, padx=(0, 7), sticky="w")
        return btn

    # ================================================================ 日志
    def _log(self, msg: str, level: str = "info") -> None:
        if threading.current_thread() is not threading.main_thread():
            self._q.put(("log", msg, level))
            return
        self._append_log(msg, level)

    def _append_log(self, msg: str, level: str = "info") -> None:
        if self._closing:
            return
        level = level if level in ("info", "ok", "warn", "error", "action", "debug") else "info"
        if level == "error":
            self._last_log_error = msg
            self._error_seq += 1
        prefix = {"info": "INFO", "ok": " OK ", "warn": "WARN", "error": "ERR ",
                  "action": "ACT ", "debug": "DBG "}[level]
        self._set_text_state(self.log_text, "normal")
        self.log_text.insert("end", f"[{time.strftime('%H:%M:%S')}] ", ("ts",))
        self.log_text.insert("end", f"{prefix} {msg}\n", (level,))
        try:
            lines = int(self.log_text.index("end-1c").split(".")[0])
            if lines > 1500:
                self.log_text.delete("1.0", "400.0")
        except Exception:  # noqa: BLE001
            pass
        self.log_text.see("end")
        self._set_text_state(self.log_text, "disabled")

    def _log_intro(self) -> None:
        self._log(f"DFAuto v{__version__} 启动 · Python {os.sys.version.split()[0]}",
                  "action")
        self._log(f"权限：{'管理员 ✓' if self.is_admin else '普通用户 ✗（游戏若为管理员，键鼠会被拦截）'}",
                  "ok" if self.is_admin else "warn")
        self._log(f"项目目录：{config_mod.ROOT}")
        for dotted, label in (("dfauto.market.sources", "行情模块"),
                              ("dfauto.planner", "计划模块"),
                              ("dfauto.automation", "自动化模块")):
            ok, detail = _module_available(dotted)
            self._log(f"{label}：{'就绪' if ok else '未就绪（' + (detail or '未实现') + '）'}",
                      "info" if ok else "warn")
        if str(config_mod.SRC) not in os.sys.path:
            os.sys.path.insert(0, str(config_mod.SRC))
        self._log("热键：F9 开始自动制造 / F12 急停。首次使用请保持「干跑」观察日志。", "warn")
        if self.safety.dry_run:
            self._log("当前为干跑模式：只识别与记录，不会真的点击。", "warn")

    def _set_status(self, text: str, level: str = "info") -> None:
        """更新状态栏提示行（与日志互补，放最近一次任务结果/错误）。"""
        if self._closing or not hasattr(self, "status_msg"):
            return
        palette = {"info": COLORS["muted"], "ok": COLORS["ok"],
                   "warn": COLORS["warn"], "err": COLORS["err"]}
        text = str(text)
        if len(text) > 150:
            text = text[:147] + "…"
        try:
            self.status_msg.configure(text=text, fg=palette.get(level, COLORS["muted"]))
        except Exception:  # noqa: BLE001
            pass

    def _set_text(self, widget: tk.Text, text: str) -> None:
        self._set_text_state(widget, "normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        self._set_text_state(widget, "disabled")

    @staticmethod
    def _set_text_state(widget: tk.Text, state: str) -> None:
        try:
            widget.configure(state=state)
        except Exception:  # noqa: BLE001
            pass

    def on_clear_log(self) -> None:
        self._set_text_state(self.log_text, "normal")
        self.log_text.delete("1.0", "end")
        self._set_text_state(self.log_text, "disabled")
        self._log("日志已清空。")

    # ================================================================ 事件泵
    def _drain_queue(self) -> None:
        if self._closing:
            return
        try:
            while True:
                event = self._q.get_nowait()
                try:
                    self._handle_event(event)
                except Exception as exc:  # noqa: BLE001 - 单个事件异常不能打断泵
                    self._log(f"界面事件处理异常：{exc!r}\n{traceback.format_exc(limit=2)}", "error")
        except queue.Empty:
            pass
        if not self._closing:
            self.after(80, self._drain_queue)

    def _handle_event(self, event: tuple[Any, ...]) -> None:
        kind = event[0]
        if kind == "log":
            self._append_log(event[1], event[2])
        elif kind == "market_ok":
            self._on_market_ok(event[1], event[2], event[3])
        elif kind == "market_err":
            self._on_task_failed("market", event[1])
        elif kind == "plan_ok":
            self._on_plan_ok(event[1])
        elif kind == "plan_err":
            self._on_task_failed("plan", event[1])
        elif kind == "window":
            self._on_window_info(event[1])
        elif kind == "automation_started":
            self._on_automation_started(event[1])
        elif kind == "automation_failed":
            self._on_task_failed("automation", event[1])
        elif kind == "automation_stopped":
            self._on_automation_stopped(event[1])
        elif kind == "automation_finished":
            self._busy["automation"] = False
        elif kind == "probe_ok":
            self._on_probe_ok(event[1], event[2], event[3], event[4], event[5])
        elif kind == "probe_err":
            self._busy["probe"] = False
            if hasattr(self, "btn_probe"):
                self.btn_probe.configure(state="normal", text="识别当前界面")
            self._log(f"识别当前界面失败：{event[1]}", "error")
            self._set_status(f"识别失败：{event[1]}", "err")
        elif kind == "record_line":
            self._log(f"[录制] {event[1]}", "debug")
        elif kind == "record_done":
            self._on_record_done(event[1], event[2])
        elif kind == "hotkey":
            if event[1] == "start":
                self._log("热键 F9：开始请求", "action")
                self.on_start_automation()
            else:
                self._log("热键 F12：急停", "action")
                self.on_stop_automation()
        elif kind == "refresh_window":
            self._scan_game_async()
        else:
            self._log(f"未知界面事件：{event!r}", "debug")

    # ================================================================ 状态刷新
    def _tick(self) -> None:
        if self._closing:
            return
        self._tick_count += 1
        try:
            self._refresh_mode_card()
            self._refresh_supervisor_status()
            self._refresh_runner_state()
            if self._tick_count % 5 == 0:
                self._scan_game_async()
        finally:
            if not self._closing:
                self.after(1000, self._tick)

    def _refresh_mode_card(self) -> None:
        st = self.safety.stats()
        if self.safety.dry_run:
            text = f"干跑 DRY-RUN · 动作 {st['actions_window']}/{max(0, st['max_actions_per_minute'])} 次/分"
            color = COLORS["warn"]
        else:
            text = (f"实跑 REAL · 动作 {st['actions_window']}/{max(0, st['max_actions_per_minute'])} 次/分"
                    f" · 本小时花费 {st['hour_spend']:,}")
            color = COLORS["err"]
        if st["stopped"]:
            text += " · 已急停"
            color = COLORS["err"]
        self.card_mode_val.configure(text=text, fg=color)

    def _refresh_dry_button(self) -> None:
        if self.safety.dry_run:
            self.btn_dry.configure(text="干跑：开", bg=COLORS["btn"], fg=COLORS["warn"])
        else:
            self.btn_dry.configure(text="干跑：关（实跑）", bg=COLORS["btn"], fg=COLORS["err"])

    def _runner_is_running(self) -> bool:
        if self.runner is None:
            return False
        try:
            value = getattr(self.runner, "is_running", False)
            return bool(value() if callable(value) else value)
        except Exception:  # noqa: BLE001
            return False

    def _refresh_runner_state(self) -> None:
        if self.runner is None:
            return
        running = self._runner_is_running()
        if running != self._runner_running:
            self._runner_running = running
            self._update_run_buttons()
            if running:
                self._log("自动制造运行中…", "ok")
            else:
                self._log("自动制造已结束/停止。", "warn")

    def _update_run_buttons(self) -> None:
        if self._runner_running:
            self.btn_start.configure(state="disabled")
            self.btn_stop.configure(state="normal")
        else:
            self.btn_start.configure(state="normal")
            self.btn_stop.configure(state="normal")

    # ================================================================ 窗口检测
    def _scan_game_async(self) -> None:
        if self._busy["window"] or self._closing:
            return
        self._busy["window"] = True

        def work() -> None:
            info: dict[str, Any] = {"found": False}
            try:
                win = winio.find_game_window()
                if win is not None:
                    try:
                        cw, ch = win.client_size()
                    except Exception:  # noqa: BLE001
                        cw = ch = 0
                    info = {
                        "found": True, "title": win.title, "w": cw, "h": ch,
                        "fg": bool(win.is_foreground()), "hwnd": int(win.hwnd),
                    }
            except Exception as exc:  # noqa: BLE001
                info = {"found": False, "error": str(exc)}
            self._q.put(("window", info))

        threading.Thread(target=work, name="dfauto-window", daemon=True).start()

    def _on_window_info(self, info: dict[str, Any]) -> None:
        self._busy["window"] = False
        self._win_info = info or {"found": False}
        if not self._closing:
            self._render_window_card()

    def _render_window_card(self) -> None:
        info = self._win_info
        if info.get("found"):
            title = str(info.get("title") or "三角洲行动")
            w, h = int(info.get("w") or 0), int(info.get("h") or 0)
            fg = bool(info.get("fg"))
            state = "前台" if fg else "后台"
            self.card_game_val.configure(
                text=f"● {title} · {w}×{h} · {state}",
                fg=COLORS["ok"] if fg else COLORS["warn"],
            )
        else:
            self.card_game_val.configure(text="未检测到游戏窗口（请窗口化启动游戏）",
                                         fg=COLORS["muted"])

    # ================================================================ 行情
    def on_update_market(self) -> None:
        if self._busy["market"]:
            self._log("行情正在更新中，请稍候…", "warn")
            return
        self._busy["market"] = True
        self.btn_market.configure(state="disabled", text="更新中…")
        self.card_market_val.configure(text="更新中…（数据源限速，可能需要 10~90 秒）",
                                       fg=COLORS["warn"])
        self._log("开始更新行情（数据源限速，通常 10~90 秒，请勿关闭窗口）…", "action")
        cfg = self.cfg

        def work() -> None:
            try:
                quotes, source, ts = load_market_sync(cfg)
                self._q.put(("market_ok", quotes, source, ts))
            except Exception as exc:  # noqa: BLE001
                self._q.put(("market_err", str(exc)))

        threading.Thread(target=work, name="dfauto-market", daemon=True).start()

    def _on_market_ok(self, quotes: dict[str, Any], source: str, ts: float) -> None:
        self._busy["market"] = False
        self.btn_market.configure(state="normal", text="更新行情")
        self.quotes = quotes or {}
        self.market_source = source or _source_of(self.quotes, "unknown")
        self.market_ts = float(ts or time.time())
        stamp = time.strftime("%H:%M:%S", time.localtime(self.market_ts))
        self.card_market_val.configure(
            text=f"{self.market_source} · {stamp} · {len(self.quotes)} 条", fg=COLORS["ok"])
        self._log(f"行情更新完成：{len(self.quotes)} 条（来源 {self.market_source}，{stamp}）", "ok")
        self._set_status(f"行情已更新：{self.market_source} · {len(self.quotes)} 条 · {stamp}", "ok")
        if len(self.quotes) < 5:
            self._log("行情条数偏少，数据源可能不完整，计划结果仅供参考。", "warn")

    # ================================================================ 计划
    def on_generate_plan(self) -> None:
        if self._busy["plan"]:
            self._log("计划正在生成中，请稍候…", "warn")
            return
        self._busy["plan"] = True
        self.btn_plan.configure(state="disabled", text="生成中…")
        if self.quotes:
            self._log(f"开始生成计划（行情 {len(self.quotes)} 条）…", "action")
        else:
            self._log("尚未更新行情，将尝试让计划模块自行取数…", "warn")
        cfg = self.cfg
        quotes = dict(self.quotes) if self.quotes else None

        def work() -> None:
            try:
                plan = build_plan_sync(cfg, quotes)
                self._q.put(("plan_ok", plan))
            except Exception as exc:  # noqa: BLE001
                self._q.put(("plan_err", str(exc)))

        threading.Thread(target=work, name="dfauto-plan", daemon=True).start()

    def _on_plan_ok(self, plan: Any) -> None:
        self._busy["plan"] = False
        self.btn_plan.configure(state="normal", text="生成计划")
        self.plan = plan
        self._render_plan()
        n = len(getattr(plan, "options", []) or [])
        self._log(f"计划生成完成：{n} 个候选方案。", "ok")
        self._set_status(f"计划已生成：{n} 个候选方案 · 可开始干跑观察", "ok")
        for warning in list(getattr(plan, "warnings", []) or [])[:6]:
            self._log(f"计划警告：{warning}", "warn")

    def _on_task_failed(self, kind: str, message: str) -> None:
        """统一处理行情/计划/自动化失败：恢复按钮、写日志、更新状态栏。"""
        if kind == "market":
            self._busy["market"] = False
            self.btn_market.configure(state="normal", text="更新行情")
            self.card_market_val.configure(text="更新失败（详见日志）", fg=COLORS["err"])
            self._log(f"行情更新失败：{message}", "error")
            self._set_status(f"行情更新失败：{message}", "err")
        elif kind == "plan":
            self._busy["plan"] = False
            self.btn_plan.configure(state="normal", text="生成计划")
            self._log(f"生成计划失败：{message}", "error")
            self._set_status(f"生成计划失败：{message}", "err")
        elif kind == "automation":
            self._busy["automation"] = False
            self._runner_running = False
            self.btn_start.configure(state="normal", text="开始自动制造 (F9)")
            detail = message
            if self._error_seq > self._start_error_seq and self._last_log_error:
                detail = f"{self._last_log_error}"
            self._log(f"自动制造启动失败：{message}", "error")
            self._set_status(f"启动失败：{detail}", "err")
        else:
            self._log(f"任务失败（{kind}）：{message}", "error")
            self._set_status(f"任务失败（{kind}）：{message}", "err")

    def _warmup_async(self) -> None:
        """后台预热 OCR / 会话模块，让首次「识别当前界面」从 ~10s 降到 ~2s。"""
        if self._closing:
            return

        def work() -> None:
            started = time.time()
            try:
                # 只导入模块，不访问游戏窗口
                from . import flows, session  # noqa: F401
                from . import perception as perception_mod

                import numpy as np

                perception_mod.legacy_ocr().read(np.full((96, 384, 3), 255, dtype=np.uint8),
                                                 min_score=0.0)
                self._q.put(("log", f"OCR 引擎预热完成（{time.time() - started:.1f}s）", "debug"))
            except Exception as exc:  # noqa: BLE001 - 预热失败不影响手动使用
                self._q.put(("log", f"OCR 预热跳过：{type(exc).__name__}: {exc}", "debug"))

        threading.Thread(target=work, name="dfauto-warmup", daemon=True).start()

    # ================================================================ 调试探针
    def on_open_debug_console(self) -> None:
        """启动只读 Debug Console（独立进程；不点击、不按键、不写生产 ROI）。"""
        if getattr(sys, "frozen", False):
            self._log("EXE 模式请使用安装目录下的“启动DebugConsole.bat”打开只读调试窗口。", "warn")
            return
        try:
            env = dict(os.environ)
            src = str(config_mod.ROOT / "src")
            env["PYTHONPATH"] = src + os.pathsep + env.get("PYTHONPATH", "")
            env["PYTHONUTF8"] = "1"
            env["PYTHONIOENCODING"] = "utf-8"
            subprocess.Popen(
                [sys.executable, "-m", "dfauto.debug_console"],
                cwd=str(config_mod.ROOT), env=env,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            self._log("已启动只读调试窗口（独立进程，仅截图/OCR/ROI 预览，不操作游戏）。", "ok")
        except Exception as exc:  # noqa: BLE001
            self._log(f"打开调试窗口失败：{type(exc).__name__}: {exc}", "error")

    def on_probe_screen(self) -> None:
        """「识别当前界面」：截图 + OCR + 分类，把结果写进日志（后台线程，不点击）。"""
        if self._busy.get("probe"):
            self._log("识别任务正在执行中，请稍候…", "warn")
            return
        self._busy["probe"] = True
        if hasattr(self, "btn_probe"):
            self.btn_probe.configure(state="disabled", text="识别中…")
        self._log("开始识别当前游戏界面（截图 + OCR + 分类，仅识别不点击）…", "action")
        self._set_status("正在识别当前游戏界面…", "warn")
        cfg = self.cfg

        def work() -> None:
            try:
                from .flows import GameFlows  # type: ignore[attr-defined]
                from .session import GameSession  # type: ignore[attr-defined]

                session = GameSession(cfg, dry_run=True)
                if not session.ensure_window():
                    self._q.put(("probe_err", "未找到游戏窗口《三角洲行动》，请先窗口化打开游戏"))
                    return
                flows = GameFlows(session)
                key = str(flows.screen(force=True) or "unknown")
                lines = session.read()
                score = 0.0
                try:
                    score = float(getattr(session._frame, "screen_score", 0.0) or 0.0)
                except Exception:  # noqa: BLE001
                    pass
                try:
                    zh = session.screen_name()
                except Exception:  # noqa: BLE001
                    zh = key
                texts = [ln.text for ln in lines][:15]
                self._q.put(("probe_ok", key, str(zh), score, texts, len(lines)))
            except Exception as exc:  # noqa: BLE001
                self._q.put(("probe_err", f"{type(exc).__name__}: {exc}"))

        threading.Thread(target=work, name="dfauto-probe", daemon=True).start()

    def _on_probe_ok(self, key: str, zh: str, score: float, texts: list[str],
                     total: int) -> None:
        self._busy["probe"] = False
        if hasattr(self, "btn_probe"):
            self.btn_probe.configure(state="normal", text="识别当前界面")
        ocr = "，".join(texts) if texts else "（未识别到文本）"
        self._log(f"当前界面: {key}({zh}) 置信度 {score:.1f} | "
                  f"OCR({len(texts)}/{total} 行): {ocr}", "ok")
        self._set_status(f"当前界面: {key}({zh}) · 置信度 {score:.1f} · 共 {total} 行文本", "ok")

    # ================================================================ 校准录制
    def on_record_screens(self) -> None:
        """「录制界面样本」：后台调用 tools/record_screens.py 录 120 秒（只截图不发输入）。"""
        if self._busy.get("record"):
            self._log("正在录制界面样本，请等待完成…", "warn")
            return
        if getattr(sys, "frozen", False):
            self._log("打包版不包含 tools/record_screens.py，无法录制；"
                      "请用源码模式（启动.bat + .venv）再录制，或手动运行该脚本。", "error")
            self._set_status("录制不可用：打包版未包含录制脚本", "err")
            return
        script = config_mod.ROOT / "tools" / "record_screens.py"
        if not script.exists():
            self._log(f"录制脚本未就绪：{script} 不存在（该脚本由自动化 agent 提供）。", "error")
            self._set_status("录制不可用：tools/record_screens.py 不存在", "err")
            return
        out_dir = config_mod.DATA / "calibration"
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except Exception as exc:  # noqa: BLE001
            self._log(f"创建样本目录失败：{exc}", "error")
            return
        self._busy["record"] = True
        if hasattr(self, "btn_record"):
            self.btn_record.configure(state="disabled", text="录制中…(120s)")
        self._log(f"开始录制界面样本（120 秒，仅截图不发键鼠）：{out_dir}", "action")
        self._log("请在录制期间手动在游戏里切换各个界面（大厅/特勤处/制造页/部门/交易行）。", "info")
        self._set_status("正在录制界面样本（120s，仅截图）…", "warn")
        env = os.environ.copy()
        env["PYTHONPATH"] = str(config_mod.SRC)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"

        def work() -> None:
            proc = None
            try:
                proc = subprocess.Popen(
                    [sys.executable, str(script), "--seconds", "120", "--out", str(out_dir)],
                    cwd=str(config_mod.ROOT), env=env,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding="utf-8", errors="replace",
                )
                self._record_proc = proc
                assert proc.stdout is not None
                for line in proc.stdout:
                    line = line.rstrip()
                    if line:
                        self._q.put(("record_line", line))
                rc = proc.wait()
                self._q.put(("record_done", rc, str(out_dir)))
            except Exception as exc:  # noqa: BLE001
                self._q.put(("record_done", -1, f"{type(exc).__name__}: {exc}"))
            finally:
                self._record_proc = None

        threading.Thread(target=work, name="dfauto-record", daemon=True).start()

    def _on_record_done(self, rc: int, out_dir: str) -> None:
        self._busy["record"] = False
        if hasattr(self, "btn_record"):
            self.btn_record.configure(state="normal", text="录制界面样本(120s)")
        if rc == 0:
            self._log(f"界面样本录制完成，已保存到：{out_dir}", "ok")
            self._set_status(f"录制完成：样本目录 {out_dir}", "ok")
        else:
            self._log(f"界面样本录制结束（退出码 {rc}）：{out_dir}", "warn")
            self._set_status(f"录制结束（退出码 {rc}），详见日志", "warn")

    def _plan_rows(self) -> list[tuple[str, Any]]:
        """展开计划为 (设施, CraftOption) 列表；按 ``plan.options`` 排序显示。"""
        plan = self.plan
        rows: list[tuple[str, Any]] = []
        for opt in getattr(plan, "options", []) or []:
            rows.append((str(_get(opt, "facility", "") or ""), opt))
        if not rows:
            slots = getattr(plan, "slots", None) or {}
            if isinstance(slots, Mapping):
                for facility, options in slots.items():
                    for opt in options or []:
                        rows.append((str(facility), opt))
        return rows

    def _render_plan(self) -> None:
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        rows = self._plan_rows()
        total_profit = 0
        total_pph = 0.0
        for idx, (facility, opt) in enumerate(rows):
            output = str(_get(opt, "output", "") or "?")
            qty = int(_get(opt, "output_qty", 1) or 1)
            craft_s = float(_get(opt, "craft_seconds", 0) or 0)
            materials = list(_get(opt, "materials", []) or [])
            material_cost = _get(opt, "material_cost", None)
            if material_cost is None:
                material_cost = sum(int(_get(m, "qty", 0) or 0) * int(_get(m, "unit_price", 0) or 0)
                                    for m in materials)
            material_cost = int(material_cost or 0)
            unit_price = int(_get(opt, "sell_price", 0) or 0)
            gross = unit_price * qty
            fee_rate = _fnum(_get(opt, "fee_rate")) or 0.0
            fee_rate = min(max(fee_rate, 0.0), 1.0)
            fee = int(round(gross * fee_rate))
            profit = _get(opt, "profit", None)
            profit = int(profit) if profit is not None else gross - material_cost - fee
            pph = float(_fnum(_get(opt, "profit_per_hour")) or 0.0)
            trend = float(_fnum(_get(opt, "trend_score")) or 0.0)
            tags: list[str] = ["odd" if idx % 2 else "even"]
            if profit < 0:
                tags.append("neg")
            self.tree.insert("", "end", iid=f"row{idx}", tags=tuple(tags), values=(
                facility or str(_get(opt, "facility", "") or ""),
                output,
                f"×{qty}",
                f"{craft_s / 60.0:.1f}",
                f"{material_cost:,}",
                f"{gross:,}",
                f"{fee:,}",
                f"{profit:,}",
                f"{pph:,.0f}",
                f"{trend:.2f}",
            ))
            total_profit += profit
            total_pph += pph

        if rows:
            self.empty_hint.place_forget()
            stamp = time.strftime("%H:%M:%S", time.localtime(
                float(_get(self.plan, "generated_at", time.time()) or time.time())))
            self.plan_sum_label.configure(
                text=f"{len(rows)} 项 · 利润合计 {total_profit:,} · 小时利润 {total_pph:,.0f}/h · 生成于 {stamp}",
                fg=COLORS["fg"],
            )
        else:
            self.empty_hint.place(relx=0.5, rely=0.5, anchor="center")
            self.plan_sum_label.configure(text="计划中没有可用方案", fg=COLORS["warn"])
            self._log("计划中没有可用方案：可能是行情不足或配方库为空。", "warn")
        self._render_buy_list()

    def _render_buy_list(self) -> None:
        needs = list(getattr(self.plan, "buy_list", []) or [])
        lines: list[str] = []
        for need in needs:
            name = str(_get(need, "name", "") or "?")
            qty = int(_get(need, "qty", 0) or 0)
            max_price = _get(need, "max_unit_price", None)
            max_price = int(max_price) if max_price is not None else 0
            obtain = str(_get(need, "obtain", "market") or "market")
            via = list(_get(need, "via", []) or [])
            reason = str(_get(need, "reason", "") or "")
            line = f"· {name} ×{qty}    最高可接受单价 {max_price:,}"
            if via:
                line += f"（兑换：{' + '.join(str(v) for v in via)}）"
            else:
                line += f"（{obtain}）"
            if reason:
                line += f"    {reason}"
            lines.append(line)
        if lines:
            self._set_text(self.buy_text, "\n".join(lines))
            self.buy_count_label.configure(text=f"共 {len(lines)} 项")
        else:
            self._set_text(self.buy_text,
                           "暂无采购需求（材料充足，或当前计划不含采购步骤）。")
            self.buy_count_label.configure(text="")

    # ================================================================ 自动化
    def on_start_automation(self) -> None:
        """F9：唯一入口 = SupervisorRuntime（旧 AutomationRunner 不再被 F9 使用）。

        5E 安全约束：默认 OFF；必须显式切 OBSERVE；只允 dry-run；安全锁未解除拒绝。
        """
        if self._busy["automation"]:
            self._log("正在启动 Supervisor，请稍候…", "warn")
            return
        if self._runner_running:
            self._log("Supervisor 已在运行中（F12 可急停）。", "warn")
            return
        if self.plan is None:
            self._log("尚未生成计划：请先「更新行情」→「生成计划」。", "error")
            return
        decision = decide_gui_start(
            mode=self.mode_controller.state.mode, dry_run=True,
            supervisor_available=True, already_running=self._runner_running,
            safety_known=True,
            runtime_locked=bool(self.mode_controller.state.needs_unlock))
        if not decision.allowed:
            self._log(f"F9 启动被拒绝：{decision.reason}", "warn")
            self._set_status(f"Supervisor 拒绝启动：{decision.reason}", "warn")
            return
        self.safety.reset()
        self.safety.dry_run = True   # 5E：F9 永不真实执行
        self._start_error_seq = self._error_seq
        self._busy["automation"] = True
        self.btn_start.configure(state="disabled", text="启动中…")
        self._log("F9 → SupervisorRuntime（OBSERVE / dry-run，不点击）", "action")
        cfg, plan = self.cfg, self.plan

        def work() -> None:
            try:
                from .gui_supervisor import build_gui_supervisor
                runtime, meta = build_gui_supervisor(
                    cfg, plan, log_cb=self._automation_log, operator="gui")
                count = runtime.start()
                self._q.put(("automation_started", runtime))
                self._q.put(("log", f"Supervisor 已入队 {count} 个任务（dry-run）", "ok"))
                result = runtime.drain()
                self._q.put(("automation_stopped", result.to_dict()))
            except Exception as exc:  # noqa: BLE001
                self._q.put(("automation_failed",
                             f"Supervisor 启动/执行失败：{type(exc).__name__}: {exc}\n"
                             f"{traceback.format_exc(limit=3)}"))
            finally:
                self._q.put(("automation_finished", None))

        threading.Thread(target=work, name="dfauto-supervisor", daemon=True).start()

    def _automation_log(self, msg: str, level: str = "info") -> None:
        """AutomationRunner 的 log_cb；可能在任意线程调用。"""
        self._log(str(msg), level if level in ("info", "ok", "warn", "error", "action", "debug") else "info")

    def _on_automation_started(self, runner: Any) -> None:
        self._busy["automation"] = False
        from .supervisor.runtime import SupervisorRuntime
        if not isinstance(runner, SupervisorRuntime):
            self._runner_running = False
            self.btn_start.configure(state="normal")
            self._log("拒绝非 Supervisor 执行器（旧 AutomationRunner 不得接管 F9）", "error")
            return
        self.supervisor_runtime = runner
        self.runner = runner
        self._runner_running = True
        self.btn_start.configure(state="disabled", text="开始自动制造 (F9)")
        self.btn_stop.configure(state="normal")
        self._log("Supervisor 已启动（OBSERVE / dry-run）。F12 急停。", "ok")
        self._set_status("Supervisor 运行中（OBSERVE · dry-run）· F12 急停", "ok")

    def _on_automation_stopped(self, payload: Any) -> None:
        self._busy["automation"] = False
        self._runner_running = False
        self.btn_start.configure(state="normal", text="开始自动制造 (F9)")
        self.btn_stop.configure(state="normal", text="暂停/停止 (F12)")
        self._log(f"Supervisor 已停止：{payload!r}", "warn")
        runtime = self.supervisor_runtime
        if runtime is not None:
            try:
                if runtime._stopped_reason and runtime._stopped_reason != "drained":
                    self.mode_controller.trigger_safety_stop(runtime._stopped_reason)
                else:
                    runtime.stop(reason="drained", clean=True)
            except Exception as exc:  # noqa: BLE001
                self._log(f"停止收口异常：{exc}", "error")
        self._set_status("Supervisor 已停止（重启不会自动恢复真实执行）", "warn")

    def on_stop_automation(self) -> None:
        self.safety.emergency_stop("用户停止/F12")
        self._log("已触发急停：不会再执行新的点击动作。", "warn")
        runtime = self.supervisor_runtime
        if runtime is not None:
            def work() -> None:
                try:
                    runtime.stop(reason="manual", clean=True)
                    self._q.put(("automation_stopped", {"stopped": "manual"}))
                except Exception as exc:  # noqa: BLE001
                    self._q.put(("automation_stopped", f"stop() 异常：{exc}"))
            threading.Thread(target=work, name="dfauto-supervisor-stop", daemon=True).start()
            return
        runner = self.runner
        if runner is None:
            self._runner_running = False
            self.btn_start.configure(state="normal")
            return
        self.btn_stop.configure(state="disabled", text="停止中…")

        def work() -> None:
            try:
                runner.stop()
                self._q.put(("automation_stopped", "ok"))
            except Exception as exc:  # noqa: BLE001
                self._q.put(("automation_stopped", f"stop() 异常：{exc}"))

        threading.Thread(target=work, name="dfauto-stop", daemon=True).start()

    # ================================================================ 其它按钮
    def on_toggle_dry_run(self) -> None:
        """5E：GUI 不得关闭干跑；真实提交权限本阶段关闭。"""
        if not self.safety.dry_run:
            self._log("5E 禁止 GUI 关闭干跑：已恢复 dry_run=True", "warn")
        self.safety.dry_run = True
        self.cfg.setdefault("automation", {})["dry_run"] = True
        try:
            config_mod.save(self.cfg)
        except Exception as exc:  # noqa: BLE001
            self._log(f"保存配置失败：{exc}", "error")
        self._refresh_dry_button()
        self._log("干跑已锁定为开启（5E 只允许 dry-run）", "ok")

    def _refresh_supervisor_status(self) -> None:
        try:
            status = (self.supervisor_runtime.status()
                      if self.supervisor_runtime is not None else None)
            summary = format_status_summary(status)
            self.sup_status.configure(text=summary)
            mode = self.mode_controller.state.mode
            self.btn_sup_mode.configure(
                text=f"模式：{mode.value.upper()}（切换 OBSERVE/OFF）")
            locked = bool(self.mode_controller.state.needs_unlock)
            self.btn_sup_unlock.configure(state="normal" if locked else "disabled")
            self.card_mode_val.configure(
                text=f"Supervisor {mode.value.upper()} · dry-run 锁定 · "
                     + ("安全锁：需解锁" if locked else "安全锁：正常"),
                fg=COLORS["err"] if locked else COLORS["warn"])
        except Exception as exc:  # noqa: BLE001
            self._log(f"Supervisor 状态刷新失败：{exc}", "debug")

    def on_cycle_supervisor_mode(self) -> None:
        cur = self.mode_controller.state.mode
        target = (SupervisorMode.OFF if cur is SupervisorMode.OBSERVE
                  else SupervisorMode.OBSERVE)
        ok, reason = switch_mode_allowed(cur, target)
        if not ok:
            self._log(f"模式切换被拒绝：{reason}", "warn")
            return
        if target is SupervisorMode.OBSERVE:
            if not messagebox.askyesno(
                    "切换 OBSERVE",
                    "进入 OBSERVE 模式（仍为 dry-run，不真实点击/买卖）。继续？"):
                return
        try:
            set_mode(self.mode_controller, target)
        except Exception as exc:  # noqa: BLE001
            self._log(f"模式切换失败：{exc}", "error")
            return
        self._log(f"Supervisor 模式切换为 {target.value.upper()}（dry-run）", "ok")

    def on_supervisor_unlock(self) -> None:
        if not self.mode_controller.state.needs_unlock:
            self._log("当前无安全锁，无需解锁。", "info")
            return
        if not messagebox.askyesno(
                "确认解锁",
                "解锁将清除安全停止锁定（仍保持 dry-run，不会真实提交）。继续？"):
            return
        try:
            self.mode_controller.unlock(operator="gui", reason="GUI 显式确认解锁")
            if self.supervisor_runtime is not None and self.supervisor_runtime.ledger is not None:
                self.supervisor_runtime.ledger.unlock(
                    operator="gui", reason="GUI 显式确认解锁")
            self._log("安全锁已解除；真实执行仍被 5E 禁止。", "ok")
        except Exception as exc:  # noqa: BLE001
            self._log(f"解锁失败：{exc}", "error")

    def on_restart_admin(self) -> None:
        self._log("正在请求以管理员身份重启…", "action")
        try:
            ok = elevate.relaunch_elevated(["--gui"])
        except Exception as exc:  # noqa: BLE001
            self._log(f"提权失败：{exc!r}", "error")
            return
        if ok:
            self._log("已拉起管理员进程，本窗口即将关闭。", "ok")
            self.after(700, self._on_close)
        else:
            self._log("提权被取消或失败：请右键 启动.bat →「以管理员身份运行」。", "error")

    def on_open_data(self) -> None:
        target = config_mod.DATA
        try:
            target.mkdir(parents=True, exist_ok=True)
            os.startfile(str(target))  # type: ignore[attr-defined]
            self._log(f"已打开数据目录：{target}")
        except Exception as exc:  # noqa: BLE001
            self._log(f"打开数据目录失败：{exc}", "error")
            messagebox.showerror("打开失败", f"无法打开数据目录：\n{target}\n\n{exc}", parent=self)

    # ================================================================ 设置
    def on_settings(self) -> None:
        SettingsDialog(self)

    def apply_settings(self, values: dict[str, Any]) -> None:
        """由设置对话框调用；写入 config.yaml 并同步到内存/风控。"""
        auto = self.cfg.setdefault("automation", {})
        planner = self.cfg.setdefault("planner", {})
        market = self.cfg.setdefault("market", {})
        safety_cfg = self.cfg.setdefault("safety", {})
        planner["priority_items"] = list(values["priority_items"])
        market["fee_rate"] = values["fee_rate"]
        safety_cfg["max_spend_per_hour"] = values["max_spend_per_hour"]
        safety_cfg["max_spend_per_session"] = values["max_spend_per_session"]
        auto["max_actions_per_minute"] = values["max_actions_per_minute"]
        auto["dry_run"] = bool(values["dry_run"])
        self.safety.limits.max_spend_per_hour = int(values["max_spend_per_hour"])
        self.safety.limits.max_spend_per_session = int(values["max_spend_per_session"])
        self.safety.limits.max_actions_per_minute = int(values["max_actions_per_minute"])
        self.safety.dry_run = bool(values["dry_run"])
        self._refresh_dry_button()
        try:
            path = config_mod.save(self.cfg)
            self._log(f"设置已保存：{path}", "ok")
        except Exception as exc:  # noqa: BLE001
            self._log(f"设置保存失败：{exc}", "error")
            messagebox.showerror("保存失败", f"写入配置失败：\n{exc}", parent=self)
            return
        self._log(
            f"优先级物品 {len(values['priority_items'])} 个 · 手续费 {values['fee_rate']:.0%} · "
            f"每小时上限 {values['max_spend_per_hour']:,} · 动作 {values['max_actions_per_minute']}/分 · "
            f"干跑 {'开' if values['dry_run'] else '关'}",
            "info",
        )

    # ================================================================ 热键 / 生命周期
    def _start_hotkeys(self) -> None:
        try:
            hotkeys = GlobalHotkeys(
                on_start=lambda: self._q.put(("hotkey", "start")),
                on_stop=lambda: self._q.put(("hotkey", "stop")),
                start_key="F9", stop_key="F12",
                logger=lambda m: self._log(m, "debug"),
            )
            hotkeys.start()
            self._hotkeys = hotkeys
        except Exception as exc:  # noqa: BLE001
            self._log(f"全局热键启动失败：{exc!r}（可用界面按钮操作）", "error")

    def _on_close(self) -> None:
        if self._closing:
            return
        self._closing = True
        try:
            self.safety.emergency_stop("程序退出")
        except Exception:  # noqa: BLE001
            pass
        try:
            if self._record_proc is not None:
                self._record_proc.terminate()
        except Exception:  # noqa: BLE001
            pass
        try:
            if self.runner is not None:
                self.runner.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            if self._hotkeys is not None:
                self._hotkeys.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.destroy()
        except Exception:  # noqa: BLE001
            pass

    def report_callback_exception(self, exc: type[BaseException], value: BaseException, tb: Any) -> None:  # noqa: D401
        """Tk 回调异常统一进日志，避免弹原生 traceback 窗口。"""
        try:
            self._append_log(f"界面回调异常：{value!r}", "error")
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------- 设置对话框
class SettingsDialog(tk.Toplevel):
    """读写 config.yaml 的设置窗口（模态）。"""

    def __init__(self, app: DFAutoApp) -> None:
        super().__init__(app)
        self.app = app
        self.title("设置 - DFAuto")
        self.configure(bg=COLORS["bg"])
        self.resizable(False, False)
        self.transient(app)
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW", self.destroy)

        cfg = app.cfg
        auto = cfg.get("automation") or {}
        planner = cfg.get("planner") or {}
        market = cfg.get("market") or {}
        safety_cfg = cfg.get("safety") or {}

        self.var_priority = tk.StringVar(
            value=", ".join(str(x) for x in (planner.get("priority_items") or [])))
        self.var_fee = tk.StringVar(value=str(float(market.get("fee_rate", 0.13))))
        self.var_hour = tk.StringVar(value=str(int(safety_cfg.get("max_spend_per_hour", 3_000_000))))
        self.var_session = tk.StringVar(value=str(int(safety_cfg.get("max_spend_per_session", 20_000_000))))
        self.var_actions = tk.StringVar(value=str(int(auto.get("max_actions_per_minute", 24))))
        self.var_dry = tk.BooleanVar(value=bool(auto.get("dry_run", True)))

        box = tk.Frame(self, bg=COLORS["bg"], padx=18, pady=14)
        box.pack(fill="both", expand=True)
        box.grid_columnconfigure(1, weight=1)

        def row(idx: int, label: str, widget: tk.Widget, hint: str = "") -> None:
            tk.Label(box, text=label, bg=COLORS["bg"], fg=COLORS["fg"],
                     font=(app.font_family, 10)).grid(row=idx, column=0, sticky="w", pady=6)
            widget.grid(row=idx, column=1, sticky="ew", padx=(12, 0), pady=6)
            if hint:
                tk.Label(box, text=hint, bg=COLORS["bg"], fg=COLORS["muted"],
                         font=(app.font_family, 8)).grid(row=idx, column=2, sticky="w", padx=(8, 0))

        entry_kw = dict(bg=COLORS["panel2"], fg=COLORS["fg"], insertbackground=COLORS["fg"],
                        relief="flat", bd=0, highlightthickness=1,
                        highlightbackground=COLORS["border"], font=(app.font_family, 10))
        row(0, "优先级物品", tk.Entry(box, textvariable=self.var_priority, width=42, **entry_kw),
            "逗号分隔，命中加权重")
        row(1, "手续费率", tk.Entry(box, textvariable=self.var_fee, width=12, **entry_kw),
            "0~1，如 0.13 = 13%")
        row(2, "每小时花费上限", tk.Entry(box, textvariable=self.var_hour, width=18, **entry_kw),
            "哈夫币")
        row(3, "本次会话上限", tk.Entry(box, textvariable=self.var_session, width=18, **entry_kw),
            "哈夫币")
        row(4, "每分钟动作上限", tk.Entry(box, textvariable=self.var_actions, width=12, **entry_kw),
            "防限频/防检测")
        dry = tk.Checkbutton(box, text="干跑模式（只识别、不点击；强烈建议首次开启）",
                             variable=self.var_dry, bg=COLORS["bg"], fg=COLORS["warn"],
                             activebackground=COLORS["bg"], activeforeground=COLORS["warn"],
                             selectcolor=COLORS["panel2"], font=(app.font_family, 10),
                             highlightthickness=0, anchor="w")
        dry.grid(row=5, column=0, columnspan=3, sticky="w", pady=(10, 4))

        btns = tk.Frame(box, bg=COLORS["bg"])
        btns.grid(row=6, column=0, columnspan=3, sticky="e", pady=(12, 0))
        tk.Button(btns, text="取消", command=self.destroy, bg=COLORS["btn"], fg=COLORS["fg"],
                  activebackground=COLORS["btn_active"], relief="flat", bd=0, padx=18, pady=5,
                  cursor="hand2", font=(app.font_family, 10)).pack(side="right", padx=(8, 0))
        tk.Button(btns, text="保存", command=self.on_save, bg=COLORS["accent_dark"],
                  fg="#ffffff", activebackground=COLORS["accent"], relief="flat", bd=0,
                  padx=22, pady=5, cursor="hand2",
                  font=(app.font_family, 10, "bold")).pack(side="right")

        self.update_idletasks()
        try:
            x = app.winfo_rootx() + max(0, (app.winfo_width() - self.winfo_width()) // 2)
            y = app.winfo_rooty() + max(0, (app.winfo_height() - self.winfo_height()) // 3)
            self.geometry(f"+{x}+{y}")
        except Exception:  # noqa: BLE001
            pass
        self.after(50, self._focus_first)
        self.bind("<Escape>", lambda _e: self.destroy())

    def _focus_first(self) -> None:
        try:
            self.focus_force()
        except Exception:  # noqa: BLE001
            pass

    def on_save(self) -> None:
        def parse_int(var: tk.StringVar, name: str, minimum: int = 0) -> int | None:
            raw = (var.get() or "").replace(",", "").replace("，", "").strip()
            try:
                value = int(raw)
            except ValueError:
                messagebox.showerror("输入有误", f"{name} 需要整数，当前为：{raw!r}", parent=self)
                return None
            if value < minimum:
                messagebox.showerror("输入有误", f"{name} 不能小于 {minimum}", parent=self)
                return None
            return value

        priority = [x.strip() for x in (self.var_priority.get() or "").replace("，", ",").split(",")
                    if x.strip()]
        raw_fee = (self.var_fee.get() or "").strip()
        try:
            fee = float(raw_fee)
        except ValueError:
            messagebox.showerror("输入有误", f"手续费率需要数字（0~1），当前为：{raw_fee!r}", parent=self)
            return
        if not (0.0 <= fee <= 1.0):
            messagebox.showerror("输入有误", "手续费率必须在 0~1 之间（0.13 = 13%）", parent=self)
            return
        hour = parse_int(self.var_hour, "每小时花费上限")
        if hour is None:
            return
        session = parse_int(self.var_session, "本次会话上限")
        if session is None:
            return
        actions = parse_int(self.var_actions, "每分钟动作上限", minimum=1)
        if actions is None:
            return
        self.app.apply_settings({
            "priority_items": priority,
            "fee_rate": fee,
            "max_spend_per_hour": hour,
            "max_spend_per_session": session,
            "max_actions_per_minute": actions,
            "dry_run": bool(self.var_dry.get()),
        })
        self.destroy()


# ---------------------------------------------------------------- 入口
def main(cfg: dict[str, Any] | None = None) -> int:
    """启动 GUI，返回进程退出码。"""
    cfg = cfg or config_mod.load()
    try:
        from .logging_setup import setup_logging
        setup_logging()
        import logging
        logging.getLogger("dfauto.gui").info("GUI 启动")
    except Exception as exc:  # noqa: BLE001 - 日志失败不阻止 GUI
        print(f"[!] 日志初始化失败（继续运行）：{type(exc).__name__}: {exc}",
              file=sys.stderr)
    try:
        app = DFAutoApp(cfg)
    except Exception as exc:  # noqa: BLE001 - 没有可用显示/初始化失败时给出可读错误
        print(f"[x] GUI 初始化失败：{type(exc).__name__}: {exc}", flush=True)
        traceback.print_exc()
        return 1
    app.mainloop()
    return 0


__all__ = [
    "DFAutoApp",
    "SettingsDialog",
    "main",
    "load_market_sync",
    "build_plan_sync",
    "MarketUnavailable",
    "PlannerUnavailable",
]
