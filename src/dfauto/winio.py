"""Windows 窗口 / 截屏 / 键鼠注入.

设计原则:
  * 只做"前台窗口 + 屏幕截图 + 标准 SendInput", 不注入 DLL、不读游戏内存、不挂钩子。
  * 所有坐标统一为 **物理像素**, 进程启动即设为 Per-Monitor DPI Aware V2,
    避免 150%/200% 缩放下 GetWindowRect 与截图坐标错位。
  * 输入默认带人类化随机化 (轨迹/间隔/抖动), 由调用方控制。

用法:
    win = find_game_window()          # WindowInfo
    win.foreground()
    img = capture_window(win)         # PIL.Image (client 区域)
    win.click(0.5, 0.3)               # 点击 client 区归一化坐标
"""
from __future__ import annotations

import contextlib
import ctypes
import ctypes.wintypes as wt
import math
import random
import time
from dataclasses import dataclass
from typing import Iterator

from PIL import Image, ImageGrab

# ---------------------------------------------------------------- DPI 感知
try:  # Windows 10 1703+
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
except Exception:  # pragma: no cover
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        ctypes.windll.user32.SetProcessDPIAware()

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# ---------------------------------------------------------------- 常量
SW_RESTORE = 9
SW_MAXIMIZE = 3
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000
KEYEVENTF_SCANCODE = 0x0008
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_EXTENDEDKEY = 0x0001
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

# 需要 KEYEVENTF_EXTENDEDKEY 的键。
# 2026-12-02 实机根因：这些小键盘有同名键的「扩展键」如果不带扩展位，
# 系统会按小键盘那个键来解释扫描码 —— VK_DELETE 的扫描码 0x53 就是小键盘
# 的「.」，于是程序每次「Ctrl+A 全选 → Delete 清空」都变成「用 . 替换选中
# 内容」，搜索框里永远多一个前导句点（截图里的「.低级燃料」）。
_EXTENDED_VKS = frozenset({
    0x2D,  # Insert
    0x2E,  # Delete
    0x21, 0x22, 0x23, 0x24,  # PageUp / PageDown / End / Home
    0x25, 0x26, 0x27, 0x28,  # ← ↑ → ↓
    0x2C,  # PrintScreen
    0x6F,  # 小键盘 /
    0x90,  # NumLock
    0xA3, 0xA5,  # Ctrl（右）/ Alt（右）
    0x5B, 0x5C,  # Win 左右
})

# ---------------------------------------------------------------- 结构体
PUL = ctypes.POINTER(ctypes.c_ulong)


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", PUL),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", PUL),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_ulong),
        ("wParamL", ctypes.c_ushort),
        ("wParamH", ctypes.c_ushort),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_ulong), ("u", _INPUTUNION)]


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


@dataclass
class WindowInfo:
    hwnd: int
    pid: int
    exe: str
    title: str

    # -- 几何 ---------------------------------------------------------------
    def rect(self) -> tuple[int, int, int, int]:
        """窗口矩形(含边框标题栏): (left, top, right, bottom) 物理像素."""
        r = RECT()
        if not user32.GetWindowRect(self.hwnd, ctypes.byref(r)):
            raise OSError("GetWindowRect failed")
        return r.left, r.top, r.right, r.bottom

    def client_rect(self) -> tuple[int, int, int, int]:
        """客户区在屏幕上的矩形: (left, top, right, bottom) 物理像素."""
        r = RECT()
        if not user32.GetClientRect(self.hwnd, ctypes.byref(r)):
            raise OSError("GetClientRect failed")
        w, h = r.right - r.left, r.bottom - r.top
        pt = POINT(0, 0)
        user32.ClientToScreen(self.hwnd, ctypes.byref(pt))
        return pt.x, pt.y, pt.x + w, pt.y + h

    def client_size(self) -> tuple[int, int]:
        l, t, r, b = self.client_rect()
        return r - l, b - t

    # -- 状态 ---------------------------------------------------------------
    def is_foreground(self) -> bool:
        return user32.GetForegroundWindow() == self.hwnd

    def is_alive(self) -> bool:
        return bool(user32.IsWindow(self.hwnd))

    def foreground(self) -> bool:
        """尽量把窗口切到前台. 后台进程受 SetForegroundWindow 限制, 用 ALT 技巧绕过."""
        if self.is_foreground():
            return True
        if user32.IsIconic(self.hwnd):
            user32.ShowWindow(self.hwnd, SW_RESTORE)
        # ALT 按下再松开, 让系统认为本进程刚有用户输入, 解除前台锁
        user32.keybd_event(0x12, 0, 0, 0)
        user32.keybd_event(0x12, 0, 2, 0)
        ok = bool(user32.SetForegroundWindow(self.hwnd))
        if not ok:
            # 附加到前台线程输入队列后再试
            fg = user32.GetForegroundWindow()
            t1 = user32.GetWindowThreadProcessId(fg, None)
            t2 = kernel32.GetCurrentThreadId()
            if t1 and t1 != t2:
                user32.AttachThreadInput(t2, t1, True)
                ok = bool(user32.SetForegroundWindow(self.hwnd))
                user32.AttachThreadInput(t2, t1, False)
        time.sleep(0.05)
        return self.is_foreground()

    def maximize(self, flag: bool = True) -> None:
        user32.ShowWindow(self.hwnd, SW_MAXIMIZE if flag else SW_RESTORE)

    def click(self, nx: float, ny: float, jitter: int = 2) -> tuple[int, int]:
        """按客户区归一化坐标点击(0~1). 返回实际物理坐标."""
        cx, cy = self.client_to_screen(nx, ny)
        click_at(cx + random.randint(-jitter, jitter), cy + random.randint(-jitter, jitter))
        return cx, cy

    def client_to_screen(self, nx: float, ny: float) -> tuple[int, int]:
        l, t, r, b = self.client_rect()
        return int(round(l + nx * (r - l))), int(round(t + ny * (b - t)))


