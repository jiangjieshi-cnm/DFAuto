"""游戏会话：截图、OCR、界面识别、拟人化点击、等待与日志.

所有自动化动作最终都走这里，便于统一风控（干跑 / 限频 / 急停 / 失败截图）。
"""
from __future__ import annotations

import logging
import pathlib
import random
import threading
import time
from dataclasses import dataclass, field

import numpy as np

from . import config as config_mod
from . import ui_map, vision, winio
from .ocr import Ocr, TextLine, parse_duration, parse_int

log = logging.getLogger("dfauto.session")


@dataclass
class Frame:
    img: np.ndarray
    ts: float
    size: tuple[int, int]
    lines: list[TextLine] = field(default_factory=list)
    screen: str = "unknown"
    screen_score: float = 0.0

    def ncenter(self, ln: TextLine) -> tuple[float, float]:
        return ln.ncenter(*self.size)

    def nbox(self, ln: TextLine):
        return ln.nbox(*self.size)


class SessionError(RuntimeError):
    pass


class GameSession:
    """一个游戏窗口上的交互会话."""

    def __init__(self, cfg: dict | None = None, win: winio.WindowInfo | None = None,
                 ocr: Ocr | None = None, dry_run: bool | None = None,
                 log_cb=None) -> None:
        self.cfg = cfg or config_mod.load()
        self.win = win
        if ocr is None:
            # 阶段 2：旧栈仍使用默认配置的 Ocr，但实例改为进程级单例（legacy 路径）
            from dfauto import perception as perception_mod

            ocr = perception_mod.legacy_ocr()
        self.ocr = ocr
        self.dry_run = bool(self.cfg["automation"]["dry_run"]) if dry_run is None else dry_run
        self.log_cb = log_cb
        self.screens = ui_map.load_screens()
        self._frame: Frame | None = None
        self._lock = threading.RLock()
        self._actions: list[float] = []
        self._orig_rect = None
        self.stopped = threading.Event()
        self._stop_hotkey_pressed = False

    # ---------------------------------------------------------------- 基础
    def ensure_window(self) -> bool:
        if self.win and self.win.is_alive():
            return True
        self.win = winio.find_game_window()
        if self.win is None:
            return False
        self._fit_window()
        return True

    def _fit_window(self) -> None:
        """把窗口平移进屏幕，避免截图黑边/点击越界；记录原位置以便退出还原."""
        if not self.cfg["game"].get("fit_window_on_screen", True) or self.win is None:
            return
        try:
            orig = winio.fit_window_on_screen(self.win)
            if orig is not None:
                self._orig_rect = orig
                self._emit(f"游戏窗口部分在屏幕外，已平移进屏幕（原位置 {orig}）", "info")
                return
            vx, vy, vw, vh = winio.virtual_screen()
            l, t, r, b = self.win.rect()
            if r > vx + vw or b > vy + vh:
                self._emit(f"警告：游戏窗口超出屏幕（窗口 {l},{t},{r},{b} / 屏幕 {vw}x{vh}），"
                           f"右侧/下侧截图会是黑边。请把游戏窗口往左上拖动，或改小窗口分辨率。", "warning")
        except Exception:  # noqa: BLE001
            pass

    def restore_window(self) -> None:
        orig = getattr(self, "_orig_rect", None)
        if not orig or self.win is None:
            return
        try:
            l, t, r, b = orig
            winio.user32.SetWindowPos(self.win.hwnd, 0, l, t, 0, 0,
                                      winio.SWP_NOSIZE | winio.SWP_NOZORDER | winio.SWP_NOACTIVATE)
        except Exception:  # noqa: BLE001
            pass
        self._orig_rect = None

    def is_admin(self) -> bool:
        try:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False

    def _emit(self, msg: str, level: str = "info") -> None:
        log.log(getattr(logging, level.upper(), logging.INFO), msg)
        if self.log_cb:
            try:
                self.log_cb(msg, level)
            except Exception:  # noqa: BLE001
                pass

    # ---------------------------------------------------------------- 截图/OCR
    def shot(self) -> Frame:
        if not self.ensure_window():
            raise SessionError("未找到游戏窗口《三角洲行动》")
        assert self.win is not None
        # 截图走屏幕 DC：窗口被遮挡就会拍到别的窗口（实测会拍到聊天窗口并导致 OCR 全错）。
        # 因此每次截图前确保游戏在前台；抢不到就告警（用户需把游戏窗口露出来）。
        if self.cfg["game"].get("force_foreground", True) and not self.win.is_foreground():
            self.win.foreground()
            time.sleep(0.2)
            if not self.win.is_foreground():
                self._emit("警告：游戏窗口不在前台，截图可能拍到其它窗口/被遮挡，"
                           "识别会出错。请把游戏窗口露出来（不要被聊天/浏览器挡住）。", "warning")
        img = winio.capture_window_np(self.win)
        h, w = img.shape[:2]
        self._frame = Frame(img=img, ts=time.time(), size=(w, h))
        return self._frame

    def read(self, force: bool = False, roi=None, scale: float = 1.0) -> list[TextLine]:
        """当前帧 OCR（默认用缓存；force=True 重新截图+识别）.

        ``roi`` 不为空时只做**局部识别**，且不写回整帧缓存：局部文本（例如只是
        一键补齐弹窗里的价格、或制造页按钮区）不能代表整屏，否则 ``classify()``
        会把界面误判成 unknown（此前 ROI 识别会覆盖 ``Frame.lines``）。
        """
        with self._lock:
            if force or self._frame is None or time.time() - self._frame.ts > 1.5:
                self.shot()
            fr = self._frame
            assert fr is not None
            if roi is not None:
                return self.ocr.read(fr.img, roi=roi, scale=scale)
            if not fr.lines or force:
                fr.lines = self.ocr.read(fr.img)
                fr.screen, fr.screen_score = ui_map.classify([ln.text for ln in fr.lines], self.screens)
            return fr.lines

    def invalidate(self) -> None:
        """让 OCR 缓存立即失效：任何一次交互（点击/按键/滚轮）之后画面都可能已变."""
        if self._frame is not None:
            self._frame.ts = 0.0

    def classify(self, force: bool = False) -> str:
        self.read(force=force)
        assert self._frame is not None
        return self._frame.screen

    def screen_name(self) -> str:
        key = self.classify()
        for sc in self.screens:
            if sc.key == key:
                return sc.name
        return "未知界面"

    def texts(self) -> list[str]:
        return [ln.text for ln in self.read()]

    # ---------------------------------------------------------------- 动作
    def _rate_ok(self) -> bool:
        limit = int(self.cfg["automation"]["max_actions_per_minute"])
        now = time.time()
        self._actions = [t for t in self._actions if now - t < 60]
        return len(self._actions) < limit

    def _delay(self) -> None:
        lo, hi = self.cfg["automation"]["action_delay_ms"]
        time.sleep(random.uniform(lo, hi) / 1000.0)

    def click_norm(self, nx: float, ny: float, button: str = "left", tag: str = "",
                   jitter: int | None = None) -> None:
        """点击归一化坐标（相对客户区）.

        ``jitter=None`` 走 config ``automation.click_jitter_px``（默认 2px，模拟人手）；
        传 ``0`` 则**精确点固定点位**。数量滑块必须传 0：出售数量滑条 600 格只占
        约 177px，每格 0.3px，±2px 抖动等于 ±6 格，实测因此停在 579/600 补不齐。
        """
        if self.stopped.is_set():
            raise SessionError("已停止")
        if not self._rate_ok():
            self._emit("动作频率超限，暂停 2s", "warning")
            time.sleep(2.0)
        if not self.ensure_window():
            raise SessionError("窗口丢失")
        x, y = self.win.client_to_screen(nx, ny)
        j = int(self.cfg["automation"].get("click_jitter_px", 2)) if jitter is None else int(jitter)
        if j > 0:
            x += random.randint(-j, j)
            y += random.randint(-j, j)
        self._actions.append(time.time())
        if self.dry_run:
            self._emit(f"[干跑] 点击 ({nx:.3f},{ny:.3f}) -> ({x},{y}) {tag}", "debug")
            return
        self.win.foreground()
        winio.click_at(x, y, human=True, button=button)
        self._emit(f"点击 ({x},{y}) {tag}", "debug")
        self.invalidate()
        self._delay()

    def click_text(self, pattern: str, *, min_score: float = 0.45, timeout: float = 0.0,
                   button: str = "left", offset: tuple[float, float] = (0.0, 0.0)) -> bool:
        """按 OCR 文本点击其中心；timeout>0 时轮询等待出现."""
        deadline = time.time() + timeout
        while True:
            lines = self.read(force=True)
            hit = self.ocr.one(lines, pattern, min_score)
            if hit:
                nx, ny = self._frame.ncenter(hit)  # type: ignore[union-attr]
                self.click_norm(nx + offset[0], ny + offset[1], button=button, tag=f"text={hit.text!r}")
                return True
            if time.time() >= deadline:
                self._emit(f"未找到可点击文本: {pattern}", "warning")
                return False
            time.sleep(0.6)

    def press(self, key: str) -> None:
        if self.dry_run:
            self._emit(f"[干跑] 按键 {key}", "debug")
            return
        if not self.ensure_window():
            raise SessionError("窗口丢失")
        if not winio.is_foreground(self.win):
            self.win.foreground()
        winio.key_tap(key)
        self.invalidate()
        self._delay()

    def scroll(self, notches: int, at: tuple[float, float] | None = None) -> None:
        """滚轮滚动.

        ``at`` 不为空时**先把鼠标移到该归一化坐标再滚**——滚轮事件只作用于
        鼠标所指的控件，滚动画布/详情区不会带动左侧配方列表（实测卡点：
        制造页找配方时鼠标停在屏幕中间，列表永远不滚）。
        """
        if self.dry_run:
            self._emit(f"[干跑] 滚轮 {notches} at={at}", "debug")
            return
        self.win.foreground()
        if at is not None:
            x, y = self.win.client_to_screen(at[0], at[1])
            winio.move_human(x, y)
            time.sleep(0.08)
        winio.scroll(notches)
        self.invalidate()
        time.sleep(random.uniform(0.15, 0.35))

    # ---------------------------------------------------------------- 文本输入
    def key_ascii(self, ch: str) -> None:
        """发送一个 ASCII 数字/字母按键（VK 码即 ASCII 大写码，走 ctypes SendInput）.

        交易行价格输入专用：**只接受 0-9 / A-Z / a-z**，不涉及中文输入法。
        """
        if not isinstance(ch, str) or len(ch) != 1 or not ch.isascii() or not ch.isalnum():
            raise ValueError(f"key_ascii 只支持 ASCII 数字/字母: {ch!r}")
        if self.stopped.is_set():
            raise SessionError("已停止")
        if not self._rate_ok():
            self._emit("动作频率超限，暂停 2s", "warning")
            time.sleep(2.0)
        if not self.ensure_window():
            raise SessionError("窗口丢失")
        vk = ord(ch.upper())      # '0'-'9' -> 0x30-0x39, 'A'-'Z' -> 0x41-0x5A
        self._actions.append(time.time())
        if self.dry_run:
            self._emit(f"[干跑] 按键 {ch!r} (VK=0x{vk:02X})", "debug")
            return
        self.win.foreground()
        winio.key_tap(vk)
        self.invalidate()
        time.sleep(random.uniform(0.05, 0.12))

    def type_ascii(self, text: str) -> bool:
        """逐字符输入 ASCII 数字/字母；返回是否全部输入. 干跑只记录."""
        if not text:
            return False
        bad = [c for c in str(text) if not c.isascii() or not c.isalnum()]
        if bad:
            self._emit(f"拒绝输入非 ASCII 数字/字母: {bad!r}", "warning")
            return False
        if self.dry_run:
            self._emit(f"[干跑] 输入文本 {text!r}", "debug")
            return True
        for ch in str(text):
            self.key_ascii(ch)
        return True

    def paste_text(self, text: str) -> bool:
        """把任意文本（含中文）经剪贴板粘贴到当前焦点输入框.

        交易行搜索框必须支持中文，而 ``type_ascii`` 只能发 ASCII 键码，
        所以中文走「写剪贴板 + Ctrl+V」。
        """
        if not text:
            return False
        if self.stopped.is_set():
            raise SessionError("已停止")
        if not self._rate_ok():
            self._emit("动作频率超限，暂停 2s", "warning")
            time.sleep(2.0)
        if not self.ensure_window():
            raise SessionError("窗口丢失")
        if self.dry_run:
            self._emit(f"[干跑] 粘贴文本 {text!r}", "debug")
            return True
        self._actions.append(time.time())
        self.win.foreground()
        if not winio.set_clipboard_text(str(text)):
            self._emit("写剪贴板失败", "warning")
            return False
        # 粘贴期间摘掉 IME：中文态下 Ctrl+V 可能被输入法截走，粘出半截或脏字符
        with winio.ime_off(self.win):
            winio.paste()
        self.invalidate()
        time.sleep(random.uniform(0.15, 0.30))
        return True

    def type_unicode(self, text: str, delay: float | None = None) -> bool:
        """用 KEYEVENTF_UNICODE 直输文本（中文可用，绕过输入法/键盘布局）.

        ``delay``：每个字符之间的间隔。默认 0.015s 连发很快，但游戏的搜索框
        实测吃不住（2026-11-30 00:56：7 个字只进了头一个「清」），需要时传大一点。
        """
        text = str(text or "")
        if not text:
            return False
        if self.stopped.is_set():
            raise SessionError("已停止")
        if not self._rate_ok():
            self._emit("动作频率超限，暂停 2s", "warning")
            time.sleep(2.0)
        if not self.ensure_window():
            raise SessionError("窗口丢失")
        if self.dry_run:
            self._emit(f"[干跑] 直输文本 {text!r}", "debug")
            return True
        self._actions.append(time.time())
        if not winio.is_foreground(self.win):
            self.win.foreground()
        with winio.ime_off(self.win):
            if delay is None:
                winio.type_unicode(text)
            else:
                winio.type_unicode(text, delay=float(delay))
        self.invalidate()
        time.sleep(random.uniform(0.15, 0.30))
        return True

    def clear_input(self) -> None:
        """清空当前焦点输入框（Ctrl+A → Delete）.

        注意：``Delete`` 必须带 KEYEVENTF_EXTENDEDKEY（winio 已修），否则扫描码
        0x53 会被当成小键盘「.」——那就是搜索框里「.低级燃料」那个句点的来源。
        """
        if self.dry_run:
            self._emit("[干跑] 清空输入框", "debug")
            return
        if not self.ensure_window():
            raise SessionError("窗口丢失")
        self.win.foreground()
        with winio.ime_off(self.win):
            winio.key_down("ctrl")
            time.sleep(0.03)
            winio.key_tap("a")
            time.sleep(0.03)
            winio.key_up("ctrl")
            time.sleep(0.05)
            winio.key_tap("delete")
        self.invalidate()

    def type_text(self, text: str) -> bool:
        """输入文本：ASCII 字母数字走扫描码按键，其余（中文）走 Unicode 直输。

        剪贴板 Ctrl+V 在游戏里不稳定（实测粘不进去），所以中文默认用 Unicode 发送。
        """
        text = str(text or "")
        if not text:
            return False
        if all(c.isascii() and c.isalnum() for c in text):
            return self.type_ascii(text)
        return self.type_unicode(text)

    def wait_for(self, pattern: str, timeout: float = 8.0, interval: float = 0.8,
                 min_score: float = 0.45) -> TextLine | None:
        deadline = time.time() + timeout
        while time.time() < deadline and not self.stopped.is_set():
            hit = self.ocr.one(self.read(force=True), pattern, min_score)
            if hit:
                return hit
            time.sleep(interval)
        return None

    def wait_until_screen(self, key: str, timeout: float = 8.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline and not self.stopped.is_set():
            if self.classify(force=True) == key:
                return True
            time.sleep(0.8)
        return False

    # ---------------------------------------------------------------- 工具
    def screenshot(self, tag: str) -> pathlib.Path | None:
        try:
            img = self._frame.img if self._frame is not None else self.shot().img
            return vision.save_debug(img, tag)
        except Exception:  # noqa: BLE001
            return None

    def price_near(self, text: str, radius: int = 2) -> int | None:
        """在 text 附近（同行右侧/下一行）找金额，返回像素整数."""
        lines = self.read()
        anchor = self.ocr.one(lines, text)
        if not anchor:
            return None
        ax, ay = anchor.center
        best = None
        for ln in lines:
            if ln is anchor:
                continue
            val = parse_int(ln.text)
            if val is None or val < 100:
                continue
            cx, cy = ln.center
            if abs(cy - ay) < 40 and cx > ax - 20:
                dist = abs(cy - ay) + abs(cx - ax) * 0.05
                if best is None or dist < best[0]:
                    best = (dist, val)
        return best[1] if best else None

    def timer_near(self, text: str, radius: int = 4) -> int | None:
        lines = self.read()
        anchor = self.ocr.one(lines, text)
        if not anchor:
            return None
        ax, ay = anchor.center
        for ln in lines:
            if ln is anchor:
                continue
            d = parse_duration(ln.text)
            if d is None or d < 0:
                continue
            cx, cy = ln.center
            if abs(cy - ay) < 60 and abs(cx - ax) < 400:
                return d
        return None

    def close(self) -> None:
        self.stopped.set()
