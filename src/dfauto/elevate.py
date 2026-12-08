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
from pathlib import Path
from typing import Sequence

__all__ = [
    "is_admin",
    "integrity_level",
    "integrity_name",
    "relaunch_elevated",
    "relaunch_gui",
    "require_admin_or_exit",
    "admin_hint",
]

SW_SHOWNORMAL = 1
_ERROR_ELEVATION_CANCELLED = 1223  # ERROR_CANCELLED

_TOKEN_QUERY = 0x0008
_TOKEN_INTEGRITY_LEVEL = 25
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_INTEGRITY_NAMES = {
    0x0000: "Untrusted",
    0x1000: "Low",
    0x2000: "Medium",
    0x2100: "Medium+",
    0x3000: "High",
    0x4000: "System",
    0x5000: "Protected",
}


def is_admin() -> bool:
    """当前进程是否以管理员权限运行（失败时保守返回 False）。"""
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001 - 非 Windows / 受限环境
        return False


def integrity_level(pid: int | None = None) -> int | None:
    """读进程令牌的完整性级别（0x2000=Medium、0x3000=High）；失败返回 None.

    ``pid`` 为 None 表示自己。**为什么不用 IsUserAnAdmin 判据**：UIPI 拦不拦输入
    只取决于「两边令牌的完整性级别谁高」，而 IsUserAnAdmin 在部分受限令牌下会误判。
    """
    if os.name != "nt":
        return None
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        adv = ctypes.WinDLL("advapi32", use_last_error=True)
    except Exception:  # noqa: BLE001
        return None
    handle = None
    opened = False
    try:
        if pid in (None, 0):
            k32.GetCurrentProcess.restype = ctypes.c_void_p
            handle = k32.GetCurrentProcess()
        else:
            k32.OpenProcess.restype = ctypes.c_void_p
            handle = k32.OpenProcess(
                _PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            opened = True
            if not handle:
                return None
        tok = ctypes.c_void_p()
        if not adv.OpenProcessToken(
                ctypes.c_void_p(handle), _TOKEN_QUERY, ctypes.byref(tok)):
            return None
        try:
            size = ctypes.c_ulong(0)
            adv.GetTokenInformation(
                tok, _TOKEN_INTEGRITY_LEVEL, None, 0, ctypes.byref(size))
            buf = ctypes.create_string_buffer(size.value or 64)
            if not adv.GetTokenInformation(
                    tok, _TOKEN_INTEGRITY_LEVEL, buf, size, ctypes.byref(size)):
                return None
            sid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
            count = ctypes.cast(sid, ctypes.POINTER(ctypes.c_ubyte))[1]
            last = ctypes.cast(sid + 8 + (count - 1) * 4,
                              ctypes.POINTER(ctypes.c_ulong))[0]
            return int(last)
        finally:
            k32.CloseHandle(tok)
    except Exception:  # noqa: BLE001
        return None
    finally:
        if opened and handle:
            k32.CloseHandle(ctypes.c_void_p(handle))


def integrity_name(pid: int | None = None) -> str:
    """完整性级别的可读名（日志/界面用）；读不到返回 ``unknown``。"""
    lv = integrity_level(pid)
    if lv is None:
        return "unknown"
    return _INTEGRITY_NAMES.get(lv, hex(lv))


def _launch_prefix() -> list[str]:
    """自己是怎么被启动的：脚本入口就补上脚本路径，否则交给解释器原样启动.

    2026-12-02：``relaunch_elevated`` 原来只传 ``sys.argv[1:]``，把 ``sys.argv[0]``
    丢了 —— 用 Python 脚本启动时，新进程会变成**一个空白的交互式解释器**（GUI 的
    「以管理员重启」就是这样静默失效的）。
    """
    if getattr(sys, "frozen", False):
        return []                      # 打包成 exe：exe 自己就是入口
    argv0 = sys.argv[0] if sys.argv else ""
    if argv0:
        try:
            p = Path(argv0)
            if p.suffix.lower() in {".py", ".pyw"} and p.is_file():
                return [str(p.resolve())]
        except OSError:
            pass
    return []


def _params_for(args: Sequence[str] | None, prefix: Sequence[str] = ()) -> str:
    """把参数列表拼成 ShellExecuteW 的 lpParameters 字符串（正确处理空格/引号）.

    ``prefix`` 是放在最前面的入口（脚本路径），默认为空——保持本函数是纯函数，
    入口推断交给 ``relaunch_elevated``，免得测试里 ``_params_for([])`` 不再是空串。
    """
    if args is None:
        argv = list(sys.argv[1:])
    else:
        argv = [str(a) for a in args]
    argv = [str(a) for a in prefix] + argv
    return subprocess.list2cmdline(argv) if argv else ""


def relaunch_elevated(
    args: Sequence[str] | None = None,
    *,
    exe: str | None = None,
    prefix: Sequence[str] | None = None,
) -> bool:
    """用 ``ShellExecuteW(None, "runas", exe, ...)`` 重新启动自己.

    Args:
        args: 新进程参数；``None`` 表示沿用当前 ``sys.argv[1:]``。
        exe: 解释器/可执行文件；默认 ``sys.executable``。
        prefix: 放在参数最前面的入口（脚本路径）；``None`` 表示自动推断。

    Returns:
        True  —— 已成功拉起提权进程（调用方应尽快退出自己）；
        False —— 用户拒绝 UAC、被策略拦截或调用失败（可用 ``ctypes.get_last_error`` 诊断）。
    """
    exe = exe or sys.executable
    if not exe:
        return False
    pre = _launch_prefix() if prefix is None else [str(a) for a in prefix]
    params = _params_for(args, pre)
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


def relaunch_gui() -> bool:
    """以管理员重启 GUI：统一走 ``_run_app.pyw``（它自己会补 sys.path 与 cwd）.

    直接 ``python -m dfauto.app`` 在提权进程里会丢 ``PYTHONPATH=src``，
    直接跑 ``app.py`` 又会让 ``import dfauto`` 失败 —— 所以只认这个启动器。
    """
    root = Path(__file__).resolve().parents[2]
    launcher = root / "_run_app.pyw"
    if launcher.is_file():
        return relaunch_elevated([], exe=sys.executable, prefix=[str(launcher)])
    return relaunch_elevated([])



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
    print("integrity:", integrity_name(), hex(integrity_level() or 0))
    print("hint:", admin_hint())
    if "--relaunch" in sys.argv:
        print("relaunch_elevated:", relaunch_elevated(["--selftest"]))