# ---------------------------------------------------------------- 枚举窗口
def iter_windows() -> Iterator[WindowInfo]:
    pids: dict[int, str] = {}
    result: list[WindowInfo] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def _cb(hwnd, lparam):  # noqa: ANN001
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value
        if not title:
            return True
        if pid.value not in pids:
            pids[pid.value] = _exe_name(pid.value)
        result.append(WindowInfo(int(hwnd), int(pid.value), pids[pid.value], title))
        return True

    user32.EnumWindows(_cb, 0)
    yield from result


def _exe_name(pid: int) -> str:
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        size = wt.DWORD(1024)
        buf = ctypes.create_unicode_buffer(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(h)


GAME_TITLE = "三角洲行动"
GAME_EXE = "deltaforceclient-win64-shipping.exe"


def find_game_window() -> WindowInfo | None:
    """查找游戏主窗口：必须 exe 名匹配（避免把标题含「三角洲」的其它程序误认成游戏）."""
    cands = [w for w in iter_windows() if GAME_EXE in (w.exe or "").lower()]
    if not cands:
        return None
    for w in cands:
        if w.title == GAME_TITLE:
            return w
    # 多个候选时选客户区最大的
    def _area(w: WindowInfo) -> int:
        try:
            x0, y0, x1, y1 = w.client_rect()
            return max(0, x1 - x0) * max(0, y1 - y0)
        except Exception:  # noqa: BLE001
            return 0
    cands.sort(key=_area, reverse=True)
    return cands[0]


# ---------------------------------------------------------------- 截屏
def virtual_screen() -> tuple[int, int, int, int]:
    x = user32.GetSystemMetrics(76)
    y = user32.GetSystemMetrics(77)
    w = user32.GetSystemMetrics(78)
    h = user32.GetSystemMetrics(79)
    return x, y, w, h


def capture_region(left: int, top: int, right: int, bottom: int) -> Image.Image:
    """对屏幕区域截图 (虚拟屏坐标). ImageGrab 底层 GDI, 对窗口化游戏有效."""
    box = (left, top, right, bottom)
    img = ImageGrab.grab(bbox=box, all_screens=True)
    return img


def capture_window(win: WindowInfo) -> Image.Image:
    return capture_region(*win.client_rect())


def capture_window_np(win: WindowInfo) -> "np.ndarray":  # noqa: F821
    """返回 BGR ndarray（OpenCV 习惯），供 OCR/模板匹配直接用."""
    import numpy as np
    img = capture_region(*win.client_rect())
    return np.asarray(img)[:, :, ::-1].copy()


SWP_NOSIZE = 0x0001
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010


def fit_window_on_screen(win: WindowInfo) -> tuple[int, int, int, int] | None:
    """把窗口平移回屏幕内（不改尺寸）。返回原始窗口矩形，未移动则返回 None.

    为什么需要：游戏窗口若有一截在屏幕外，GDI 截图（PIL/mss）会把屏外部分拍成黑边，
    归一化坐标与点击都会错位。
    """
    l, t, r, b = win.rect()
    vx, vy, vw, vh = virtual_screen()
    dx = dy = 0
    if r > vx + vw:
        dx = (vx + vw) - r - 2
    if l + dx < vx:
        dx = vx - l
    if b > vy + vh:
        dy = (vy + vh) - b - 2
    if t + dy < vy:
        dy = vy - t
    if dx == 0 and dy == 0:
        return None
    ok = user32.SetWindowPos(win.hwnd, 0, l + dx, t + dy, 0, 0,
                             SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)
    time.sleep(0.15)
    return (l, t, r, b) if ok else None


# ---------------------------------------------------------------- 输入
def _send(*inputs: INPUT) -> None:
    n = len(inputs)
    arr = (INPUT * n)(*inputs)
    user32.SendInput(n, arr, ctypes.sizeof(INPUT))


def _mouse_input(dx: int, dy: int, data: int, flags: int) -> INPUT:
    return INPUT(type=INPUT_MOUSE,
                 mi=MOUSEINPUT(dx, dy, data, flags, 0, None))


def _key_input(vk: int, up: bool, scancode: bool = True) -> INPUT:
    if scancode:
        scan = user32.MapVirtualKeyW(vk, 0)
        flags = KEYEVENTF_SCANCODE | (KEYEVENTF_KEYUP if up else 0)
        if int(vk) in _EXTENDED_VKS:
            flags |= KEYEVENTF_EXTENDEDKEY
        return INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(0, scan, flags, 0, None))
    return INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP if up else 0, 0, None))


