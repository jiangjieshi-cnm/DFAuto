"""DFAuto 入口：``python -m dfauto.app``.

用法::

    python -m dfauto.app                 # 启动图形界面（默认，等同 --gui）
    python -m dfauto.app --gui           # 启动图形界面
    python -m dfauto.app --plan          # 无界面生成计划并打印（需 planner 就绪）
    python -m dfauto.app --selftest      # 环境自检（管理员/窗口/OCR/tkinter/依赖）
    python -m dfauto.app --version       # 版本信息

启动时总会先 :func:`dfauto.config.ensure_dirs`。若 ``game.require_admin=true`` 且当前
不是管理员：GUI 只在顶部提示并提供“以管理员重启”按钮，**不强制退出**；命令行模式
同样不强制退出（自动化真正动键鼠前由 safety / automation 再校验）。
"""
from __future__ import annotations

import argparse
import importlib.util
import logging
import os
import platform
import sys
import time
import traceback
from typing import Any

from . import __version__, config as config_mod

APP_NAME = "DFAuto"
BANNER = f"{APP_NAME} v{__version__} · 三角洲行动特勤处自动制造"


# ---------------------------------------------------------------- 小工具
def _spec_exists(dotted: str) -> bool:
    try:
        return importlib.util.find_spec(dotted) is not None
    except Exception:  # noqa: BLE001 - 父包缺失 / 导入期异常都视为未就绪
        return False


def _harden_stdio() -> None:
    """命令行输出兜底：控制台编码不支持的字形用替代符，而不是抛 UnicodeEncodeError。

    PyInstaller 打包版在中文 Windows 下 stdout 是 GBK（即使设置了 PYTHONUTF8），
    而计划报告里会出现 ``⚠``/``→`` 等字符，所以这里统一把 errors 调成 replace。
    不改变 encoding，避免中文控制台变成乱码。
    """
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None:
            continue
        try:
            stream.reconfigure(errors="replace")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass


def _disable_quick_edit() -> None:
    """关掉本控制台的「快速编辑模式」，避免鼠标一划就冻住整个程序.

    2026-11-28 两次实机事故：鼠标在控制台文本区单击 → conhost 进入选择状态
    （窗口标题前出现「选择」）→ 所有往 stdout 的写入被内核同步挂起、**没有超时**
    → ``resident.log()`` 的 ``print`` 卡住 → 执行线程冻死，日志文件也不再增长。
    关掉这个标志后单击不再进入选择状态，滚轮/复制仍可用（改右键菜单复制）。
    """
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        STD_INPUT_HANDLE = -10
        ENABLE_QUICK_EDIT_MODE = 0x0040
        ENABLE_EXTENDED_FLAGS = 0x0080

        handle = kernel32.GetStdHandle(STD_INPUT_HANDLE)
        if handle in (None, 0, -1):
            return
        mode = wintypes.DWORD()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return                      # 没有控制台（pythonw / 重定向）时直接跳过
        new_mode = (mode.value & ~ENABLE_QUICK_EDIT_MODE) | ENABLE_EXTENDED_FLAGS
        if new_mode != mode.value:
            kernel32.SetConsoleMode(handle, new_mode)
    except Exception:  # noqa: BLE001 - 拿不到控制台就算了，不能影响启动
        pass


def _module_version(module_name: str) -> str:
    try:
        mod = __import__(module_name)
    except Exception:  # noqa: BLE001
        return ""
    for attr in ("__version__", "VERSION"):
        value = getattr(mod, attr, None)
        if value:
            return str(value)
    return ""


class _Report:
    """自检报告：``ok`` 计入失败，``info`` 只展示。"""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.failures = 0

    def ok(self, name: str, detail: str = "") -> None:
        self.lines.append(f"  [OK]   {name}" + (f"  {detail}" if detail else ""))

    def fail(self, name: str, detail: str = "") -> None:
        self.failures += 1
        self.lines.append(f"  [FAIL] {name}" + (f"  {detail}" if detail else ""))

    def info(self, name: str, detail: str = "") -> None:
        self.lines.append(f"  [--]   {name}" + (f"  {detail}" if detail else ""))

    def section(self, title: str) -> None:
        self.lines.append(f"\n[{title}]")


