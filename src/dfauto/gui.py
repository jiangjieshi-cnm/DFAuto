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

# 「希望买入」下拉里代表"交回系统按缺口算"的那一项（模块级：单测会用 mock app 调）
BUY_AUTO = "自动"


def buy_values(demand: int) -> list[str]:
    """「希望买入」下拉候选：自动 / 0（明确不买）/ 需求 1~4 倍.

    2026-11-23：旧实现在第三层把 values 覆盖成「需求×2/3/4」，**0 和 1 都不见了**，
    用户看到输入框里写着 1、下拉里却只能选 2/3/4，且选 0 会被立刻填回缺口。
    现在固定把「自动」「0」放在最前面，其余按需求倍数去重追加。
    """
    vals = [BUY_AUTO, "0"]
    for k in (1, 2, 3, 4):
        v = str(int(demand or 0) * k)
        if v not in vals:
            vals.append(v)
    return vals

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
        # 实战总开关：safety.live_trading=true 且 automation.dry_run=false。
        # 打开后 F9 走 ENFORCE 并真实提交（逐项授权键 + Safety 预算仍然生效）。
        self.live = config_mod.live_enabled(self.cfg)
        # ASSIST 半自动：仍 dry-run，但把流程停在提交点（确认弹窗/上架表单/配方页），
        # 由人工点最后一下。绝不开启真实提交权限。
        self.assist = bool((self.cfg.get("automation") or {}).get("assist", False))
        # ASSIST 分段续跑游标：同一份计划按步推进，避免每次 F9 都重跑第 1 步。
        self._assist_cursor = 0
        self._assist_sig: str | None = None
        # 阶段 5E：所有 F9 启动走 SupervisorRuntime（默认 OFF；本阶段仅 dry-run）
        self.mode_controller = ModeController(
            config_mod.ROOT / "data" / "supervisor" / "gui_mode.json")
        if self.live:
            self.mode_controller.startup_effective_mode("enforce")
            if self.mode_controller.state.mode is not SupervisorMode.ENFORCE:
                try:
                    self.mode_controller.require_enforce(
                        operator="gui", confirm=True,
                        preconditions={"live_trading": True, "dry_run_off": True})
                except Exception:  # noqa: BLE001 - 失败则保持低权限，F9 会拒绝
                    pass
        else:
            self.mode_controller.startup_effective_mode("off")
        self.supervisor_runtime: Any = None
        self.supervisor_meta: dict[str, Any] = {}
        self.quotes: dict[str, Any] = {}
        self.market_source = ""
        self.market_ts = 0.0
        self.plan: Any = None
        self.runner: Any = None
        self._runner_running = False
        # 常驻循环（领取→上架→采购→开工，跑到手动停）：与 F9 互斥，同一时刻只能有一个
        # 入口在点游戏窗口，否则两边抢焦点、点击落空、重复提交。
        self._loop_running = False
        self._loop_thread: threading.Thread | None = None
        # 游戏窗口占用锁（与 tools/custom_loop.py 互斥）：两个进程同时点同一个窗口
        # 就是抢焦点 + 点击落空 + 重复提交，2026-11-22 医疗箱事故的放大版。
        self._owner_lock: Any = None
        self._owner_held = False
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
        # 启动自动载入（2026-11-25 用户口径 Q4=B）：先把上次的完整填写写回
        # custom_layer_input.json，再构建界面——这样三个设施的下拉默认值、
        # 数量、持有量都是上次那一份，不需要再手点「载入上次填写」。
        # 保护：运行文件比存档新（有人手动改过）时保留运行文件，只提示不覆盖。
        self._auto_restore_msg = ""
        try:
            from . import ui_state as _UIS0
            self._uis = _UIS0
            self._auto_restore_msg = _UIS0.auto_restore()
        except Exception as _exc0:  # noqa: BLE001 - 存档问题绝不能挡住启动
            self._auto_restore_msg = f"启动自动载入失败（忽略）：{_exc0!r}"
        self._build_ui()
        self._log_intro()
        if self._auto_restore_msg:
            try:
                if "已自动载入" in self._auto_restore_msg:
                    _ok, _msg = self._custom_load_from_input()
                    self._log("启动自动载入：" + (_msg if _ok else self._auto_restore_msg),
                              "info" if _ok else "warn")
                else:
                    self._log("启动自动载入：" + self._auto_restore_msg, "warn")
            except Exception as _exc1:  # noqa: BLE001
                self._log(f"启动自动载入：文件已恢复，界面刷新失败（{_exc1!r}）", "warn")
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
        fam = getattr(self, "font_family", "Microsoft YaHei UI")
        style.configure("TNotebook", background=COLORS["bg"], borderwidth=0)
        style.configure("TNotebook.Tab", background=COLORS["panel2"],
                        foreground=COLORS["muted"], padding=(14, 6), font=(fam, 10))
        style.map("TNotebook.Tab",
                  background=[("selected", COLORS["panel3"])],
                  foreground=[("selected", COLORS["fg"])])
        # 第一层下拉：浅底黑字，保证可读性（深色主题下浅色字在只读下拉渲染不清）
        style.configure("Custom.TCombobox", fieldbackground="#f5f6f8",
                        background="#f5f6f8", foreground="#111318",
                        arrowcolor="#33363d", bordercolor=COLORS["border"])
        style.map("Custom.TCombobox",
                  fieldbackground=[("readonly", "#f5f6f8")],
                  foreground=[("readonly", "#111318")])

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
        self.nb = ttk.Notebook(self)
        self.nb.grid(row=1, column=0, sticky="nsew", padx=10, pady=8)
        tab_plan = tk.Frame(self.nb, bg=COLORS["panel"])
        tab_custom = tk.Frame(self.nb, bg=COLORS["panel"])
        tab_sell = tk.Frame(self.nb, bg=COLORS["panel"])
        for tab in (tab_plan, tab_custom, tab_sell):
            tab.grid_rowconfigure(0, weight=1)
            tab.grid_columnconfigure(0, weight=1)
        self.nb.add(tab_plan, text="今日制造计划")
        self.nb.add(tab_custom, text="自定义制造层")
        self.nb.add(tab_sell, text="自定义售卖")
        self._build_main(tab_plan)
        self._build_custom_pane(tab_custom)
        self._build_sell_pane(tab_sell)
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

    def _num_entry(self, parent: tk.Widget, width: int = 7,
                   variable: tk.StringVar | None = None,
                   initial: str = "0") -> tk.Entry:
        """自定义层统一输入框：浅底黑字 + 可见边框，避免与深色背景融为一体。"""
        kw = dict(width=width, bg="#f5f6f8", fg="#111318",
                  insertbackground="#111318", relief="solid", bd=1,
                  highlightthickness=0, justify="center",
                  font=(self.font_family, 9))
        if variable is not None:
            kw["textvariable"] = variable
        e = tk.Entry(parent, **kw)
        if variable is None:
            e.insert(0, initial)
        return e

    AUTO_BUY = BUY_AUTO

    _buy_values = staticmethod(lambda demand: buy_values(demand))

    def _buy_qty_combo(self, parent: tk.Widget, name: str, demand: int) -> ttk.Combobox:
        """「希望本次买入数量」下拉：自动=按系统缺口，0=明确不买，也可手填任意数.

        语义（2026-11-23 修订）：
          * ``自动``：不把值传给计划，计划按「需求 − 持有」自己算（缺口）；
          * ``0``：**明确的 0**，即使有缺口也不买（旧实现里 0 = 交还系统，等于买缺口）；
          * 其它数字：按你填的买。
        只有用户真正改过（``_cl_buy_touched``）的项才进 ``buy_overrides``，
        所以界面上的默认数字不会变成"凭空下单"。
        """
        var = self._cl_buy_vars.get(name)
        if var is None:
            var = tk.StringVar(value=BUY_AUTO)
            self._cl_buy_vars[name] = var
        vals = buy_values(demand)
        cb = ttk.Combobox(parent, textvariable=var, values=vals, width=8)
        cb.configure(state="normal", font=(self.font_family, 9))
        # 浅底黑字，与 _num_entry 一致，避免深色下看不清
        try:
            cb.configure(style="Custom.TCombobox")
        except Exception:
            pass

        def _touched() -> set:
            t = getattr(self, "_cl_buy_touched", None)
            if t is None:
                t = self._cl_buy_touched = set()
            return t

        def _apply() -> None:
            """下拉选中 / 回车 / 失焦：解析当前文本，决定是「自动」还是「手填」."""
            raw = str(var.get()).strip()
            t = _touched()
            if raw in ("", BUY_AUTO):
                t.discard(name)
                self._sync_buy_default_if_ready(name)
                return
            try:
                int(raw)
            except ValueError:
                # 非法文本（如 "自动 x"）：退回自动，避免带着脏值生成计划
                t.discard(name)
                self._sync_buy_default_if_ready(name)
                return
            t.add(name)          # 含 0：明确不买也是"用户指定"

        def _on_key(_e=None) -> None:
            """打字过程中只做标记，不回填——否则边删边补，数字永远输不进去."""
            raw = str(var.get()).strip()
            t = _touched()
            try:
                int(raw)
            except ValueError:
                if raw in ("", BUY_AUTO):
                    t.discard(name)
                return
            t.add(name)

        cb.bind("<<ComboboxSelected>>", lambda _e: _apply())
        cb.bind("<Return>", lambda _e: _apply())
        cb.bind("<FocusOut>", lambda _e: _apply())
        cb.bind("<KeyRelease>", _on_key)
        return cb

    def _sync_buy_default_if_ready(self, name: str) -> None:
        """选回 0 后，按材料归属把买入量重设为当前系统缺口.

        第二层制造材料走 :meth:`_cl_sync_buy_default`（单材料），第三层兑换材料
        走 :meth:`_sync_exchange_buy_defaults`（整组重算，内部会跳过仍标记为手动的）。
        两者都调用是安全的：各自只认自己的材料表。
        """
        fn = getattr(self, "_cl_sync_buy_default", None)
        if fn is not None:
            fn(name)
        try:
            self._sync_exchange_buy_defaults()
        except Exception:  # noqa: BLE001
            pass

    def _cl_search_target(self, parent: tk.Widget, candidates: list,
                          default: str | None = None) -> dict:
        """制造目标的可搜索下拉：输入 4.6/4 过滤，榜单/热门顶置，点开从顶部显示.

        复用 :meth:`_search_combo`（与售卖层三栏同一套检索/顶置/滚顶逻辑）。
        Candidate → 轻量包装（选中即按 name 回查 Candidate）。
        返回 dict 含 widget/payload，并附 ``adapter``（提供 .get()/.set()，
        兼容旧 ``_custom_add_target`` 里 ``combo.get()`` 的调用）。
        """
        from types import SimpleNamespace
        from . import custom_layer as CL

        # 复用售卖层收益榜/热门权重：制造候选只有 leader_hits，price_hour 记 0
        # 但仍按 is_leader 顶置；_search_combo 只认这几个属性。
        items = [SimpleNamespace(
            name=c.output, category="", category_code="",
            leader_hits=getattr(c, "leader_hits", 0), price_hour=0,
            is_leader=getattr(c, "leader_hits", 0) > 0, is_hot=False,
            source_recipe={},
        ) for c in candidates]
        # 默认：优先指定项，否则第一项（榜单第一）
        if default and any(it.name == default for it in items):
            initial = default
        else:
            initial = items[0].name if items else ""
        payload = self._search_combo(
            parent, items, lambda _n: None, width=34, list_height=10)
        payload["var"].set(initial)
        payload["refresh"]()
        # 适配器：.get() 返回当前物品名，.set() 可程序化回填
        payload["adapter"] = SimpleNamespace(
            get=lambda: payload["var"].get().strip(),
            set=lambda v: payload["var"].set(v),
        )
        return payload

    def _search_combo(self, parent: tk.Widget, items: list, on_pick: Callable,
                      width: int = 30, list_height: int = 7) -> dict:
        """可搜索下拉：可编辑 Entry + 常驻 Listbox。

        items: SellItem 列表（已按顶置排序）。输入 4.6/4 等前缀实时过滤；
        点击列表项回填并回调 on_pick(name)。列表首行是"顶置区"提示（不可选）。
        获得焦点时把 Listbox 滚回顶部，保证"点开就看到顶置物品"。
        返回 {"entry", "listbox", "var", "refresh"}。
        """
        from . import custom_sell as CS

        var = tk.StringVar()
        wrap = tk.Frame(parent, bg=COLORS["panel"])
        entry = tk.Entry(wrap, textvariable=var, width=width, bg="#f5f6f8",
                         fg="#111318", insertbackground="#111318", relief="solid",
                         bd=1, font=(self.font_family, 9))
        entry.pack(fill="x")
        lbox = tk.Listbox(wrap, height=list_height, bg="#f5f6f8", fg="#111318",
                          selectbackground="#cfe0ff", font=(self.font_family, 9),
                          activestyle="none", exportselection=False)
        # 默认收起：三个栏目同时展开会互相遮挡，且用户要的是「点开看顶置」的下拉
        lbox.pack_forget()

        state: dict = {"shown": [], "pinned": set()}

        def refresh(*_a) -> None:
            q = var.get()
            found = CS.search(items, q, limit=60)
            state["shown"] = found
            state["pinned"] = {it.name for it in found if it.is_leader or it.is_hot}
            lbox.delete(0, "end")
            for it in found:
                tag = ""
                if it.is_leader:
                    tag = f"  [榜{it.leader_hits}]"
                elif it.is_hot:
                    tag = "  [热门]"
                lbox.insert("end", it.name + tag)
            lbox.yview_moveto(0.0)   # 每次刷新都回到顶部 → 顶置第一眼可见

        def on_select(_e) -> None:
            sel = lbox.curselection()
            if not sel or sel[0] >= len(state["shown"]):
                return
            it = state["shown"][sel[0]]
            var.set(it.name)
            lbox.pack_forget()       # 选中后收起，露出下方坐标行
            on_pick(it.name)

        var.trace_add("write", refresh)
        lbox.bind("<<ListboxSelect>>", on_select)

        def on_key(_e) -> None:
            # 输入即展开列表并滚回顶部，保证过滤结果/顶置第一眼可见
            if var.get().strip():
                self._toggle_search_list(payload, True)

        payload: dict = {}
        entry.bind("<KeyRelease>", on_key)
        refresh()
        payload.update({"entry": entry, "listbox": lbox, "var": var,
                        "refresh": refresh, "widget": wrap,
                        "open": self._toggle_search_list})
        return payload

    def _toggle_search_list(self, payload: dict, force: bool | None = None) -> None:
        """点击下拉按钮：展开/收起搜索列表并滚回顶部.

        force=True 强制展开（输入时自动弹出），False 强制收起，None 切换。
        """
        wrap = payload["widget"]
        lbox = payload["listbox"]
        should_open = (not lbox.winfo_ismapped()) if force is None else force
        if should_open:
            payload["refresh"]()
            lbox.pack(fill="x", pady=(1, 0))
            lbox.yview_moveto(0.0)
            wrap.update_idletasks()
        else:
            lbox.pack_forget()
            wrap.update_idletasks()

    @staticmethod
    def _combo_scroll_top(combo: ttk.Combobox) -> None:
        """下拉展开时把弹出列表滚回顶部，保证顶置物品第一眼可见.

        ttk.Combobox 的弹出列表默认定位到当前选中项（如第 66 位的 9x39mm BP），
        导致顶置的收益榜物品看不到。这里把弹出列表滚回顶部。

        2026-11-22 修复：旧实现用 ``combo.nametowidget(pw + '.f.l')`` 取 PopdownWindow
        里的 Listbox——但 popdown 是 Tcl 内部窗口，**不在 Python widget 树里**，
        nametowidget 会 KeyError('popdown')，方式1 从未真正生效；方式2 遍历 Toplevel
        也找不到（popdown 不是 Toplevel）。所以「点开滚顶」一直是坏的。
        正确做法：ttk::combobox::PopdownWindow 返回字符串路径，弹出 Listbox 在
        ``<pw>.f.l``，必须用 ``combo.tk.call(path, 'yview', 'moveto', '0.0')``
        直接对 Tcl 路径操作，不能用 nametowidget。
        """
        def _do():
            try:
                pw = combo.tk.call("ttk::combobox::PopdownWindow", combo)
                lpath = pw + ".f.l"
                if combo.tk.call("winfo", "exists", lpath):
                    combo.tk.call(lpath, "yview", "moveto", "0.0")
                    return
            except Exception:  # noqa: BLE001
                pass
        combo.after(10, _do)

    # -- 主区域（左计划 / 右日志）------------------------------------------
    def _build_main(self, parent: tk.Widget | None = None) -> None:
        owner = parent if parent is not None else self
        self.main = ttk.PanedWindow(owner, orient="horizontal")
        self.main.grid(row=1, column=0, sticky="nsew")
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
        tk.Label(header, text="防具台默认：精英防弹背心（此为最稳定防具，默认制造）",
                 bg=COLORS["panel"], fg=COLORS["muted"],
                 font=(self.font_family, 8)).grid(row=1, column=0, columnspan=2, sticky="w")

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

    # -- 自定义制造层 ----------------------------------------------------
    def _build_custom_pane(self, parent: tk.Frame) -> None:
        from . import custom_layer as CL

        self._cl = CL
        self._cl_candidates = CL.load_candidates()
        self._cl_targets: list[dict] = []
        self._cl_hold_vars: dict[str, tk.StringVar] = {}
        self._cl_hold_rows: dict[str, tk.Label] = {}
        self._cl_ex_vars: dict[str, dict] = {}
        # 兑换材料持有量（2026-11-25 用户口径）：{兑换品: {材料名: StringVar}}
        # 放在第二层对应兑换品那一行右侧，只填「我手上还有几个」，
        # 差多少由计划自动安排买——不做实机扫描。
        self._cl_exm_vars: dict[str, dict[str, tk.StringVar]] = {}
        self._cl_autosave_job: Any = None
        self._cl_autosave_on = True
        # 用户"希望本次买入数量"：材料名 -> StringVar（默认=系统缺口，可选需求×2/3/4）
        self._cl_buy_vars: dict[str, tk.StringVar] = {}
        self._cl_buy_rows: dict[str, tk.Label] = {}
        self._cl_buy_demand: dict[str, int] = {}

        parent.grid_rowconfigure(0, weight=1)
        parent.grid_columnconfigure(0, weight=1)
        canvas = tk.Canvas(parent, bg=COLORS["bg"], highlightthickness=0)
        canvas.grid(row=0, column=0, sticky="nsew")
        vsb = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        vsb.grid(row=0, column=1, sticky="ns")
        canvas.configure(yscrollcommand=vsb.set)
        body = tk.Frame(canvas, bg=COLORS["bg"])
        win = canvas.create_window((0, 0), window=body, anchor="nw")
        # scrollregion 用内嵌窗口自身的 bbox（而非 bbox("all")，后者会把滚动中的
        # 内嵌窗口位置变化算进去，造成抖动/残影）；只在内容尺寸真正变化时更新
        body.bind("<Configure>", lambda _e: canvas.configure(
            scrollregion=canvas.bbox(win)))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win, width=e.width))

        # 滚轮：递归绑定到所有后代控件（含动态新增），返回 break 阻止 Combobox 误切换选项。
        # 关键：把滚动放到 after(1) 下一个事件循环 tick，让 Tk 先完成当前帧绘制，
        # 再统一滚动——这是 Windows 下 Canvas 内嵌原生控件避免残影的标准做法。
        # handler 内不做任何手动重绘（手动 update/update_idletasks 反而制造残影）。
        def _wheel(e):
            delta = -1 if e.delta > 0 else 1
            self.after(1, lambda: canvas.yview_scroll(delta, "units"))
            return "break"

        def _bind_tree(w):
            try:
                # Text 不绑：它自己有滚轮处理，内容超出时在本控件内滚动。
                # 这里一旦绑上，handler 返回 "break" 会吃掉事件→文本框永远停在
                # 第一屏，用户就以为"计划里只有一条买入"（2026-11-26 反馈：
                # 实际 8 项买入，界面上只看得见第 1 项 原木木板）。
                if not isinstance(w, tk.Text):
                    w.bind("<MouseWheel>", _wheel)
                for ch in w.winfo_children():
                    _bind_tree(ch)
            except Exception:  # noqa: BLE001
                pass

        canvas.bind("<MouseWheel>", _wheel)
        self._cl_wheel_bind = _bind_tree
        self._cl_body = body

        def section(title: str, subtitle: str, note: str = "") -> tk.Frame:
            outer = tk.Frame(body, bg=COLORS["panel"], highlightthickness=1,
                             highlightbackground=COLORS["border"])
            outer.pack(fill="x", padx=8, pady=(8, 0))
            tk.Label(outer, text=title, bg=COLORS["panel"], fg=COLORS["fg"],
                     font=(self.font_family, 11, "bold")).pack(anchor="w", padx=10, pady=(7, 0))
            tk.Label(outer, text=subtitle, bg=COLORS["panel"], fg=COLORS["muted"],
                     font=(self.font_family, 8)).pack(anchor="w", padx=10, pady=(1, 5))
            if note:
                tk.Label(outer, text="运行说明：" + note, bg=COLORS["panel"],
                         fg=COLORS["accent"], font=(self.font_family, 9),
                         wraplength=980, justify="left").pack(anchor="w", padx=10, pady=(0, 5))
            return outer

        # ---- 第一层：三个设施下拉 + 每项独立数量输入 ----
        s1 = section(
            "第一层 · 制造目标选择",
            "下拉含全部可导航配方，收益长期榜前列已置顶；每个设施仅保留一个目标，后选自动替换先选",
            "工作台 / 防具台 / 制药台各选一个制造目标；同一设施再次「选择并展开材料」会替换旧目标，不会堆积。"
            "点底部「生成买 / 换 / 造计划」后核对，再点「开始自动制造」执行。"
            "每次生成都会把这次填写存成「上次配置」，下次打开自动回填、也可点「载入上次填写」恢复。")
        self._cl_selectors: dict[str, tuple[object, tk.Entry]] = {}
        defaults = {"工作台": "9x39mm BP", "制药台": "M2肌肉注射剂",
                    "防具台": "H09 防暴头盔（全新）"}
        # 2026-11-25：用上次填写做默认值（只在候选里确实存在时才用，避免界面上
        # 出现一个查不到的产物名 → 点"选择并展开材料"直接报错）。
        try:
            from . import ui_state as _UIS
            self._uis = _UIS
            _saved = _UIS.last_targets()
            for _fac, _v in _saved.items():
                _out = str(_v.get("output") or "")
                if _out and any(c.output == _out for c in self._cl_candidates.get(_fac, [])):
                    defaults[_fac] = _out
        except Exception:  # noqa: BLE001 - 存档坏了不影响界面
            self._uis = None
            _saved = {}
        for fac_cn in ("工作台", "防具台", "制药台"):
            rows = self._cl_candidates.get(fac_cn, [])
            row = tk.Frame(s1, bg=COLORS["panel"])
            row.pack(fill="x", padx=10, pady=3)
            tk.Label(row, text=fac_cn, width=8, bg=COLORS["panel"], fg=COLORS["muted"],
                     font=(self.font_family, 10)).pack(side="left")
            # 2026-11-22：制造目标下拉改为「可输入检索」——输入 4.6 / 4 即过滤，
            # 顶置仍是收益榜前列 + 热门，点开从顶部显示。用 _search_combo 复用同一套
            # 检索/顶置/滚顶逻辑，返回对象提供 .get() 兼容 _custom_add_target。
            picker = self._cl_search_target(row, rows, defaults.get(fac_cn))
            picker["widget"].pack(side="left", padx=4)
            tk.Label(row, text="数量", bg=COLORS["panel"], fg=COLORS["muted"],
                     font=(self.font_family, 9)).pack(side="left")
            _q0 = 1
            try:
                _q0 = max(1, int((_saved.get(fac_cn) or {}).get("qty") or 1))
            except Exception:  # noqa: BLE001
                _q0 = 1
            qty = self._num_entry(row, width=5, initial=str(_q0))
            qty.pack(side="left", padx=4)
            self._small_button(row, "选择并展开材料",
                               lambda f=fac_cn: self._custom_add_target(f)).pack(side="left")
            self._small_button(row, "▾",
                               lambda p=picker: self._toggle_search_list(p)).pack(side="left", padx=(2, 0))
            self._cl_selectors[fac_cn] = (picker["adapter"], qty)

        self._cl_target_box = tk.Frame(s1, bg=COLORS["panel2"])
        self._cl_target_box.pack(fill="x", padx=10, pady=(2, 8))
        tk.Label(self._cl_target_box, text="已选制造目标：",
                 bg=COLORS["panel2"], fg=COLORS["muted"],
                 font=(self.font_family, 9)).pack(anchor="w", padx=6, pady=4)
        self._cl_target_rows = tk.Frame(self._cl_target_box, bg=COLORS["panel2"])
        self._cl_target_rows.pack(fill="x")

        # ---- 第二层：买入材料与持有量（按设施分组，全部用户填写） ----
        s2 = section(
            "第二层 · 买入材料与持有量（普通材料 3 倍备料）",
            "普通材料：需要 n → 目标库存 3n，填「持有 m」→ 买 3n−m（≤0 不买）。"
            "兑换品行右侧填兑换材料持有，差多少买多少",
            "只按你填的「持有」算，不做实机扫描（防具台会把开造/失败读反）。"
            "清单在白天价格不合适就不买，下一轮对账后按新的 m 继续算 3n−m；"
            "兑换品（钛合金/高级燃料）不乘 3、也不买，只看存量 ≥4 与否。")
        self._cl_buy_box = tk.Frame(s2, bg=COLORS["panel2"])
        self._cl_buy_box.pack(fill="x", padx=10, pady=(0, 8))
        self._cl_buy_groups: dict[str, tk.Frame] = {}
        for fac_cn in ("工作台", "制药台", "防具台"):
            g = tk.Frame(self._cl_buy_box, bg=COLORS["panel2"])
            g.pack(fill="x", pady=2)
            tk.Label(g, text=fac_cn + "买入", fg=COLORS["accent"], bg=COLORS["panel2"],
                     font=(self.font_family, 10, "bold")).pack(anchor="w", padx=4)
            self._cl_buy_groups[fac_cn] = g

        # ---- 第三层已删除（2026-11-25 用户口径）----
        # 兑换不再让用户填「持有 / 最多组数 / 保底组数 / 每组材料持有」。
        # 原因：防具台读持有经常失败（开造读成失败、失败读成开始），手填反而把计划算错。
        # 现在兑换按「本次目标配方需要多少 − 你填的持有」自动推导，换够即停
        # （累计账 data/loop/exchange_done.json，按计划身份清零）。
        s3 = section(
            "第三层 · 兑换（自动，不在此填写）",
            "只看仓库现存几个：持有 m ≥ 4 → 不管；m < 4 → 换 1 组（得 4 个）并补这一组的料",
            "买入为 0 也照样执行兑换：流程固定为 买料 → 兑换 → 开工；"
            "组数不设上限（由存量线决定），兑换途中库存变多也不重算；"
            "本计划换过就不再重复，重新「生成计划」会清零重算。")
        tk.Label(s3, text=("钛合金 / 高级燃料不参与 3 倍备料，也不进交易行买入清单（买不到）；"
                           "存量少于 4 个时，才把兑换材料（可编程处理器、盒装挂耳咖啡等）"
                           "各补 1 个的差额买回来。"),
                 bg=COLORS["panel2"], fg=COLORS["muted"], justify="left",
                 font=(self.font_family, 9)).pack(fill="x", padx=14, pady=(0, 10))

        bar = tk.Frame(body, bg=COLORS["bg"])
        bar.pack(fill="x", padx=8, pady=8)
        self._small_button(bar, "全部持有量填 0（纯缺口执行）",
                           self._custom_zero_all, bg=COLORS["accent_dark"]).pack(side="left", padx=4)
        # 读游戏里配方详情的"持有 N"，替你填第二层的数字（读不到就保留手填值）
        self._small_button(bar, "读当前设施持有量", self._custom_read_holdings,
                           bg=COLORS["accent_dark"]).pack(side="left", padx=4)
        self._small_button(bar, "生成买 / 换 / 造计划", self._custom_generate,
                           bg=COLORS["start"]).pack(side="left", padx=4)
        # 2026-11-25：每次生成都会把填写存一份快照，这里一键读回（只写运行文件+界面，
        # 要生效还得再点一次「生成」）。
        self._small_button(bar, "载入上次填写", self._custom_restore_last,
                           bg=COLORS["accent_dark"]).pack(side="left", padx=4)
        self._small_button(bar, "清空全部", self._custom_clear).pack(side="left", padx=4)

        s4 = section("输出层 · 整合计划", "生成后可核对买入 / 兑换 / 制造三类任务与风险提示")
        self._cl_out = self._make_text(s4, height=12)
        self._cl_out.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        self._set_text(self._cl_out, "选择制造目标、填写持有量后，点「生成买 / 换 / 造计划」。")
        # 初次构建完成后递归绑定滚轮到全部静态子控件
        self._cl_wheel_bind(self._cl_body)

    # ============================================================ 自定义售卖层
    def _build_sell_pane(self, parent: tk.Frame) -> None:
        from . import custom_sell as CS

        self._cs = CS
        self._cs_items = CS.load_sell_items()
        self._cs_entries: list[CS.SellEntry] = []
        # 存档模块的兜底：正常在 _build_custom_pane 里已设好，这里再保一次，
        # 万一以后调换面板构建顺序，售卖页的「载入上次清单」也不会静默失效。
        if not getattr(self, "_uis", None):
            try:
                from . import ui_state as _UIS
                self._uis = _UIS
            except Exception:  # noqa: BLE001
                self._uis = None
        # 每类的当前选择：{cat: {"var":StringVar, "container":StringVar,
        #   "row":Entry, "col":Entry, "qty":Entry, "payload":dict}}
        self._cs_picks: dict[str, dict] = {}

        parent.grid_rowconfigure(0, weight=1)
        parent.grid_columnconfigure(0, weight=1)
        canvas = tk.Canvas(parent, bg=COLORS["bg"], highlightthickness=0)
        canvas.grid(row=0, column=0, sticky="nsew")
        vsb = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        vsb.grid(row=0, column=1, sticky="ns")
        canvas.configure(yscrollcommand=vsb.set)
        body = tk.Frame(canvas, bg=COLORS["bg"])
        win = canvas.create_window((0, 0), window=body, anchor="nw")
        body.bind("<Configure>", lambda _e: canvas.configure(
            scrollregion=canvas.bbox(win)))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win, width=e.width))

        def _wheel(e):
            delta = -1 if e.delta > 0 else 1
            self.after(1, lambda: canvas.yview_scroll(delta, "units"))
            return "break"

        def _bind_tree(w):
            try:
                w.bind("<MouseWheel>", _wheel)
                # Listbox 用上下键选择，滚轮交给外层画布；Entry 不拦截
                for ch in w.winfo_children():
                    _bind_tree(ch)
            except Exception:  # noqa: BLE001
                pass

        canvas.bind("<MouseWheel>", _wheel)
        self._cs_wheel_bind = _bind_tree
        self._cs_body = body

        def section(title: str, note: str) -> tk.Frame:
            outer = tk.Frame(body, bg=COLORS["panel"], highlightthickness=1,
                             highlightbackground=COLORS["border"])
            outer.pack(fill="x", padx=8, pady=(8, 0))
            tk.Label(outer, text=title, bg=COLORS["panel"], fg=COLORS["fg"],
                     font=(self.font_family, 11, "bold")).pack(anchor="w", padx=10, pady=(7, 0))
            tk.Label(outer, text="运行说明：" + note, bg=COLORS["panel"],
                     fg=COLORS["accent"], font=(self.font_family, 9),
                     wraplength=1000, justify="left").pack(anchor="w", padx=10, pady=(2, 6))
            return outer

        intro = section(
            "自定义售卖 · 想卖哪里卖哪里",
            "按子弹/护甲/药材三类选物品，可输入 4.6 或 4 直接检索；填好所在位置加入清单。"
            "程序到点先按位置跳转，再用品名核对上架表单，核对不上就不卖——位置只是快速定位，"
            "最终以物品名为准，避免整理仓库后位置变化导致卖错。")
        tk.Label(intro, text="坐标说明：" + CS.COORD_NOTE + "  " + CS.CONTAINER_NOTE,
                 bg=COLORS["panel"], fg=COLORS["muted"], font=(self.font_family, 8),
                 wraplength=1000, justify="left").pack(anchor="w", padx=10, pady=(0, 6))

        for cat in CS.CAT_ORDER:
            rows = self._cs_items[cat]
            pin = CS.pinned_names(rows)
            s = section(f"{cat} · 共 {len(rows)} 项（顶置 {len(pin)}）",
                        "顶置=长期收益榜/热门；在输入框键入编号即可过滤，点列表项选中。")
            # --- 物品选择行 ---
            r1 = tk.Frame(s, bg=COLORS["panel2"])
            r1.pack(fill="x", padx=10, pady=(2, 2))
            tk.Label(r1, text="物品", width=6, bg=COLORS["panel2"], fg=COLORS["muted"],
                     font=(self.font_family, 9)).pack(side="left")
            payload = self._search_combo(
                r1, rows, lambda n, c=cat: self._cs_on_pick(c, n), width=34, list_height=7)
            payload["widget"].pack(side="left", padx=(2, 4))
            self._small_button(r1, "▾", lambda p=payload: self._toggle_search_list(p)).pack(side="left")
            if pin:
                tk.Label(r1, text="顶置: " + "、".join(pin[:4]), bg=COLORS["panel2"],
                         fg=COLORS["warn"], font=(self.font_family, 8),
                         wraplength=520, justify="left").pack(side="left", padx=(8, 0))

            # --- 位置录入行 ---
            r2 = tk.Frame(s, bg=COLORS["panel2"])
            r2.pack(fill="x", padx=10, pady=(2, 6))
            tk.Label(r2, text="所在位置", width=8, bg=COLORS["panel2"], fg=COLORS["muted"],
                     font=(self.font_family, 9)).pack(side="left")
            tk.Label(r2, text="容器", bg=COLORS["panel2"], fg=COLORS["muted"],
                     font=(self.font_family, 9)).pack(side="left")
            cvar = tk.StringVar(value="主仓库")
            names = [n for n, _ in CS.CONTAINERS]
            cb = ttk.Combobox(r2, textvariable=cvar, values=names, state="readonly",
                              width=10, style="Custom.TCombobox")
            cb.pack(side="left", padx=(2, 8))
            tk.Label(r2, text="横排 第", bg=COLORS["panel2"], fg=COLORS["muted"],
                     font=(self.font_family, 9)).pack(side="left")
            col_e = self._num_entry(r2, width=4, initial="1")
            col_e.pack(side="left", padx=(2, 4))
            tk.Label(r2, text="列；竖排 第", bg=COLORS["panel2"], fg=COLORS["muted"],
                     font=(self.font_family, 9)).pack(side="left")
            row_e = self._num_entry(r2, width=4, initial="1")
            row_e.pack(side="left", padx=(2, 4))
            tk.Label(r2, text="行；数量", bg=COLORS["panel2"], fg=COLORS["muted"],
                     font=(self.font_family, 9)).pack(side="left")
            qty_e = self._num_entry(r2, width=4, initial="0")
            qty_e.pack(side="left", padx=(2, 2))
            tk.Label(r2, text="(0=全部)", bg=COLORS["panel2"], fg=COLORS["muted"],
                     font=(self.font_family, 8)).pack(side="left")
            self._small_button(r2, "加入售卖清单",
                               lambda c=cat: self._cs_add_entry(c)).pack(side="left", padx=(8, 0))
            self._cs_picks[cat] = {"var": payload["var"], "container": cvar,
                                   "row": row_e, "col": col_e, "qty": qty_e,
                                   "payload": payload}

        bar = tk.Frame(body, bg=COLORS["bg"])
        bar.pack(fill="x", padx=8, pady=8)
        self._small_button(bar, "生成售卖清单文件", self._cs_generate,
                           bg=COLORS["start"]).pack(side="left", padx=4)
        # 2026-11-25：上次的清单（含位置）存进 data/ui_state.json，这里一键读回，
        # 只填界面、不直接写文件——改完位置要再点「生成售卖清单文件」才算数。
        self._small_button(bar, "载入上次清单", self._cs_restore_last,
                           bg=COLORS["accent_dark"]).pack(side="left", padx=4)
        self._small_button(bar, "清空清单", self._cs_clear).pack(side="left", padx=4)

        s_out = section("售卖清单输出", "生成后可核对每条物品的位置与定价；清单仅生成，不会自动上架")
        self._cs_out = self._make_text(s_out, height=14)
        self._cs_out.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        self._set_text(self._cs_out, "选择物品、填写位置后点「加入售卖清单」，再点「生成售卖清单文件」。")
        self._cs_wheel_bind(self._cs_body)

    def _cs_on_pick(self, cat: str, name: str) -> None:
        """选中物品：若尚未填位置，按收益榜顺序提示（不自动改位置）。"""
        pass  # 位置由用户填写，选中仅更新输入框（已在 _search_combo 回填）

    def _cs_add_entry(self, cat: str) -> None:
        from . import custom_sell as CS
        p = self._cs_picks[cat]
        name = p["var"].get().strip()
        if not name:
            self._set_text(self._cs_out, "请先选择物品。")
            return
        # 校验 name 属于该类候选（允许用户手输后的精确匹配）
        valid = next((it for it in self._cs_items[cat] if it.name == name), None)
        if valid is None:
            self._set_text(self._cs_out, f"物品「{name}」不在{cat}候选表，请从列表点选。")
            return
        try:
            col0 = max(1, int(p["col"].get() or "1")) - 1
            row0 = max(1, int(p["row"].get() or "1")) - 1
            qty = max(0, int(p["qty"].get() or "0"))
        except ValueError:
            self._set_text(self._cs_out, "横排/竖排/数量必须是数字。")
            return
        container = p["container"].get()
        node = CS.node_from_container(container)
        entry = CS.SellEntry(name=name, category=cat, container=container,
                             node=node, row=row0, col=col0, qty=qty)
        # 同类同位置去重
        self._cs_entries = [e for e in self._cs_entries
                            if not (e.name == name and e.node == node
                                    and e.row == row0 and e.col == col0)]
        self._cs_entries.append(entry)
        self._cs_render_list()

    def _cs_render_list(self) -> None:
        lines = [f"售卖清单（{len(self._cs_entries)} 条）\n"]
        for i, e in enumerate(self._cs_entries, 1):
            qty = "全部" if e.qty == 0 else str(e.qty)
            lines.append(f"  {i}. {e.category} · {e.name} @ {e.container} "
                         f"横{e.col + 1}列/竖{e.row + 1}行 ×{qty}")
        lines.append("\n位置只作快速定位；上架前会用物品名核对表单，核对不符则跳过。")
        self._set_text(self._cs_out, "\n".join(lines))

    def _cs_generate(self) -> None:
        from . import custom_sell as CS
        if not self._cs_entries:
            self._set_text(self._cs_out, "清单为空，先加入物品。")
            return
        path = CS.save_list(self._cs_entries)
        # 存档（2026-11-25）：位置一起记住，下次「载入上次清单」直接带回来。
        try:
            if getattr(self, "_uis", None) and self._uis.save_sell(self._cs_entries):
                self._log("售卖清单已存档（下次可点「载入上次清单」恢复）", "info")
        except Exception as _exc:  # noqa: BLE001
            self._log(f"售卖清单存档失败（不影响文件）：{_exc!r}", "warn")
        self._cs_render_list()
        self._set_text(self._cs_out,
                       self._cs_out.get("1.0", "end") + f"\n已保存到 {path}。\n"
                       "清单不会自动上架；执行时按位置跳转并核对物品名后才会挂单。")

    def _cs_restore_last(self) -> None:
        """「载入上次清单」：把存档里的条目读回清单（只填界面，不写文件）."""
        from . import custom_sell as CS
        if not getattr(self, "_uis", None):
            self._set_text(self._cs_out, "存档模块不可用（ui_state 导入失败）。")
            return
        if getattr(self, "_loop_running", False) or getattr(self, "_runner_running", False):
            self._set_text(self._cs_out, "循环正在运行：先停掉再改清单，避免读到改到一半的文件。")
            return
        rows = self._uis.last_sell_entries()
        if not rows:
            self._set_text(self._cs_out, "还没有存档：先生成一次售卖清单。")
            return
        restored: list = []
        bad: list[str] = []
        for d in rows:
            try:
                name = str(d.get("name") or "")
                cat = str(d.get("category") or "")
                if not name:
                    continue
                # 只恢复「这个名字确实在该类候选里」的条目，避免旧版物品混进来
                if not any(it.name == name for it in self._cs_items.get(cat, [])):
                    bad.append(name)
                    continue
                container = str(d.get("container") or "主仓库")
                restored.append(CS.SellEntry(
                    name=name, category=cat, container=container,
                    node=int(d.get("node") or CS.node_from_container(container)),
                    row=int(d.get("row") or 0), col=int(d.get("col") or 0),
                    qty=int(d.get("qty") or 0), unit_price=int(d.get("unit_price") or 0),
                    note=str(d.get("note") or "")))
            except Exception:  # noqa: BLE001
                continue
        if not restored:
            self._set_text(self._cs_out, "存档里的条目都对不上当前候选表，未载入。")
            return
        self._cs_entries = restored
        self._cs_render_list()
        tail = (self._cs_out.get("1.0", "end")
                + f"\n已载入 {len(restored)} 条存档位置（还没写入文件）。\n"
                  "确认位置无误后再点「生成售卖清单文件」。")
        if bad:
            tail += f"\n跳过 {len(bad)} 条候选表里没有的：{'、'.join(bad)}"
        self._set_text(self._cs_out, tail)

    def _cs_clear(self) -> None:
        self._cs_entries.clear()
        self._set_text(self._cs_out, "清单已清空。")

    def _custom_add_target(self, fac_cn: str) -> None:
        combo, qty_entry = self._cl_selectors[fac_cn]
        name = combo.get()
        try:
            qty = max(1, int(qty_entry.get() or "1"))
        except ValueError:
            qty = 1
        # 精确匹配优先；搜索下拉支持手输，容错去空格再匹配一次
        cand = next((c for c in self._cl_candidates[fac_cn] if c.output == name), None)
        if cand is None and name:
            flat = "".join(str(name).split())
            cand = next((c for c in self._cl_candidates[fac_cn]
                         if "".join(str(c.output).split()) == flat), None)
        if cand is None:
            return
        name = cand.output  # 用配方里的规范名，避免手输空格/别名带进计划
        # 每个设施仅保留一个目标：同设施再次选择直接替换旧目标，不堆积
        existing = next((t for t in self._cl_targets if t["fac_cn"] == fac_cn), None)
        if existing:
            existing["output"] = name
            existing["qty"] = qty
            existing["cand"] = cand
        else:
            self._cl_targets.append({"fac_cn": fac_cn, "output": name,
                                     "qty": qty, "cand": cand})
        self._custom_refresh()

    # ------------------------------------------------------ 填写存档（2026-11-25）
    def _custom_restore_last(self) -> None:
        """「载入上次填写」：把 ui_state 的快照写回运行文件，再读回界面.

        两道闸（防的就是「衍生 bug」）：
        1. 常驻循环在跑时拒绝——它每轮都读 custom_layer_input.json，
           改到一半会让它拿到缺项的清单一整轮；
        2. 只写运行文件、不自动生成计划——要真生效得再点一次「生成」。
        """
        if not getattr(self, "_uis", None):
            self._set_text(self._cl_out, "存档模块不可用（ui_state 导入失败）。")
            return
        if getattr(self, "_loop_running", False):
            self._set_text(self._cl_out,
                           "常驻循环正在运行：先点「停止循环」再载入，"
                           "否则它可能读到改到一半的清单。")
            return
        why = self._uis.restore_custom_input()
        if why:
            self._set_text(self._cl_out, why)
            return
        ok, msg = self._custom_load_from_input()
        if ok:
            msg += ("\n" + self._uis.summary()
                    + "\n（还要点一次「生成买 / 换 / 造计划」才会生效）")
        self._set_text(self._cl_out, msg)

    def _custom_load_from_input(self) -> tuple[bool, str]:
        """把 ``custom_layer_input.json`` 读回界面（目标 / 持有量 / 希望买入）."""
        from . import custom_layer as CL
        try:
            ui = CL.load_input()
        except Exception as exc:  # noqa: BLE001
            return False, f"读取 custom_layer_input.json 失败：{exc!r}"
        src_rows = [t for t in (ui.targets or []) if isinstance(t, dict)]
        targets: list[dict] = []
        skipped: list[str] = []
        for t in src_rows:
            fac_cn = str(t.get("facility") or "")
            out = str(t.get("output") or "")
            cand = next((c for c in self._cl_candidates.get(fac_cn, [])
                         if c.output == out), None)
            if cand is None:
                skipped.append(f"{fac_cn or '?'}·{out or '?'}")
                continue
            try:
                q = max(1, int(t.get("qty") or 1))
            except (TypeError, ValueError):
                q = 1
            targets.append({"fac_cn": fac_cn, "output": cand.output,
                            "qty": q, "cand": cand})
        if not targets:
            return False, "存档里没有可用的制造目标（产物名可能已随版本变更）。"
        self._cl_targets = targets
        self._custom_refresh()

        # 持有量：按「设施 + 材料名」回填（不能用 zip，用户删过目标后顺序会错位）
        hold_by_fac: dict[str, dict] = {}
        for t in src_rows:
            h = t.get("holdings")
            if isinstance(h, dict):
                hold_by_fac[str(t.get("facility") or "")] = h
        filled = 0
        for t in targets:
            h = hold_by_fac.get(t["fac_cn"]) or {}
            for m in t["cand"].materials:
                var = self._cl_hold_vars.get(m["name"])
                if var is None or m["name"] not in h:
                    continue
                try:
                    var.set(str(max(0, int(h[m["name"]] or 0))))
                    filled += 1
                except (TypeError, ValueError):
                    continue

        # 兑换材料持有：第二层兑换品那一行右侧的输入框（2026-11-25 加回）
        ex_filled = 0
        for item, mvs in (getattr(self, "_cl_exm_vars", None) or {}).items():
            e = (ui.exchange or {}).get(item)
            if not isinstance(e, dict):
                continue
            mats = e.get("materials") or {}
            for name, var in mvs.items():
                if name not in mats:
                    continue
                try:
                    var.set(str(max(0, int(mats[name] or 0))))
                    ex_filled += 1
                except (TypeError, ValueError):
                    continue

        # 希望买入：只恢复「上次明确手填/手选过」的项，并标为已手动指定，
        # 否则 refresh 里的 sync_default 会立刻把它们改回缺口。
        want_filled = 0
        if not hasattr(self, "_cl_buy_touched"):
            self._cl_buy_touched: set[str] = set()
        for name, val in (ui.buy_overrides or {}).items():
            var = self._cl_buy_vars.get(name)
            if var is None:
                continue
            try:
                q = max(0, int(val))
            except (TypeError, ValueError):
                continue
            self._cl_buy_touched.add(name)
            try:
                var.set(str(q))
                want_filled += 1
            except Exception:  # noqa: BLE001
                pass

        msg = (f"已读回 {len(targets)} 个目标、持有量 {filled} 项、"
               f"兑换 {ex_filled} 项、希望买入 {want_filled} 项。")
        if skipped:
            msg += f"\n跳过 {len(skipped)} 个找不到的产物：{'、'.join(skipped)}"
        return True, msg

    def _sync_exchange_buy_defaults(self) -> None:
        """按「实际要兑换几组」同步第三层的默认买入量.

        2026-11-23 修复：旧实现直接用「最多组数」当需求（每组用量 × 上限组数），
        于是手上已有 5 个钛合金、根本不用兑换时，界面照样写「希望买入 1」——
        那份 1 还会被当成用户手填，生成计划时真的去买。
        现在先算出**真正要兑换的组数**（需求 − 第二层持有 − 第三层持有，向上取整，
        再受「最多组数」约束），组数为 0 时默认买入就是 0。
        """
        from . import custom_layer as CL

        touched = getattr(self, "_cl_buy_touched", set())
        demand_map = getattr(self, "_cl_buy_demand", {}) or {}
        hold_vars = getattr(self, "_cl_hold_vars", {}) or {}
        for item, refs in self._cl_ex_vars.items():
            spec = refs.get("spec") or {}
            per = int(spec.get("output_qty") or 4)
            try:
                max_groups = max(0, int(refs["max_groups"].get() or "0"))
            except (ValueError, tk.TclError):
                max_groups = 0
            try:
                hold_item = max(0, int(refs["hold"].get() or "0"))
            except (ValueError, tk.TclError):
                hold_item = 0
            # 第二层与第三层填的是同一批库存：取较大值，只扣一次
            need = int(demand_map.get(item, 0) or 0)
            hv = hold_vars.get(item)
            if hv is not None:
                try:
                    h2 = max(0, int(hv.get() or "0"))
                except ValueError:
                    h2 = 0
                if hold_item == 0 and h2 > 0:
                    # 第三层还空着、第二层已经填了 → 显示同一个数，避免"我填了 5 怎么这里 0"
                    try:
                        refs["hold_var"].set(str(h2))
                        hold_item = h2
                    except (KeyError, tk.TclError):
                        pass
                hold_item = max(hold_item, h2)
            groups = CL.exchange_groups(need, hold_item, per, max_groups)
            try:
                base_groups = max(0, int(refs["base_groups"].get() or "0"))
            except (ValueError, KeyError, tk.TclError):
                base_groups = 0
            if base_groups > 0:
                base = base_groups if max_groups <= 0 else min(base_groups, max_groups)
                groups = max(groups, base)
            refs["groups"] = groups
            lbl = refs.get("group_lbl")
            if lbl is not None:
                try:
                    lbl.configure(
                        text=(f"本计划需兑换 {groups} 组" if groups > 0
                              else "本计划无需兑换（持有已够）"),
                        fg=COLORS["ok"] if groups > 0 else COLORS["muted"])
                except tk.TclError:
                    pass
            for meta in refs.get("mat_meta", []):
                name = meta["name"]
                demand = meta["qty"] * groups
                # 下拉候选永远含「自动」「0」，随组数刷新
                try:
                    meta["combo"].configure(values=buy_values(demand))
                except tk.TclError:
                    continue
                if name in touched:
                    continue
                try:
                    hold = max(0, int(meta["hold_entry"].get() or "0"))
                except (ValueError, tk.TclError):
                    hold = 0
                var = self._cl_buy_vars.get(name)
                if var is not None:
                    var.set(str(CL.exchange_material_demand(groups, meta["qty"], hold)))

    def _custom_refresh(self) -> None:
        for w in list(self._cl_target_rows.winfo_children()):
            w.destroy()
        if not self._cl_targets:
            tk.Label(self._cl_target_rows, text="（尚未选择制造目标）",
                     bg=COLORS["panel2"], fg=COLORS["muted"],
                     font=(self.font_family, 9)).pack(anchor="w", padx=6)
        for t in self._cl_targets:
            r = tk.Frame(self._cl_target_rows, bg=COLORS["panel2"])
            r.pack(fill="x", padx=6, pady=2)
            tk.Label(r, text=f"{t['fac_cn']} · {t['output']} ×{t['qty']}",
                     bg=COLORS["panel2"], fg=COLORS["fg"],
                     font=(self.font_family, 9)).pack(side="left")
            self._small_button(r, "移除",
                               lambda t=t: self._custom_remove(t)).pack(side="left", padx=6)

        # 用户手动改过的"希望买入"材料名：刷新时不再自动覆盖
        if not hasattr(self, "_cl_buy_touched"):
            self._cl_buy_touched: set[str] = set()

        need: dict[str, dict] = {}
        for t in self._cl_targets:
            for m in t["cand"].materials:
                n = m["name"]
                item = need.setdefault(n, {"qty": 0, "fac": t["fac_cn"]})
                item["qty"] += m["qty"] * t["qty"]
        self._cl_buy_demand = {n: info["qty"] for n, info in need.items()}
        # 3 倍备料（2026-11-25 用户口径）：目标库存 = 3 × 单批需求
        try:
            mult = int((config_mod.load().get("loop") or {})
                       .get("reserve_mult", self._cl.RESERVE_MULT)
                       or self._cl.RESERVE_MULT)
        except Exception:  # noqa: BLE001
            mult = self._cl.RESERVE_MULT
        mult = max(1, mult)

        def sync_default(n: str) -> None:
            """持有量变化时，未被手动改过的材料把默认买入量同步为 3n−m。"""
            bl = self._cl_buy_rows.get(n)
            demand = self._cl_buy_demand.get(n, 0)
            hv = self._cl_hold_vars.get(n)
            hold = 0
            if hv is not None:
                try:
                    hold = max(0, int(hv.get() or "0"))
                except ValueError:
                    hold = 0
            if n in self._cl.EXCHANGE_ITEMS:
                # 兑换品不直接买：按组数换，组数 = ceil((3n−m)/每组产出)，
                # 持有 ≤4 时至少 1 组（低库存保底）。
                try:
                    per = int((self._cl.exchange_table().get(n) or {})
                              .get("output_qty") or 4)
                except Exception:  # noqa: BLE001
                    per = 4
                gap0 = max(0, demand * mult - hold)
                groups = (gap0 + per - 1) // per if per > 0 else 0
                if groups == 0 and hold <= self._cl.EXCHANGE_TRIGGER_HOLD:
                    groups = 1
                if bl is not None:
                    try:
                        bl.configure(text=(f"换 {groups} 组（得 {groups * per}）"
                                           if groups else "够用，不换"))
                    except Exception:  # noqa: BLE001
                        pass
                return
            if n in self._cl_buy_touched:
                return
            gap = max(0, demand * mult - hold)
            bv = self._cl_buy_vars.get(n)
            if bv is not None:
                bv.set(str(gap))
            if bl is not None:
                try:
                    bl.configure(text=_buy_hint(demand, hold, mult, gap))
                except Exception:  # noqa: BLE001
                    pass

        def _buy_hint(demand: int, hold: int, mult: int, gap: int) -> str:
            """行内一行字讲清楚「为什么买这个数」，避免「我填 1 怎么读成 0」。"""
            if demand <= 0:
                return ""
            target = demand * mult
            if gap > 0:
                return f"备 {target} − 有 {hold} = 买 {gap}"
            return f"备 {target} − 有 {hold} = 够，不买"

        self._cl_sync_buy_default = sync_default

        for g in self._cl_buy_groups.values():
            for w in list(g.winfo_children())[1:]:
                w.destroy()
        xtab = self._cl.exchange_table()
        for name, info in need.items():
            g = self._cl_buy_groups.get(info["fac"]) or next(iter(self._cl_buy_groups.values()))
            r = tk.Frame(g, bg=COLORS["panel2"])
            r.pack(fill="x", padx=6, pady=1)
            is_ex = name in self._cl.EXCHANGE_ITEMS
            tk.Label(r, text=name, width=16 if is_ex else 20, anchor="w",
                     bg=COLORS["panel2"], fg=COLORS["fg"],
                     font=(self.font_family, 9)).pack(side="left")
            nl = tk.Label(r, text=f"需求 {info['qty']} → 备 {info['qty'] * mult}",
                          width=15, bg=COLORS["panel2"],
                          fg=COLORS["warn"], font=(self.font_family, 9))
            nl.pack(side="left")
            tk.Label(r, text="持有", bg=COLORS["panel2"], fg=COLORS["muted"],
                     font=(self.font_family, 9)).pack(side="left")
            v = self._cl_hold_vars.get(name)
            if v is None:
                v = tk.StringVar(value="0")
                self._cl_hold_vars[name] = v
                v.trace_add("write", lambda *_a, n=name: self._cl_hold_changed(n))
            e = self._num_entry(r, width=6, variable=v, initial="0")
            e.pack(side="left", padx=(4, 6))
            self._cl_hold_rows[name] = nl

            if is_ex:
                # 兑换材料持有量（2026-11-25 用户口径）：贴在兑换品同一行右侧。
                # 只填「我手上还有几个」，计划按「要换几组 × 每组用量 − 持有」买差额。
                spec = xtab.get(name) or {}
                mvs = self._cl_exm_vars.setdefault(name, {})
                for m in spec.get("materials") or []:
                    mn = str(m.get("name") or "")
                    if not mn:
                        continue
                    mv = mvs.get(mn)
                    if mv is None:
                        mv = tk.StringVar(value="0")
                        mvs[mn] = mv
                        mv.trace_add("write", lambda *_a: self._cl_exm_changed())
                    tk.Label(r, text=mn, bg=COLORS["panel2"], fg=COLORS["accent"],
                             font=(self.font_family, 8)).pack(side="left")
                    self._num_entry(r, width=4, variable=mv,
                                    initial="0").pack(side="left", padx=(2, 6))
            else:
                # 「希望本次买入数量」：默认 3n−m + 需求 1/2/3/4 倍下拉
                tk.Label(r, text="希望买入", bg=COLORS["panel2"], fg=COLORS["accent"],
                         font=(self.font_family, 9)).pack(side="left")
                combo = self._buy_qty_combo(r, name, info["qty"])
                combo.pack(side="left", padx=(3, 0))
            bl = tk.Label(r, text="", width=20, anchor="w", bg=COLORS["panel2"],
                          fg=COLORS["muted"], font=(self.font_family, 8))
            bl.pack(side="left", padx=(5, 0))
            self._cl_buy_rows[name] = bl
            # 用户交互即标记为"已手动指定"
            # 手动标记逻辑已统一在 _buy_qty_combo 内绑定，这里不再重复 bind。
            sync_default(name)

        # 第三层兑换材料的持有量变化时也同步其默认买入量
        self._sync_exchange_buy_defaults()
        # 动态新增的输入框需要重新递归绑定滚轮
        if getattr(self, "_cl_wheel_bind", None):
            self._cl_wheel_bind(self._cl_body)

    def _custom_remove(self, target: dict) -> None:
        if target in self._cl_targets:
            self._cl_targets.remove(target)
        self._custom_refresh()

    # ------------------------------------------------ 收集填写 / 自动存档
    @staticmethod
    def _int_of(var: Any, default: int = 0) -> int:
        """输入框 → 非负整数；空/非法都按 default（不抛异常）."""
        try:
            return max(0, int(str(var.get()).strip() or "0"))
        except (ValueError, tk.TclError, AttributeError):
            return default

    def _cl_hold_changed(self, name: str) -> None:
        fn = getattr(self, "_cl_sync_buy_default", None)
        if fn is not None:
            try:
                fn(name)
            except Exception:  # noqa: BLE001
                pass
        self._cl_schedule_autosave()

    def _cl_exm_changed(self) -> None:
        self._cl_schedule_autosave()

    def _cl_schedule_autosave(self) -> None:
        """输入停顿 1.5 秒就把填写落盘。

        2026-11-25 用户反馈「我一直填 1，界面读成 0」：根因是填写只存在内存里，
        只有点「生成计划」才写文件，中途关程序/重开就全丢。现在每次改动都存，
        重启后 auto_restore 能原样回填。
        """
        if not getattr(self, "_cl_autosave_on", True):
            return
        job = getattr(self, "_cl_autosave_job", None)
        if job:
            try:
                self.after_cancel(job)
            except Exception:  # noqa: BLE001
                pass
        try:
            self._cl_autosave_job = self.after(1500, self._cl_autosave)
        except Exception:  # noqa: BLE001
            self._cl_autosave_job = None

    def _collect_cl_ui(self):
        """把界面当前填写收成 ``LayerInput``（生成 / 存档共用同一份逻辑）.

        之前生成计划里手写了一遍「读持有 → 算兑换 → 收 override」，存档里又写一遍，
        两边一旦不同步就会出现「界面显示 1、存进去 0」。现在只有这一处读界面。
        """
        from . import custom_layer as CL
        try:
            mult = int((config_mod.load().get("loop") or {})
                       .get("reserve_mult", CL.RESERVE_MULT) or CL.RESERVE_MULT)
        except Exception:  # noqa: BLE001
            mult = CL.RESERVE_MULT
        mult = max(1, mult)
        targets: list[dict] = []
        hold_rows: list[dict] = []
        for t in self._cl_targets:
            holdings = {}
            for m in t["cand"].materials:
                v = self._cl_hold_vars.get(m["name"])
                if v is not None:
                    holdings[m["name"]] = self._int_of(v)
            targets.append({"facility": t["fac_cn"], "output": t["output"],
                            "qty": int(t["qty"]), "holdings": holdings})
            hold_rows.append({"materials": t["cand"].materials, "holdings": holdings})
        exchange_mats: dict[str, dict] = {}
        for item, mvs in (getattr(self, "_cl_exm_vars", None) or {}).items():
            exchange_mats[item] = {k: self._int_of(v) for k, v in mvs.items()}
        exchange = CL.derive_exchange(hold_rows, exchange_mats)
        overrides: dict[str, int] = {}
        for name in getattr(self, "_cl_buy_touched", set()):
            v = self._cl_buy_vars.get(name)
            if v is None:
                continue
            raw = str(v.get()).strip()
            if raw in ("", self.AUTO_BUY):
                continue
            try:
                overrides[name] = max(0, int(raw))
            except (ValueError, tk.TclError):
                continue
        return CL.LayerInput(targets=targets, exchange=exchange,
                             buy_overrides=overrides, reserve_mult=mult)

    def _cl_autosave(self) -> None:
        self._cl_autosave_job = None
        try:
            ui = self._collect_cl_ui()
        except Exception as exc:  # noqa: BLE001
            self._log(f"自动存档跳过（{exc!r}）", "warn")
            return
        if not ui.targets:
            return
        try:
            self._cl.save_input(ui)
        except Exception as exc:  # noqa: BLE001
            self._log(f"自动存档失败（不影响使用）：{exc!r}", "warn")
            return
        try:
            if getattr(self, "_uis", None):
                wants = {}
                for n in getattr(self, "_cl_buy_touched", set()):
                    v = self._cl_buy_vars.get(n)
                    if v is not None:
                        wants[n] = str(v.get())
                self._uis.save_custom(ui=ui, targets=ui.targets, buy_wants=wants)
        except Exception:  # noqa: BLE001
            pass

    def _custom_read_holdings(self) -> bool:
        """读游戏配方面板里的真实持有量，回填第二层（读不到就保留手填值）.

        为什么要这一步：持有量现在是纯手填，记错就会"该买的没买/多买"。游戏在
        配方详情里直接给了每个材料的"持有 N"，比数仓库可靠。但布局会随赛季变，
        所以约定：**读到才覆盖，读不到一个都不改**，并把手填与实测的差异写在输出里。

        Returns: 是否真的开始读了（没开始读的几种情况都返回 False，调用方可以
        直接往下走，不会卡住「生成计划」）。
        """
        if getattr(self, "_cl_reading", False):
            self._log("正在读取持有量，请稍候…", "warn")
            return False
        # 常驻循环正在操作窗口时不要插入自己的点击（会打断它的导航）
        if self._loop_running:
            self._log("常驻循环正在运行，先点「停止循环」再读持有量", "warn")
            self._set_text(self._cl_out, "常驻循环正在使用游戏窗口，请先停掉它。")
            return False
        try:
            h = self._owner_lock_obj().holder()
            if h is not None and h.owner == "loop" and h.alive:
                self._log(f"常驻循环正在运行（{h.describe()}），先停掉它再读持有量", "warn")
                self._set_text(self._cl_out, "常驻循环正在使用游戏窗口，请先停掉它。")
                return False
        except Exception:  # noqa: BLE001
            pass
        targets = list(self._cl_targets)
        if not targets:
            self._log("先在「第一层」选制造目标，再读持有量", "warn")
            self._set_text(self._cl_out, "请先在第一层选择制造目标。")
            return False

        cfg = self.cfg
        self._cl_reading = True
        self._log(f"开始读取配方面板持有量（{len(targets)} 个目标，每个约 10~15 秒）…", "action")
        self._set_text(self._cl_out,
                       "正在读取游戏配方详情里的真实持有量…\n"
                       "读到才覆盖，读不到保留你手填的值。读取期间请勿操作游戏窗口。")

        def work() -> None:
            from . import custom_layer as CL
            from .anchors import FACILITY_NAMES
            from .flows import GameFlows
            from .session import GameSession

            fac_map = {cn: en for en, cn in FACILITY_NAMES.items()}
            got: dict[str, int] = {}
            notes: list[str] = []
            try:
                session = GameSession(cfg, dry_run=False)
                if not session.ensure_window():
                    self._q.put(("cl_hold_err", "未找到游戏窗口《三角洲行动》，请先窗口化打开游戏"))
                    return
                flows = GameFlows(session)
                cands = CL.load_candidates()
                for t in targets:
                    fac_cn = str(t.get("facility") or "")
                    output = str(t.get("output") or "")
                    cand = next((c for c in (cands.get(fac_cn) or [])
                                 if CL._norm(c.output) == CL._norm(output)), None)
                    names = [m["name"] for m in (cand.materials if cand else [])]
                    counts = [int(m.get("qty") or 1)
                              for m in (cand.materials if cand else [])]
                    one = flows.read_recipe_materials(
                        output, facility=fac_map.get(fac_cn, ""), names=names,
                        expect_counts=counts)
                    got.update(one)
                    notes.append(f"{output}：读到 {len(one)}/{len(names) or '?'} 项")
                self._q.put(("cl_hold_ok", got, notes))
            except Exception as exc:  # noqa: BLE001
                self._q.put(("cl_hold_err", f"{type(exc).__name__}: {exc}"))

        threading.Thread(target=work, name="read_holdings", daemon=True).start()
        return True

    def _on_cl_hold_ok(self, got: dict, notes: list) -> None:
        self._cl_reading = False
        if not got:
            self._log("读持有量：一条也没解析到（界面布局可能变了），已保留手填值、不改动", "warn")
            self._set_text(self._cl_out,
                           "没读到任何材料持有量，已保留你手填的值。\n"
                           "可能原因：不在特勤处/配方未选中/该配方材料行格式变了。\n\n"
                           + "\n".join(str(n) for n in notes))
            # 2026-11-24 修复：一条都没读到时也要接着生成计划。
            # 旧实现直接 return，`_cl_generate_pending_read` 一直是 True，
            # 于是「生成买 / 换 / 造计划」点下去只看到一句"没读到"，
            # 计划文件一个字节都不写（18:23 实测：点了两次都没生成）。
            self._resume_generate_after_read()
            return
        applied, same = [], []
        for name, qty in got.items():
            v = self._cl_hold_vars.get(name)
            if v is None:
                applied.append(f"{name} {qty}（本层未列出，暂存）")
                self._cl_hold_vars[name] = tk.StringVar(value=str(qty))
                continue
            old = str(v.get()).strip()
            if old == str(qty):
                same.append(name)
            else:
                v.set(str(qty))       # 触发 trace → 自动同步"希望买入"的默认缺口
                applied.append(f"{name}: {old} → {qty}")
        self._log(f"读持有量：填入 {len(got)} 项（{', '.join(list(got)[:6])}）", "ok")
        lines = [f"已按游戏实测填入 {len(got)} 项持有量：", "  " + "、".join(applied or ["（均与手填一致）"])]
        if same:
            lines.append("  与手填一致：" + "、".join(same))
        lines.append("")
        lines.append("明细：" + "；".join(str(n) for n in notes))
        lines.append("读不到的材料保留你手填的值。现在可以点「生成买 / 换 / 造计划」。")
        self._set_text(self._cl_out, "\n".join(lines))
        self._resume_generate_after_read()

    def _resume_generate_after_read(self) -> None:
        """自动检测跑完（成功或失败）→ 接着把计划生成掉（2026-11-24 用户口径：默认全自动）."""
        if not getattr(self, "_cl_generate_pending_read", False):
            return
        self._cl_generate_pending_read = False
        try:
            self.after(200, lambda: self._custom_generate(_after_read=True))
        except Exception:  # noqa: BLE001
            pass

    def _custom_zero_all(self) -> None:
        for v in self._cl_hold_vars.values():
            v.set("0")
        for mvs in (getattr(self, "_cl_exm_vars", None) or {}).values():
            for v in mvs.values():
                v.set("0")
        self._sync_exchange_buy_defaults()
        self._cl_schedule_autosave()

    def _custom_clear(self) -> None:
        self._cl_targets.clear()
        self._cl_hold_vars.clear()
        self._cl_buy_vars.clear()
        self._cl_buy_rows.clear()
        self._cl_buy_demand.clear()
        self._cl_buy_touched.clear()
        (getattr(self, "_cl_exm_vars", None) or {}).clear()
        self._custom_refresh()
        self._set_text(self._cl_out, "已清空。")

    def _fit_cl_out(self, text: str, *, min_h: int = 10, max_h: int = 32) -> None:
        """按内容行数把「输出层」文本框撑高，别让计划被截成第一屏.

        2026-11-26 用户反馈「很多材料要买，买入列表只显示原木木板×3」：计划本身
        是 8 项（`data/custom_layer_plan.json` 可查），但 Text 固定 height=12，
        超出部分要滚动才看得到，而滚轮事件被外层 Canvas 吃掉 → 看着就像只有一条。
        现在按行数长高（上限 32 行，再多就真滚），并回到顶部。
        """
        n = text.count("\n") + 1 + 1          # +1 行余量，避免最后一行贴边
        try:
            self._cl_out.configure(height=max(min_h, min(max_h, n)))
            self._cl_out.see("1.0")
        except Exception:  # noqa: BLE001
            pass

    def _custom_generate(self, *, _after_read: bool = False) -> None:
        # 默认全自动（2026-11-24 用户口径）：生成计划前先回游戏配方详情，把
        # 「持有/需要」读回来再算缺口。读不到/循环在跑/没选目标 → 直接用当前
        # 填写值往下走，绝不因此卡住"生成"这个动作。
        # 2026-11-25 用户口径：生成计划**不做实机扫描**。
        # 扫描会把「正在制造 → 材料暂不可见」读成 0，还会把开造/失败读反
        # （防具台尤其频繁），计划跟着错。这里只用界面上你填的「持有」当参考
        # 记录算缺口；真实库存交给循环启动时的对账去校正。
        # 需要读真实持有量时，仍可手动点「读当前设施持有量」。
        self._cl_generate_pending_read = False
        if not self._cl_targets:
            self._set_text(self._cl_out, "先在「第一层」选制造目标，再生成计划。")
            return
        # 唯一一份「读界面」的逻辑（生成 / 自动存档共用）
        ui = self._collect_cl_ui()
        targets = ui.targets
        # 生成前按当前持有量再刷一次行内提示（用户手改过的不动）
        self._sync_exchange_buy_defaults()
        plan = self._cl.build_custom_plan(ui, self._cl_candidates)
        self._cl.save_input(ui)
        # 存档（2026-11-25）：把这次填写记进 data/ui_state.json，下次打开自动回填。
        # 只写这份快照，绝不改循环实际读的两份文件；失败也不影响生成本身。
        try:
            if getattr(self, "_uis", None):
                wants = {}
                for _n in getattr(self, "_cl_buy_touched", set()):
                    _v = self._cl_buy_vars.get(_n)
                    if _v is not None:
                        try:
                            wants[_n] = str(_v.get())
                        except Exception:  # noqa: BLE001
                            pass
                if self._uis.save_custom(ui=ui, targets=targets, buy_wants=wants):
                    self._log("填写已存档（下次打开自动回填，可点「载入上次填写」恢复）", "info")
        except Exception as _exc:  # noqa: BLE001
            self._log(f"填写存档失败（不影响计划）：{_exc!r}", "warn")
        try:
            from pathlib import Path
            data_dir = Path(__file__).resolve().parents[2] / "data"
            (data_dir / "custom_layer_plan.json").write_text(
                __import__("json").dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
        lines = ["自定义制造层计划"
                 f"（普通材料备料 {plan.get('reserve_mult', 3)} 倍：需要 n → 备 3n；"
                 "兑换品只看存量）\n"]
        # 三段都带上条数：文本框高度有限，先让用户看到"一共有几项"，
        # 不至于把"第 1 条之后还有 7 条"误读成"只买这一样"。
        lines.append(f"【制造】共 {len(plan['craft'])} 项")
        for c in plan["craft"]:
            lines.append(f"  {c['facility_cn']} · {c['output']} ×{c['batches']} 批 "
                         f"(产出 {c['output_qty']}，约 {int(c['craft_seconds'] / 60)} 分钟)")
        if not plan["craft"]:
            lines.append("  （无）")
        lines.append(f"\n【兑换】共 {len(plan['exchange'])} 项")
        for e in plan["exchange"]:
            why = {"low": "存量<4 补一组", "base": "保底组数"}.get(
                str(e.get("trigger") or ""), "")
            lines.append(f"  {e['item']}：本批需要 {e['need']}，存量 {e['hold']} → "
                         f"换 {e['groups']} 组，得 {e['output_qty']} 个"
                         + (f"（{why}）" if why else ""))
        if not plan["exchange"]:
            lines.append("  （无：存量都 ≥4，按你的口径不管）")
        lines.append(f"\n【买入】共 {len(plan['buy'])} 项")
        for b in plan["buy"]:
            why = f"  — {b['reason']}" if b.get("reason") else ""
            lines.append(f"  {b['name']} ×{b['qty']}{why}")
        if not plan["buy"]:
            lines.append("  （无）")
        if plan["risks"]:
            lines.append(f"\n【风险提示】共 {len(plan['risks'])} 条")
            for r in plan["risks"]:
                lines.append("  ! " + r)
        lines.append("\n已保存到 data/custom_layer_input.json 与 data/custom_layer_plan.json。")
        lines.append("此计划仅生成，不会自动提交；需要执行请用底部「开始自动制造」。")
        text = "\n".join(lines)
        self._set_text(self._cl_out, text)
        self._fit_cl_out(text)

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
        for col in range(11):
            bar.grid_columnconfigure(col, weight=0)
        bar.grid_columnconfigure(9, weight=1)

        self.btn_market = self._big_button(bar, "更新行情", self.on_update_market, col=0)
        self.btn_plan = self._big_button(bar, "生成计划", self.on_generate_plan, col=1)
        self.btn_start = self._big_button(bar, "开始自动制造 (F9)", self.on_start_automation,
                                          col=2, bg=COLORS["start"], active=COLORS["start_active"])
        # 常驻循环：读你在「自定义制造层 / 自定义售卖」页填的数据，一直跑到你点停止。
        # 与 F9 是两条互斥的路：F9 跑完当前计划就结束，常驻循环不会自己结束。
        self.btn_loop = self._big_button(bar, "常驻循环", self.on_toggle_loop, col=3)
        self.btn_stop = self._big_button(bar, "暂停/停止 (F12)", self.on_stop_automation,
                                         col=4, bg=COLORS["stop"], active=COLORS["stop_active"])
        self.btn_assist = self._big_button(bar, "", self.on_toggle_assist, col=5)
        self.btn_dry = self._big_button(bar, "", self.on_toggle_dry_run, col=6)
        self.btn_data = self._big_button(bar, "打开数据目录", self.on_open_data, col=7)
        self.btn_settings = self._big_button(bar, "设置", self.on_settings, col=8)
        self.btn_quit = self._big_button(bar, "退出", self._on_close, col=10, bg=COLORS["btn"],
                                         active=COLORS["btn_active"])
        self._refresh_dry_button()
        self._refresh_assist_button()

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
        if getattr(self, "assist", False):
            self._log("当前为半自动（ASSIST）：会真实点击到提交点并停住，最后一下由你点；"
                      "程序仍不会提交。", "warn")
        elif self.safety.dry_run:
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
        elif kind == "loop_stopped":
            self._on_loop_stopped(event[1])
        elif kind == "automation_finished":
            self._busy["automation"] = False
        elif kind == "probe_ok":
            self._on_probe_ok(event[1], event[2], event[3], event[4], event[5],
                              event[6] if len(event) > 6 else (0, 0))
        elif kind == "probe_err":
            self._busy["probe"] = False
            if hasattr(self, "btn_probe"):
                self.btn_probe.configure(state="normal", text="识别当前界面")
            self._log(f"识别当前界面失败：{event[1]}", "error")
            self._set_status(f"识别失败：{event[1]}", "err")
        elif kind == "cl_hold_ok":
            self._on_cl_hold_ok(event[1], event[2] if len(event) > 2 else [])
        elif kind == "cl_hold_err":
            self._cl_reading = False
            self._log(f"读取持有量失败：{event[1]}", "error")
            self._set_text(self._cl_out, f"读取失败：{event[1]}\n已保留你手填的值。")
            self._resume_generate_after_read()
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
    # ================================================================ 窗口占用锁
    def _owner_lock_obj(self):
        if self._owner_lock is None:
            from .loop_lock import OwnerLock
            self._owner_lock = OwnerLock()
        return self._owner_lock

    def _claim_game_window(self) -> bool:
        """声明"GUI 要用游戏窗口"（与常驻循环互斥）.

        只拦"另一个**活着的**进程明确占着"这一种情况；锁文件损坏 / 读写失败时
        一律放行（不能因为锁的问题让 GUI 起不来）。
        """
        try:
            ok, why = self._owner_lock_obj().acquire("gui", ttl=90, wait=0)
        except Exception as exc:  # noqa: BLE001
            self._log(f"窗口占用锁异常（不阻断）：{exc!r}", "warn")
            return True
        if not ok:
            self._log(f"游戏窗口正被占用（{why}）。"
                      f"请先停掉 tools/custom_loop.py / dfauto_guard.py 再启动自动。", "error")
            self._set_status("游戏窗口被占用：先停掉常驻循环", "err")
            return False
        self._owner_held = True
        return True

    def _tick(self) -> None:
        if self._closing:
            return
        self._tick_count += 1
        try:
            # 持锁期间续心跳；停止后释放，别让常驻循环因为"锁没放"起不来
            if self._runner_running:
                if self._owner_held:
                    try:
                        self._owner_lock_obj().beat("gui")
                    except Exception:  # noqa: BLE001
                        pass
            elif self._owner_held:
                try:
                    self._owner_lock_obj().release()
                except Exception:  # noqa: BLE001
                    pass
                self._owner_held = False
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
            text = "干跑：开" + ("＋半自动" if getattr(self, "assist", False) else "")
            self.btn_dry.configure(text=text, bg=COLORS["btn"], fg=COLORS["warn"])
        else:
            self.btn_dry.configure(text="干跑：关（实跑）", bg=COLORS["btn"], fg=COLORS["err"])

    def _refresh_assist_button(self) -> None:
        """ASSIST 按钮：只是「停在提交点」的开关，不代表任何提交权限。"""
        try:
            if self.assist:
                self.btn_assist.configure(text="半自动：开（停确认框）",
                                          bg=COLORS["btn"], fg=COLORS["warn"])
            else:
                self.btn_assist.configure(text="半自动：关", bg=COLORS["btn"],
                                          fg=COLORS["muted"])
        except Exception:  # noqa: BLE001 - 按钮尚未创建时忽略
            pass

    def _plan_signature(self) -> str:
        """当前计划指纹：计划变了就重置 ASSIST 续跑游标，避免续跑到旧计划的步骤上。"""
        try:
            import hashlib
            blob = repr(self.plan)
            return hashlib.sha1(blob.encode("utf-8", "replace")).hexdigest()[:12]
        except Exception:  # noqa: BLE001
            return "unknown"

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
                try:
                    size = tuple(session._frame.size)
                except Exception:  # noqa: BLE001
                    size = (0, 0)
                self._q.put(("probe_ok", key, str(zh), score, texts, len(lines), size))
            except Exception as exc:  # noqa: BLE001
                self._q.put(("probe_err", f"{type(exc).__name__}: {exc}"))

        threading.Thread(target=work, name="dfauto-probe", daemon=True).start()

    def _on_probe_ok(self, key: str, zh: str, score: float, texts: list[str],
                     total: int, size: tuple[int, int] = (0, 0)) -> None:
        self._busy["probe"] = False
        if hasattr(self, "btn_probe"):
            self.btn_probe.configure(state="normal", text="识别当前界面")
        ocr = "，".join(texts) if texts else "（未识别到文本）"
        try:
            w, h = int(size[0]), int(size[1])
        except Exception:  # noqa: BLE001
            w = h = 0
        win = f"{w}×{h}" if w and h else "尺寸未知"
        hint = ""
        if w and h and w < 1440:
            hint = "（低于 1440 宽，金额可能误读，建议改到 1600×900）"
        self._log(f"当前界面: {key}({zh}) 置信度 {score:.1f} | 窗口 {win}{hint} | "
                  f"OCR({len(texts)}/{total} 行): {ocr}", "ok")
        self._set_status(f"当前界面: {key}({zh}) · 置信度 {score:.1f} · 窗口 {win} · 共 {total} 行文本", "ok")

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
    # ============================================================ 常驻循环
    def on_toggle_loop(self) -> None:
        """没在跑就启动，在跑就请求停止（同一个按钮，状态看 _loop_running）."""
        if self._loop_running:
            self._stop_loop()
        else:
            self._start_loop()

    def _start_loop(self) -> None:
        """常驻循环入口：直接用你在客户端里填的自定义数据，一直跑到手动停.

        和 F9 的区别：F9 把当前计划跑完就结束；这里一圈接一圈——对账、领取、上架、
        采购缺料、开工、睡到下一件事，直到「停止循环」/ F12。
        """
        if self._loop_running:
            self._log("常驻循环已在运行。", "warn")
            return
        if self._runner_running:
            self._log("Supervisor（F9）正在运行：先停掉它，两条路不能同时点同一个窗口。", "warn")
            return
        # 循环每轮都读这两份文件；缺了会空转到天亮，不如现在拦下来
        data = config_mod.ROOT / "data"
        need = {"自定义制造层": data / "custom_layer_plan.json",
                "自定义售卖清单": data / "custom_sell_list.json"}
        missing = [k for k, p in need.items() if not p.exists()]
        if missing:
            self._log(f"缺少{'、'.join(missing)}数据：先在对应页面生成一次再开循环", "error")
            self._set_status("常驻循环：缺自定义数据", "err")
            return
        if not messagebox.askyesno(
                "常驻循环",
                "会一圈接一圈地执行：对账 → 领取 → 上架 → 采购缺料 → 开工 → 睡到下一件事，\n"
                "直到你点「停止循环」或按 F12。\n\n"
                "期间独占游戏窗口（游戏必须保持在前台），并按当前实跑/干跑设置真实提交。\n\n"
                "确认开始？", parent=self):
            return
        if not self._claim_game_window():
            return
        from . import resident as RS
        RS.clear_stop()
        RS.set_log_sink(self._automation_log)
        self._loop_running = True
        self.btn_loop.configure(text="停止循环", bg=COLORS["stop"],
                                activebackground=COLORS["stop_active"])
        self.btn_start.configure(state="disabled")
        self._log("常驻循环启动：领取 / 上架 / 采购 / 开工，睡眠中也能被 F12 打断", "action")
        self._set_status("常驻循环运行中 · F12 停止", "ok")
        cfg = config_mod.load()

        def work() -> None:
            code = RS.EXIT_ERROR
            try:
                code = RS.run_resident(cfg, owner="gui", lock=self._owner_lock_obj(),
                                       rehearse=False, once=False)
            except Exception as exc:  # noqa: BLE001 - 线程里抛出去没人接
                self._q.put(("log", f"常驻循环异常：{exc!r}", "error"))
            finally:
                self._q.put(("loop_stopped", code))

        self._loop_thread = threading.Thread(target=work, name="dfauto-resident", daemon=True)
        self._loop_thread.start()

    def _stop_loop(self) -> None:
        """请求停止：只置标志，正在做的那个动作会做完（半截点击更危险）."""
        from . import resident as RS
        RS.request_stop()
        self.btn_loop.configure(state="disabled", text="停止中…")
        self._log("已请求停止常驻循环：当前动作做完就收尾，不再有新的点击", "warn")

    def _on_loop_stopped(self, code: Any) -> None:
        from . import resident as RS
        RS.set_log_sink(None)
        self._loop_running = False
        self.btn_loop.configure(state="normal", text="常驻循环", bg=COLORS["btn"],
                                activebackground=COLORS["btn_active"])
        self.btn_start.configure(state="normal")
        if self._owner_held:
            try:
                self._owner_lock_obj().release()
            except Exception:  # noqa: BLE001
                pass
            self._owner_held = False
        tag = {0: "正常结束", 1: "异常退出", 2: "窗口被占用", 3: "需要人工确认"}.get(code, str(code))
        self._log(f"常驻循环已退出：{tag}（code={code}）", "warn")
        self._set_status(f"常驻循环已停止（{tag}）", "warn")

    def on_start_automation(self) -> None:
        """F9：唯一入口 = SupervisorRuntime（旧 AutomationRunner 不再被 F9 使用）。

        5E 安全约束：默认 OFF；必须显式切 OBSERVE；只允 dry-run；安全锁未解除拒绝。
        """
        if self._busy["automation"]:
            self._log("正在启动 Supervisor，请稍候…", "warn")
            return
        if self._loop_running:
            self._log("常驻循环正在运行：先点「停止循环」，F9 与循环不能同时点窗口。", "warn")
            return
        if self._runner_running:
            self._log("Supervisor 已在运行中（F12 可急停）。", "warn")
            return
        if self.plan is None:
            self._log("尚未生成计划：请先「更新行情」→「生成计划」。", "error")
            return
        decision = decide_gui_start(
            mode=self.mode_controller.state.mode, dry_run=bool(self.safety.dry_run),
            supervisor_available=True, already_running=self._runner_running,
            safety_known=True, live=bool(self.live),
            runtime_locked=bool(self.mode_controller.state.needs_unlock))
        if not decision.allowed:
            self._log(f"F9 启动被拒绝：{decision.reason}", "warn")
            self._set_status(f"Supervisor 拒绝启动：{decision.reason}", "warn")
            return
        # 与常驻循环互斥：抢不到窗口锁就别启动，否则两个进程互抢焦点
        if not self._claim_game_window():
            return
        self.safety.reset()
        # 实战：dry_run 由配置决定；否则强制干跑（半自动也走干跑 + 保留现场）。
        self.safety.dry_run = not bool(self.live)
        self._start_error_seq = self._error_seq
        self._busy["automation"] = True
        self.btn_start.configure(state="disabled", text="启动中…")
        assist = bool(self.assist)
        offset = 0
        if assist:
            sig = self._plan_signature()
            if self._assist_sig != sig:
                self._assist_sig = sig
                self._assist_cursor = 0
            offset = int(self._assist_cursor or 0)
            self._log(f"F9 → SupervisorRuntime（OBSERVE / dry-run + ASSIST：从第 {offset + 1} 步"
                      "续跑，停在提交点由人工确认）", "action")
        elif self.live:
            self._log("F9 → SupervisorRuntime（ENFORCE / LIVE：真实提交，"
                      "逐项授权键 + 预算上限生效，F12 急停）", "warn")
        else:
            self._log("F9 → SupervisorRuntime（OBSERVE / dry-run，不点击）", "action")
        cfg, plan = self.cfg, self.plan

        def work() -> None:
            try:
                from .gui_supervisor import build_gui_supervisor
                runtime, meta = build_gui_supervisor(
                    cfg, plan, log_cb=self._automation_log, operator="gui",
                    assist=assist)
                count = runtime.start(offset=offset)
                self._q.put(("automation_started", runtime))
                self._q.put(("log", f"Supervisor 已入队 {count} 个任务"
                                    f"（dry-run{' + ASSIST' if assist else ''}）", "ok"))
                if assist and count == 0:
                    self._q.put(("log", "半自动：当前计划已全部推进完，未再入队任务。"
                                        "请重新「生成计划」，或关闭半自动。", "warn"))
                # 半自动一次只推进 1 个任务：否则后续任务会把上一个任务的确认弹窗压掉。
                result = runtime.drain(max_tasks=1 if assist else None)
                if assist:
                    executed = int(getattr(result, "executed", 0) or 0)
                    total = offset + count
                    if executed:
                        self._assist_cursor = offset + executed
                    if total and offset + executed >= total:
                        self._q.put(("log", f"半自动：计划已全部推进完（共 {total} 步）。", "ok"))
                    elif executed:
                        self._q.put(("log",
                                     f"半自动：已完成第 {offset + executed}/{total} 步并停在提交点。"
                                     "在游戏内核对并点最后一步后，按 F9 继续；F12 停止。",
                                     "warn"))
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
        tag = "OBSERVE / dry-run + ASSIST（停在提交点）" if self.assist \
            else "OBSERVE / dry-run"
        self._log(f"Supervisor 已启动（{tag}）。F12 急停。", "ok")
        self._set_status(f"Supervisor 运行中（{tag}）· F12 急停", "ok")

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
        # 常驻循环也归这个按钮管：先请求停循环，再走原来的急停收口
        if self._loop_running:
            self._stop_loop()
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
    def on_toggle_assist(self) -> None:
        """ASSIST 半自动：干跑到提交点后保留现场，由人工点最后一下。

        安全边界：本开关**不会**打开真实提交。服务层仍在 dry-run 分支返回
        ``ServiceStatus.ASSIST``，闸门不调用 submit；executor 的 ``allow_real``
        恒为 False。它只改变「到提交点后是否清理现场」。
        """
        self.assist = not bool(getattr(self, "assist", False))
        self.cfg.setdefault("automation", {})["assist"] = self.assist
        try:
            config_mod.save(self.cfg)
        except Exception as exc:  # noqa: BLE001
            self._log(f"保存配置失败：{exc}", "error")
        self._refresh_assist_button()
        self._refresh_dry_button()
        if self.assist:
            self._log("半自动已开启：购买/兑换停在确认弹窗，上架停在表单，制造停在配方页；"
                      "程序不会点提交，最后一下由你点。", "warn")
            self._log("提示：半自动每次只执行 1 个任务，跑完请确认游戏内状态后按 F9 继续。",
                      "warn")
        else:
            self._log("半自动已关闭：恢复纯干跑（到提交点自动取消/关闭，不留现场）。", "info")

    def on_toggle_dry_run(self) -> None:
        """切换干跑。未开实战总开关时锁定为干跑；开了才允许切到实跑。"""
        if not self.live:
            if not self.safety.dry_run:
                self._log("未开启实战总开关（safety.live_trading），已恢复 dry_run=True", "warn")
            self.safety.dry_run = True
            self.cfg.setdefault("automation", {})["dry_run"] = True
            try:
                config_mod.save(self.cfg)
            except Exception as exc:  # noqa: BLE001
                self._log(f"保存配置失败：{exc}", "error")
            self._refresh_dry_button()
            self._log("干跑已锁定为开启（未开实战总开关）", "ok")
            return
        self.safety.dry_run = not self.safety.dry_run
        self.cfg.setdefault("automation", {})["dry_run"] = bool(self.safety.dry_run)
        try:
            config_mod.save(self.cfg)
        except Exception as exc:  # noqa: BLE001
            self._log(f"保存配置失败：{exc}", "error")
        self._refresh_dry_button()
        self._log("干跑：关（实跑）" if not self.safety.dry_run else "干跑：开", "warn")

    def _refresh_supervisor_status(self) -> None:
        try:
            status = (self.supervisor_runtime.status()
                      if self.supervisor_runtime is not None else None)
            summary = format_status_summary(status)
            self.sup_status.configure(text=summary)
            mode = self.mode_controller.state.mode
            self.btn_sup_mode.configure(
                text=f"模式：{mode.value.upper()}（切换）")
            locked = bool(self.mode_controller.state.needs_unlock)
            self.btn_sup_unlock.configure(state="normal" if locked else "disabled")
            live_txt = "LIVE 实跑" if self.live else "dry-run 锁定"
            self.card_mode_val.configure(
                text=f"Supervisor {mode.value.upper()} · {live_txt}"
                     + (" · 半自动" if getattr(self, "assist", False) else "") + " · "
                     + ("安全锁：需解锁" if locked else "安全锁：正常"),
                fg=COLORS["err"] if locked else COLORS["warn"])
        except Exception as exc:  # noqa: BLE001
            self._log(f"Supervisor 状态刷新失败：{exc}", "debug")

    def on_cycle_supervisor_mode(self) -> None:
        cur = self.mode_controller.state.mode
        if self.live:
            order = [SupervisorMode.OFF, SupervisorMode.OBSERVE, SupervisorMode.ENFORCE]
        else:
            order = [SupervisorMode.OFF, SupervisorMode.OBSERVE]
        try:
            idx = order.index(cur)
        except ValueError:
            idx = -1
        target = order[(idx + 1) % len(order)]
        ok, reason = switch_mode_allowed(cur, target, live=bool(self.live))
        if not ok:
            self._log(f"模式切换被拒绝：{reason}", "warn")
            return
        if target is SupervisorMode.OBSERVE:
            if not messagebox.askyesno(
                    "切换 OBSERVE",
                    "进入 OBSERVE 模式（仍为 dry-run，不真实点击/买卖）。继续？"):
                return
        if target is SupervisorMode.ENFORCE:
            if not messagebox.askyesno(
                    "切换 ENFORCE（实战）",
                    "进入 ENFORCE 模式：F9 将真实下单/上架/兑换，"
                    "受 safety.allow_* 授权键与预算上限约束。继续？"):
                return
        try:
            set_mode(self.mode_controller, target, live=bool(self.live))
        except Exception as exc:  # noqa: BLE001
            self._log(f"模式切换失败：{exc}", "error")
            return
        self._log(f"Supervisor 模式切换为 {target.value.upper()}"
                  + ("（LIVE 实跑）" if target is SupervisorMode.ENFORCE else "（dry-run）"), "ok")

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
            ok = elevate.relaunch_gui()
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
        # 常驻循环在自己的线程里：必须先发停止并等它收尾，否则进程退了但
        # 半截点击/写文件还悬着（账本会停在 doing，下次要人工确认）。
        if self._loop_running:
            try:
                from . import resident as RS
                RS.request_stop()
                # 这里主线程已经停了事件泵，_loop_running 不会再被更新，
                # 只能看线程本身死没死（最多等 30s，够一次点击收尾）。
                thread = self._loop_thread
                for _ in range(60):
                    if thread is None or not thread.is_alive():
                        break
                    time.sleep(0.5)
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