def _key_input_unicode(ch: str, up: bool = False) -> INPUT:
    flags = KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0)
    return INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(0, ord(ch), flags, 0, None))


def type_unicode(text: str, delay: float = 0.015) -> None:
    """用 KEYEVENTF_UNICODE 逐字符输入（绕过输入法与键盘布局，可打中文）."""
    for ch in text:
        _send(_key_input_unicode(ch))
        time.sleep(delay)
        _send(_key_input_unicode(ch, up=True))
        time.sleep(delay)


def move_to(x: int, y: int) -> None:
    """绝对移动鼠标到屏幕物理像素坐标."""
    vx, vy, vw, vh = virtual_screen()
    ax = int(round((x - vx) * 65535 / max(vw - 1, 1)))
    ay = int(round((y - vy) * 65535 / max(vh - 1, 1)))
    _send(_mouse_input(ax, ay, 0, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE))


def move_human(x: int, y: int, duration: float | None = None) -> None:
    """贝塞尔曲线 + 抖动的人性化移动."""
    pt = POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    sx, sy = pt.x, pt.y
    dist = math.hypot(x - sx, y - sy)
    if duration is None:
        duration = min(0.65, 0.12 + dist / 2200.0)
    steps = max(4, int(duration * 120))
    mx, my = (sx + x) / 2, (sy + y) / 2
    nx, ny = -(y - sy), (x - sx)
    norm = math.hypot(nx, ny) or 1
    bend = random.uniform(-0.18, 0.18) * dist
    cx, cy = mx + nx / norm * bend, my + ny / norm * bend
    for i in range(1, steps + 1):
        t = i / steps
        bx = (1 - t) ** 2 * sx + 2 * (1 - t) * t * cx + t ** 2 * x
        by = (1 - t) ** 2 * sy + 2 * (1 - t) * t * cy + t ** 2 * y
        move_to(int(bx + random.uniform(-0.8, 0.8)), int(by + random.uniform(-0.8, 0.8)))
        time.sleep(duration / steps * random.uniform(0.7, 1.3))


def click_at(x: int, y: int, human: bool = True, button: str = "left") -> None:
    if human:
        move_human(x, y)
        time.sleep(random.uniform(0.04, 0.12))
    else:
        move_to(x, y)
        time.sleep(0.02)
    down, up = {
        "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
        "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
        "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
    }[button]
    _send(_mouse_input(0, 0, 0, down))
    time.sleep(random.uniform(0.035, 0.09))
    _send(_mouse_input(0, 0, 0, up))


def scroll(notches: int = -1) -> None:
    """滚轮: 正数向上."""
    _send(_mouse_input(0, 0, notches * 120, MOUSEEVENTF_WHEEL))