# ---------------------------------------------------------------- 自检
def selftest(cfg: dict[str, Any] | None = None) -> int:
    """环境自检；返回进程退出码（0=通过）。"""
    cfg = cfg or config_mod.load()
    report = _Report()
    print(f"{BANNER}")
    print(f"自检时间: {time.strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"Python: {platform.python_version()} ({sys.executable})")
    print(f"项目根: {config_mod.ROOT}")

    # -- 核心依赖 ----------------------------------------------------------
    report.section("核心依赖")
    report.ok("Python", platform.python_version())
    in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    if in_venv:
        report.ok("虚拟环境", sys.prefix)
    else:
        report.info("虚拟环境", f"未在 venv 中运行（{sys.prefix}）")

    for mod_name, label in (
        ("yaml", "PyYAML"),
        ("numpy", "numpy"),
        ("cv2", "opencv-python"),
        ("PIL", "pillow"),
        ("requests", "requests"),
        ("mss", "mss"),
        ("pyautogui", "pyautogui"),
        ("pydirectinput", "pydirectinput"),
        ("onnxruntime", "onnxruntime"),
    ):
        try:
            __import__(mod_name)
            report.ok(label, _module_version(mod_name))
        except Exception as exc:  # noqa: BLE001
            report.fail(label, f"{type(exc).__name__}: {exc}")

    # -- tkinter ------------------------------------------------------------
    report.section("图形界面")
    try:
        import tkinter as tk
        import tkinter.font as tkfont

        root = tk.Tk()
        root.withdraw()
        font_family = ""
        families = set(tkfont.families(root))
        for candidate in ("Microsoft YaHei UI", "Microsoft YaHei", "Noto Sans CJK SC",
                          "SimHei", "Segoe UI"):
            if candidate in families:
                font_family = candidate
                break
        root.destroy()
        report.ok("tkinter", f"Tk {tk.TkVersion}")
        if font_family:
            report.ok("中文字体", font_family)
        else:
            report.fail("中文字体", "未找到微软雅黑/黑体，界面可能显示豆腐块")
    except Exception as exc:  # noqa: BLE001
        report.fail("tkinter", f"{type(exc).__name__}: {exc}")

    # -- OCR ----------------------------------------------------------------
    report.section("OCR")
    if not _spec_exists("rapidocr_onnxruntime"):
        report.fail("rapidocr_onnxruntime", "未安装")
    else:
        try:
            import numpy as np

            from . import perception as perception_mod

            started = time.time()
            ocr = perception_mod.legacy_ocr()
            blank = np.full((96, 384, 3), 255, dtype=np.uint8)
            lines = ocr.read(blank, min_score=0.0)
            report.ok("RapidOCR", f"引擎加载+推理 {len(lines)} 行, {time.time() - started:.1f}s")
        except Exception as exc:  # noqa: BLE001
            report.fail("RapidOCR", f"{type(exc).__name__}: {exc}")

    # -- Windows 能力 -------------------------------------------------------
    report.section("Windows 能力")
    try:
        from . import elevate, winio

        report.info("管理员权限", "是" if elevate.is_admin() else
                    "否（GUI 顶部会提示，可点“以管理员重启”；不强制退出）")
        if elevate.is_admin():
            report.ok("提权状态", "已以管理员运行")
        # 屏幕 + 截图
        try:
            vx, vy, vw, vh = winio.virtual_screen()
            report.ok("虚拟屏幕", f"{vw}x{vh} @ ({vx},{vy})")
            img = winio.capture_region(0, 0, 16, 16)
            report.ok("屏幕截图", f"ImageGrab 可用 ({img.size[0]}x{img.size[1]})")
        except Exception as exc:  # noqa: BLE001
            report.fail("屏幕截图", f"{type(exc).__name__}: {exc}")
        # 游戏窗口
        try:
            win = winio.find_game_window()
            if win is None:
                report.info("游戏窗口", "未检测到《三角洲行动》（不影响自检，可稍后开启）")
            else:
                try:
                    cw, ch = win.client_size()
                except Exception:  # noqa: BLE001
                    cw = ch = 0
                report.ok("游戏窗口", f"{win.title} · 客户区 {cw}x{ch} · "
                                      f"{'前台' if win.is_foreground() else '后台'}")
        except Exception as exc:  # noqa: BLE001
            report.info("游戏窗口", f"检测失败（{type(exc).__name__}: {exc}）")
    except Exception as exc:  # noqa: BLE001
        report.fail("winio", f"{type(exc).__name__}: {exc}")

    # -- 配置与目录 ---------------------------------------------------------
    report.section("配置 / 目录")
    try:
        config_mod.ensure_dirs()
        report.ok("目录", str(config_mod.ROOT))
        if config_mod.CONFIG_FILE.exists():
            report.ok("配置文件", str(config_mod.CONFIG_FILE))
        else:
            report.info("配置文件", f"{config_mod.CONFIG_FILE} 不存在，将使用默认值")
        game_cfg = cfg.get("game") or {}
        report.info("game.require_admin",
                    f"{bool(game_cfg.get('require_admin', True))} · "
                    f"dry_run={bool((cfg.get('automation') or {}).get('dry_run', True))}")
    except Exception as exc:  # noqa: BLE001
        report.fail("配置 / 目录", f"{type(exc).__name__}: {exc}")

    # -- 可选业务模块（开发期可能未就绪，不计失败）--------------------------
    report.section("业务模块（未就绪不计失败）")
    for dotted, label in (
        ("dfauto.market.sources", "行情 market.sources"),
        ("dfauto.market", "行情 market"),
        ("dfauto.planner", "计划 planner"),
        ("dfauto.session", "游戏会话 session"),
        ("dfauto.automation", "自动化 automation"),
    ):
        if _spec_exists(dotted):
            report.info(label, "就绪")
        else:
            report.info(label, "未就绪")
    if _spec_exists("PyInstaller"):
        report.info("PyInstaller", _module_version("PyInstaller") or "已安装（可打包）")
    else:
        report.info("PyInstaller", "未安装（打包前执行 pip install pyinstaller）")
    report.info("运行模式", "打包 exe（sys.frozen）" if getattr(sys, "frozen", False) else "源码运行")

    # -- 汇总 ---------------------------------------------------------------
    print("\n".join(report.lines))
    print()
    if report.failures:
        print(f"自检结果: 失败 {report.failures} 项（见上方 [FAIL]）")
        return 1
    print("自检结果: 通过（0 项失败）")
    return 0


# ---------------------------------------------------------------- 无界面计划
def _print_plan(plan: Any) -> None:
    options = list(getattr(plan, "options", []) or [])
    generated = getattr(plan, "generated_at", 0) or time.time()
    print()
    print("=" * 78)
    print(f"制造计划 · 生成于 {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(float(generated)))}")
    print(f"候选方案: {len(options)} 条")
    print("=" * 78)
    if not options:
        print("（没有正利润候选方案，详见下方警告/报告）")
    else:
        header = ("设施", "产物", "数量", "耗时min", "材料成本", "售价",
                  "手续费", "利润", "小时利润", "保值分")
        fmt = "{:<10}{:<24}{:>5}{:>8.1f}{:>10,}{:>10,}{:>9,}{:>10,}{:>11,.0f}{:>7.2f}"
        print("{:<10}{:<24}{:>5}{:>8}{:>10}{:>10}{:>9}{:>10}{:>11}{:>7}".format(*header))
        print("-" * 104)
        for opt in options[:40]:
            def get(key: str, default: Any = 0) -> Any:
                if isinstance(opt, dict):
                    return opt.get(key, default)
                return getattr(opt, key, default)

            qty = int(get("output_qty", 1) or 1)
            material_cost = get("material_cost", None)
            if material_cost is None:
                material_cost = sum(int((m.get("qty", 0) if isinstance(m, dict) else getattr(m, "qty", 0)) or 0)
                                    * int((m.get("unit_price", 0) if isinstance(m, dict)
                                           else getattr(m, "unit_price", 0)) or 0)
                                    for m in (get("materials", []) or []))
            unit_price = int(get("sell_price", 0) or 0)
            gross = unit_price * qty
            fee = int(round(gross * float(get("fee_rate", 0) or 0)))
            profit = get("profit", None)
            profit = int(profit) if profit is not None else gross - int(material_cost) - fee
            print(fmt.format(
                str(get("facility", ""))[:10], str(get("output", ""))[:24], qty,
                float(get("craft_seconds", 0) or 0) / 60.0, int(material_cost), gross, fee,
                profit, float(get("profit_per_hour", 0) or 0),
                float(get("trend_score", 0) or 0)))
        if len(options) > 40:
            print(f"…… 其余 {len(options) - 40} 条已省略")

    buy_list = list(getattr(plan, "buy_list", []) or [])
    if buy_list:
        print("\n建议采购清单:")
        for need in buy_list[:20]:
            get = (lambda k, d=None: need.get(k, d)) if isinstance(need, dict) else (
                lambda k, d=None: getattr(need, k, d))
            name = get("name", "?")
            qty = get("qty", 0)
            max_price = get("max_unit_price", 0) or 0
            print(f"  - {name} x{qty}  最高可接受单价 {int(max_price):,}")

    warnings = list(getattr(plan, "warnings", []) or [])
    if warnings:
        print("\n警告:")
        for warning in warnings[:10]:
            print(f"  ! {warning}")

    report_md = str(getattr(plan, "report_md", "") or "").strip()
    if report_md:
        print("\n计划报告:")
        print(report_md)


def cmd_plan(cfg: dict[str, Any]) -> int:
    """``--plan``：无界面生成计划并打印；模块未就绪时友好报错（不抛 traceback）。"""
    print(BANNER)
    print(f"项目根: {config_mod.ROOT}")
    if not _spec_exists("dfauto.planner"):
        print("[x] 计划模块未就绪：dfauto.planner 尚未实现（由 market-planner 负责）。")
        print("    这是开发期正常状态；GUI 的「生成计划」按钮会给出同样的友好提示。")
        print("    就绪后重新运行：.venv\\Scripts\\python.exe -m dfauto.app --plan")
        return 2

    from . import gui  # 惰性导入：避免在缺依赖时启动即崩

    quotes: dict[str, Any] | None = None
    market_ready = _spec_exists("dfauto.market.sources") or _spec_exists("dfauto.market")
    if market_ready:
        print("[i] 正在获取行情（只取配方相关物品，可能需要 10~20 秒）…")
        try:
            quotes, source, ts = gui.load_market_sync(cfg, allow_fallback=False)
            print(f"[i] 行情：{source} · {len(quotes)} 条 · "
                  f"{time.strftime('%H:%M:%S', time.localtime(ts))}")
        except Exception as exc:  # noqa: BLE001 - 行情失败不致命，planner 会自己再试
            print(f"[!] 行情获取失败：{exc}")
            print("    将让计划模块自行拉取行情（可能较慢）…")
    else:
        print("[!] 行情模块未就绪，将让计划模块自行拉取行情（可能较慢）…")

    try:
        plan = gui.build_plan_sync(cfg, quotes)
    except Exception as exc:  # noqa: BLE001
        print(f"[x] 生成计划失败：{exc}")
        if isinstance(exc, gui.PlannerUnavailable):
            print("    计划模块完成前，GUI 与自检不受影响；稍后重试即可。")
        return 2

    _print_plan(plan)
    print("\n完成。")
    return 0


# ---------------------------------------------------------------- 版本
def print_version() -> int:
    print(BANNER)
    print(f"  Python   : {platform.python_version()} ({sys.executable})")
    print(f"  平台     : {platform.platform()}")
    print(f"  项目根   : {config_mod.ROOT}")
    print(f"  配置     : {config_mod.CONFIG_FILE}")
    print(f"  数据目录 : {config_mod.DATA}")
    print(f"  运行模式 : {'打包 exe' if getattr(sys, 'frozen', False) else '源码'}")
    return 0


# ---------------------------------------------------------------- GUI
def cmd_gui(cfg: dict[str, Any]) -> int:
    from . import gui

    return gui.main(cfg)


# ---------------------------------------------------------------- main
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m dfauto.app",
        description="DFAuto · 三角洲行动特勤处自动制造（GUI / CLI）",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--gui", action="store_true", help="启动图形界面（默认行为）")
    parser.add_argument("--plan", action="store_true", help="无界面生成制造计划并打印")
    parser.add_argument("--selftest", action="store_true", help="环境自检（管理员/窗口/OCR/tkinter）")
    parser.add_argument("--version", action="store_true", help="显示版本信息后退出")
    parser.add_argument("--config", metavar="PATH", default=None, help="指定 config.yaml 路径")
    return parser


def _install_crash_hooks(log_file) -> None:
    """崩溃取证：原生崩溃写 faulthandler.log，线程未捕获异常写运行日志.

    2026-11-30 02:31 的教训：GUI 进程在「点材料图标」后静默消失，`status.json`
    心跳停在那一刻，`dfauto_runtime.log` 里没有任何 traceback —— 这种（ctypes/
    numpy 访问违例一类的）原生崩溃 Python 层拦不到。开启 faulthandler 后，
    下次同类崩溃会把当时的 C 栈写进 `logs/faulthandler.log`，能直接看出死在哪个
    调用上。不改变任何业务行为。
    """
    try:
        import faulthandler
        path = os.path.join(os.path.dirname(str(log_file)), "faulthandler.log")
        fh = open(path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115 - 进程生命周期内常开
        faulthandler.enable(fh, all_threads=True)
    except Exception:  # noqa: BLE001 - 取证失败不影响启动
        pass
    try:
        import threading

        def _hook(args) -> None:  # noqa: ANN001 - threading.ExceptHookArgs
            logging.getLogger("dfauto.app").error(
                "线程未捕获异常（%s）: %r",
                getattr(args.thread, "name", "?"), args.exc_value,
                exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
        threading.excepthook = _hook
    except Exception:  # noqa: BLE001
        pass


def main(argv: list[str] | None = None) -> int:
    _harden_stdio()
    _disable_quick_edit()
    args = build_parser().parse_args(argv)
    try:
        config_mod.ensure_dirs()
    except Exception as exc:  # noqa: BLE001 - 目录创建失败不应阻止 --version/--selftest
        print(f"[!] 创建数据目录失败：{exc}", file=sys.stderr)
    try:
        cfg = config_mod.load(args.config)
    except Exception as exc:  # noqa: BLE001
        print(f"[x] 读取配置失败：{exc}\n    将使用默认配置继续。", file=sys.stderr)
        cfg = config_mod.load(None)

    # 阶段 6A：运行期日志初始化（文件 + 控制台）；失败不阻止 --version/--selftest
    try:
        from .logging_setup import setup_logging
        log_file = setup_logging()
        logging.getLogger("dfauto.app").info(
            "DFAuto 启动 version=%s python=%s config=%s dry_run=%s",
            __version__, platform.python_version(),
            args.config or config_mod.CONFIG_FILE,
            bool(cfg.get("automation", {}).get("dry_run", True)))
        print(f"[i] 运行日志: {log_file}", flush=True)
        _install_crash_hooks(log_file)
    except Exception as exc:  # noqa: BLE001
        print(f"[!] 日志初始化失败（继续运行）：{type(exc).__name__}: {exc}",
              file=sys.stderr)

    try:
        if args.version:
            return print_version()
        if args.selftest:
            return selftest(cfg)
        if args.plan:
            return cmd_plan(cfg)
        return cmd_gui(cfg)  # --gui 或默认
    except KeyboardInterrupt:
        print("\n[i] 已中断。", file=sys.stderr)
        return 130
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001 - 顶层兜底，给可读错误而非裸 traceback
        print(f"[x] 未处理异常：{type(exc).__name__}: {exc}", file=sys.stderr)
        if os.environ.get("DFAUTO_DEBUG"):
            traceback.print_exc()
        else:
            print("    设置环境变量 DFAUTO_DEBUG=1 可打印完整 traceback。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
