"""管理员权限检测 / 自提权启动.

游戏《三角洲行动》通常以 High 完整性级别运行，本工具只有以管理员（High）
运行才能向其发送 SendInput 键鼠。注：**只提权自己，不碰游戏进程**。

用法::

    from dfauto import elevate
    if not elevate.is_admin():
        elevate.relaunch_elevated(["--gui"])   # 弹出 UAC，新进程启动，旧进程退出

    # 命令行模式：非管理员直接退出（GUI 模式不要用，GUI 只提示）
    elevate.require_admin_or_exit()
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from typing import Sequence

__all__ = [
    "is_admin",
    "relaunch_elevated",
    "require_admin_or_exit",
    "admin_hint",
]

SW_SHOWNORMAL = 1
_ERROR_ELEVATION_CANCELLED = 1223  # ERROR_CANCELLED


def is_admin() -> bool:
    """当前进程是否以管理员权限运行（失败时保守返回 False）。"""
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001 - 非 Windows / 受限环境
        return False


def _params_for(args: Sequence[str] | None) -> str:
    """把参数列表拼成 ShellExecuteW 的 lpParameters 字符串（正确处理空格/引号）。"""
    if args is None:
        argv = list(sys.argv[1:])
    else:
        argv = [str(a) for a in args]
    return subprocess.list2cmdline(argv) if argv else ""


def relaunch_elevated(args: Sequence[str] | None = None) -> bool:
    """用 ``ShellExecuteW(None, "runas", sys.executable, ...)`` 重新启动自己.

    Args:
        args: 新进程参数；``None`` 表示沿用当前 ``sys.argv[1:]``。

    Returns:
        True  —— 已成功拉起提权进程（调用方应尽快退出自己）；
        False —— 用户拒绝 UAC、被策略拦截或调用失败（可用 ``ctypes.get_last_error`` 诊断）。
    """
    exe = sys.executable
    if not exe:
        return False
    params = _params_for(args)
    cwd = os.getcwd()
    shell32 = ctypes.windll.shell32
    shell32.ShellExecuteW.restype = ctypes.c_void_p
    shell32.ShellExecuteW.argtypes = [
        ctypes.c_void_p,  # hwnd
        ctypes.c_wchar_p,  # lpOperation
        ctypes.c_wchar_p,  # lpFile
        ctypes.c_wchar_p,  # lpParameters
        ctypes.c_wchar_p,  # lpDirectory
        ctypes.c_int,      # nShowCmd
    ]
    try:
        ret = shell32.ShellExecuteW(None, "runas", exe, params, cwd, SW_SHOWNORMAL)
    except Exception:  # noqa: BLE001
        return False
    code = int(ret or 0)
    # ShellExecuteW 返回值 > 32 表示成功；<=32 是错误码（含 5=拒绝访问）
    return code > 32


def admin_hint() -> str:
    """给 GUI / 命令行用的中文提示。"""
    return (
        "当前不是管理员：游戏若以管理员运行，键鼠输入会被 UIPI 拦截。"
        "请点击“以管理员重启”或右键 启动.bat → 以管理员身份运行。"
    )


def require_admin_or_exit(args: Sequence[str] | None = None) -> None:
    """无管理权限时尝试自提权重启；提权失败则打印原因并退出（命令行模式用）。

    GUI 模式不要调用本函数——GUI 只在顶部提示并提供“以管理员重启”按钮。
    """
    if is_admin():
        return
    print("[!] " + admin_hint(), file=sys.stderr)
    if relaunch_elevated(args):
        print("[i] 已请求管理员权限，新窗口正在启动，本进程退出。", file=sys.stderr)
        raise SystemExit(0)
    err = ctypes.get_last_error() if hasattr(ctypes, "get_last_error") else 0
    if err == _ERROR_ELEVATION_CANCELLED:
        print("[x] 用户取消了 UAC 提权，退出。", file=sys.stderr)
    else:
        print(f"[x] 提权失败（错误码 {err}），退出。请手动以管理员身份运行。", file=sys.stderr)
    raise SystemExit(3)


if __name__ == "__main__":  # 手工自检
    print("is_admin:", is_admin())
    print("hint:", admin_hint())
    if "--relaunch" in sys.argv:
        print("relaunch_elevated:", relaunch_elevated(["--selftest"]))