VK: dict[str, int] = {
    "esc": 0x1B, "enter": 0x0D, "space": 0x20, "tab": 0x09, "backspace": 0x08,
    "delete": 0x2E,
    "shift": 0x10, "ctrl": 0x11, "alt": 0x12, "f": 0x46, "e": 0x45, "q": 0x51,
    "b": 0x42, "m": 0x4D, "i": 0x49, "c": 0x43, "h": 0x48, "r": 0x52, "t": 0x54,
    "v": 0x56, "a": 0x41,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "pgup": 0x21, "pgdn": 0x22,
    "1": 0x31, "2": 0x32, "3": 0x33, "4": 0x34, "5": 0x35, "6": 0x36, "7": 0x37,
    "8": 0x38, "9": 0x39, "0": 0x30, "f1": 0x70, "f5": 0x74,
}


def key_tap(vk: int | str, hold: float = 0.03) -> None:
    if isinstance(vk, str):
        vk = VK[vk.lower()]
    _send(_key_input(int(vk), False))
    time.sleep(hold + random.uniform(0, 0.03))
    _send(_key_input(int(vk), True))


def key_down(vk: int | str) -> None:
    if isinstance(vk, str):
        vk = VK[vk.lower()]
    _send(_key_input(int(vk), False))


def key_up(vk: int | str) -> None:
    if isinstance(vk, str):
        vk = VK[vk.lower()]
    _send(_key_input(int(vk), True))


def cursor_pos() -> tuple[int, int]:
    pt = POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def is_foreground(win: "WindowInfo") -> bool:
    """窗口是否已在前台（避免重复 foreground 抢走输入框焦点）。"""
    return user32.GetForegroundWindow() == win.hwnd


# ----------------------------------------------------------------- 剪贴板
_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002


def set_clipboard_text(text: str) -> bool:
    """把文本写入 Windows 剪贴板（支持中文，供游戏内搜索框粘贴）。"""
    kernel32 = ctypes.windll.kernel32
    user32 = ctypes.windll.user32
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p
    for _ in range(5):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.08)
    else:
        return False
    try:
        user32.EmptyClipboard()
        data = text.encode("utf-16-le") + b"\x00\x00"
        h = kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(data))
        if not h:
            return False
        ptr = kernel32.GlobalLock(h)
        if not ptr:
            return False
        ctypes.memmove(ptr, data, len(data))
        kernel32.GlobalUnlock(h)
        if not user32.SetClipboardData(_CF_UNICODETEXT, h):
            return False
        return True
    finally:
        user32.CloseClipboard()


@contextlib.contextmanager
def ime_off(win: "WindowInfo") -> Iterator[None]:
    """临时摘掉窗口的输入法上下文（输入期间不做拼音转换），退出时还原.

    为什么需要：中文输入法在中文态时会把按键先收进「拼音草稿」，游戏输入框
    只认最终字符，草稿被鼠标点击/粘贴打断就会漏字、漏全角标点。搜索框只该
    接收最终文本，所以输入/粘贴这几百毫秒内把 IME 摘掉；退出立刻还原，
    不影响用户在其它窗口打字。
    """
    hwnd = int(getattr(win, "hwnd", 0) or 0)
    ctx = None
    if hwnd:
        try:
            imm32 = ctypes.WinDLL("imm32", use_last_error=True)
            imm32.ImmAssociateContext.restype = ctypes.c_void_p
            imm32.ImmAssociateContext.argtypes = [wt.HWND, ctypes.c_void_p]
            ctx = imm32.ImmAssociateContext(hwnd, None)
        except Exception:  # noqa: BLE001 - 没有 IME 时直接跳过
            ctx = None
    try:
        yield
    finally:
        if hwnd and ctx:
            try:
                imm32 = ctypes.WinDLL("imm32", use_last_error=True)
                imm32.ImmAssociateContext.restype = ctypes.c_void_p
                imm32.ImmAssociateContext.argtypes = [wt.HWND, ctypes.c_void_p]
                imm32.ImmAssociateContext(hwnd, ctx)
            except Exception:  # noqa: BLE001
                pass


def paste() -> None:
    """Ctrl+V（配合 set_clipboard_text 往输入框粘贴文本）。"""
    key_down("ctrl")
    time.sleep(0.03)
    key_tap("v")
    time.sleep(0.03)
    key_up("ctrl")


if __name__ == "__main__":  # 手工自检
    win = find_game_window()
    print("window:", win)
    if win:
        print("rect:", win.rect(), "client:", win.client_rect(), "size:", win.client_size())
        print("foreground:", win.is_foreground())
        print("cursor:", cursor_pos())
