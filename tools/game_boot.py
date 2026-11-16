# -*- coding: utf-8 -*-
"""DFAuto P0·启动模块 —— 检测 WeGame → 打开界面 → 点「启动」→（可选）进特勤处。

架构（本机实测结论）：
  * 本 harness 的普通权限进程 **发送键鼠无效**（SendInput 连光标都不动），
    所以所有点击都委托给 UAC 提权的常驻代理 `tools/live_agent.py`（通过文件总线）；
  * 本脚本（普通权限）负责：进程/窗口检测、截图、OCR 找按钮、决定点哪里、驱动流程。

用法：
  python tools/game_boot.py --until wegame    # 只保证 WeGame 界面打开
  python tools/game_boot.py --until game      # 打开 WeGame 并点击「启动」（默认目标）
  python tools/game_boot.py --until specops   # 再走完：烽火地带 → 大厅 → 特勤处
  python tools/game_boot.py --check           # 只打印检测结果（不改动任何东西）

输出：
  * 控制台逐步日志（带耗时）
  * _shots/boot_<HHMMSS>/boot_log.json + 各阶段截图
"""
from __future__ import annotations

import argparse
import ctypes
import json
import subprocess
import sys
import time
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

import live_cli  # noqa: E402
from dfauto import winio  # noqa: E402

SHOTS = ROOT / "_shots"
WEGAME_EXE = Path(r"E:\WeGame\wegame.exe")

u = winio.user32
k32 = winio.kernel32
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


# ---------------------------------------------------------------- 窗口/进程工具
def _exe_of(pid: int) -> str:
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return Path(buf.value).name
        return ""
    finally:
        k32.CloseHandle(h)


def enum_windows() -> list[dict]:
    rows: list[dict] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _lparam):  # noqa: ANN001
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        length = u.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 2)
        u.GetWindowTextW(hwnd, buf, length + 2)
        cls = ctypes.create_unicode_buffer(256)
        u.GetClassNameW(hwnd, cls, 256)
        r = wintypes.RECT()
        u.GetWindowRect(hwnd, ctypes.byref(r))
        rows.append({
            "hwnd": int(hwnd), "pid": int(pid.value), "exe": _exe_of(pid.value),
            "title": buf.value, "cls": cls.value,
            "visible": bool(u.IsWindowVisible(hwnd)),
            "min": bool(u.IsIconic(hwnd)),
            "rect": (r.left, r.top, r.right, r.bottom),
            "size": (r.right - r.left, r.bottom - r.top),
        })
        return True

    u.EnumWindows(cb, 0)
    return rows


def proc_running(exe_name: str) -> bool:
    try:
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {exe_name}"],
                             capture_output=True, text=True, timeout=20).stdout
        return exe_name.lower() in out.lower()
    except Exception:  # noqa: BLE001
        return False


def find_wegame_visible(rows: list[dict] | None = None) -> dict | None:
    """返回最可能的 WeGame 主窗口：优先面积大的（主界面），登录小窗/启动器 splash 次之。"""
    rows = rows if rows is not None else enum_windows()
    cands = []
    for r in rows:
        exe = (r["exe"] or "").lower()
        if not r["visible"] or r["size"][0] < 200 or r["size"][1] < 150:
            continue
        is_browser_wegame = "browser.exe" in exe and r["title"].strip() == "WeGame"
        is_wegame_titled = exe.endswith("wegame.exe") and r["title"].strip().lower() in ("wegame", "wegame 3.0")
        is_any_wegame = r["title"].strip() == "WeGame" and "wegame" in exe
        if is_browser_wegame or is_wegame_titled or is_any_wegame:
            cands.append(r)
    if not cands:
        return None
    cands.sort(key=lambda r: r["size"][0] * r["size"][1], reverse=True)
    return cands[0]


def find_wegame_hidden(rows: list[dict] | None = None) -> list[dict]:
    rows = rows if rows is not None else enum_windows()
    out = []
    for r in rows:
        exe = (r["exe"] or "").lower()
        blob = f'{r["title"]} {r["cls"]}'.lower()
        if "wegame" in exe or (r["title"].strip() in ("WeGame", "Wegame")) or ("ceftopwindow" in blob):
            if r["size"][0] > 200 and r["size"][1] > 150:
                out.append(r)
    return out


def bring_to_front(hwnd: int) -> bool:
    u.ShowWindow(hwnd, 9)          # SW_RESTORE
    time.sleep(0.2)
    u.ShowWindow(hwnd, 5)          # SW_SHOW
    time.sleep(0.2)
    u.SetForegroundWindow(hwnd)
    time.sleep(0.4)
    return u.GetForegroundWindow() == hwnd


# ---------------------------------------------------------------- OCR / 截图
_ocr = None


def ocr_lines(img):
    global _ocr
    if _ocr is None:
        from dfauto.ocr import Ocr
        _ocr = Ocr()
    import numpy as np
    return _ocr.read(np.array(img))


def grab_region(l: int, t: int, r: int, b: int):
    from PIL import ImageGrab
    return ImageGrab.grab(bbox=(l, t, r, b), all_screens=True)


def grab_full():
    from PIL import ImageGrab
    return ImageGrab.grab(all_screens=True)


# ---------------------------------------------------------------- 启动流程
class Boot:
    def __init__(self, until: str = "game", timeout: float = 480.0, dry: bool = False) -> None:
        self.until = until
        self.timeout = timeout
        self.dry = dry
        stamp = datetime.now().strftime("%H%M%S")
        self.dir = SHOTS / f"boot_{stamp}"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.log: list[dict] = []
        self.t0 = time.time()

    # -- 日志
    def step(self, name: str, ok: bool, detail=None, shot: Path | None = None) -> bool:
        rec = {"step": name, "ok": bool(ok), "t": round(time.time() - self.t0, 1)}
        if detail is not None:
            rec["detail"] = detail
        if shot is not None:
            rec["shot"] = str(shot)
        self.log.append(rec)
        print(f"[{round(time.time() - self.t0, 1):6.1f}s] {'OK  ' if ok else 'FAIL'} {name}"
              + (f"  {json.dumps(detail, ensure_ascii=False)[:240]}" if detail else ""))
        return bool(ok)

    def save_shot(self, tag: str, img=None) -> Path:
        p = self.dir / f"{tag}.png"
        (img if img is not None else grab_full()).save(str(p))
        return p

    def agent(self, cmd: str, args: dict | None = None, timeout: float = 120.0) -> dict:
        if self.dry:
            print(f"  [dry] {cmd} {args}")
            return {"ok": True, "dry": True}
        return live_cli.send(cmd, args or {}, timeout=timeout)

    # -- 1) 检测（WeGame + 游戏 运行状态 + 窗口是否顶置）
    def detect(self) -> dict:
        rows = enum_windows()
        vis = find_wegame_visible(rows)
        hid = find_wegame_hidden(rows)
        gwin = winio.find_game_window()
        game_window = None
        if gwin is not None:
            try:
                rect = gwin.client_rect()
                size = gwin.client_size()
            except Exception:  # noqa: BLE001
                rect, size = None, None
            game_window = {"hwnd": gwin.hwnd, "pid": gwin.pid, "title": gwin.title,
                           "rect": rect, "size": size,
                           "foreground": gwin.is_foreground()}
        info = {
            "wegame_process": proc_running("wegame.exe"),
            "browser_process": proc_running("browser.exe"),
            "visible_window": None if vis is None else {
                "hwnd": vis["hwnd"], "title": vis["title"], "rect": vis["rect"]},
            "hidden_candidates": [{"hwnd": h["hwnd"], "title": h["title"], "cls": h["cls"],
                                   "visible": h["visible"]} for h in hid][:8],
            "game_process": proc_running("DeltaForceClient-Win64-Shipping.exe"),
            "game_window": game_window,
        }
        self.step("检测 WeGame / 游戏 运行状态", True, info)
        return info

    def ensure_game_foreground(self, tries: int = 4) -> bool:
        """把游戏窗口顶置到前台（最小化先恢复）；返回是否已在前台."""
        for i in range(tries):
            gwin = winio.find_game_window()
            if gwin is None:
                self.step("顶置游戏窗口", False, {"error": "未找到游戏窗口"})
                return False
            if gwin.is_foreground():
                self.step("游戏窗口已在前台", True,
                          {"hwnd": gwin.hwnd, "size": gwin.client_size(), "tries": i})
                return True
            ok = bring_to_front(gwin.hwnd)
            time.sleep(0.8)
            gwin2 = winio.find_game_window()
            if gwin2 is not None and gwin2.is_foreground():
                self.step("已顶置游戏窗口", True,
                          {"hwnd": gwin2.hwnd, "size": gwin2.client_size(), "tries": i + 1})
                return True
            self.step(f"顶置尝试 {i + 1}/{tries}", bool(ok), {"hwnd": gwin.hwnd})
        return False

    # -- 2) 打开 WeGame 界面（含冷启动登录页 / 启动器 splash 处理）
    def open_wegame(self) -> bool:
        info = self.detect()
        vis = find_wegame_visible()
        if vis is not None:
            ok = bring_to_front(vis["hwnd"])
            self.step("WeGame 界面已在前台", ok, {"hwnd": vis["hwnd"]})
        else:
            # 进程在但窗口隐藏/托盘：先尝试唤醒候选窗口
            rows = enum_windows()
            woke = False
            for h in find_wegame_hidden(rows):
                print(f"  尝试唤醒隐藏窗口 hwnd={h['hwnd']} title={h['title']!r} cls={h['cls']}")
                bring_to_front(h["hwnd"])
                time.sleep(0.8)
                if find_wegame_visible():
                    woke = True
                    break
            if woke:
                self.step("WeGame 界面已打开（唤醒隐藏窗口）", True)
            else:
                # 启动 WeGame 主程序（requireAdministrator → 必须由提权代理启动）
                if not WEGAME_EXE.exists():
                    return self.step("启动 WeGame", False, {"error": f"找不到 {WEGAME_EXE}"})
                print(f"  由提权代理启动 WeGame: {WEGAME_EXE}")
                r = self.agent("wegame_ensure", {"wait": 150}, timeout=320)
                if not r.get("ok"):
                    if self.game_present():
                        return self.step("WeGame 启动未完成，但检测到游戏已在启动（跳过）", True,
                                         {"agent_error": r.get("error")})
                    return self.step("启动 WeGame", False,
                                     {"error": r.get("error"), "agent_result": r})
                self.step("WeGame 进程已启动", True, {"hwnd": r.get("hwnd")})
        # 等 WeGame 主界面就绪（可能先出 ACE 检测 splash / 登录页 / 商店首页）
        ok = self.wait_wegame_ready(timeout=180)
        shot = self.save_shot("wegame_ready")
        return self.step("WeGame 主界面就绪", ok, shot=shot)

    def _win_ocr(self, win):
        l, t, r, b = win["rect"]
        img = grab_region(l, t, r, b)
        return img, ocr_lines(img)

    def wait_wegame_ready(self, timeout: float = 180) -> bool:
        """处理：ACE 检测 splash → 登录页（点快捷安全登录）→ 主界面。"""
        deadline = time.time() + timeout
        logins = 0
        while time.time() < deadline:
            vis = find_wegame_visible()
            if vis is None:
                time.sleep(2.0)
                continue
            l, t, r, b = vis["rect"]
            img, lines = self._win_ocr(vis)
            texts = [(ln.text or "") for ln in lines]
            blob = "".join(texts)
            # 登录页：点「快速安全登录」/「快捷登录」
            login_hit = None
            for ln in lines:
                tx = (ln.text or "").replace(" ", "")
                if any(k in tx for k in ("快速安全登录", "快捷登录", "安全登录")):
                    x0, y0, x1, y1 = ln.box
                    login_hit = (l + (x0 + x1) // 2, t + (y0 + y1) // 2, tx)
                    break
            if login_hit:
                sx, sy, tx = login_hit
                print(f"  检测到登录页，点击 {tx!r} @({sx},{sy})")
                self.agent("screen_click", {"x": sx, "y": sy, "wait": 1.0})
                self.agent("screen_click", {"x": sx, "y": sy, "wait": 2.0})
                logins += 1
                self.save_shot(f"wegame_login_{logins}")
                time.sleep(3.0)
                continue
            # ACE 检测 splash
            if "ACE" in blob and "检测" in blob and "启动" not in blob:
                time.sleep(3.0)
                continue
            # 主界面标志：商店/我的游戏/三角洲行动/启动
            if any(k in blob for k in ("我的游戏", "商店", "三角洲行动", "启动")):
                return True
            time.sleep(2.5)
        return False

    # -- 3) 在 WeGame 里点「启动」（必要时先进入「三角洲行动」游戏页）
    def find_start_button(self, img):
        """返回 {"kind": start|launching|nav, "point": (x,y), "text": str} 或 None."""
        w, h = img.size
        lines = ocr_lines(img)
        start_hit = None
        nav_hit = None
        for ln in lines:
            t = (ln.text or "").replace(" ", "")
            x0, y0, x1, y1 = ln.box
            cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
            if "正在启动" in t or "启动中" in t:
                return {"kind": "launching", "point": (cx, cy), "text": t}
            if ("启动" in t or "开始游戏" in t) and y0 > 0.70 * h and x0 > 0.45 * w:
                start_hit = {"kind": "start", "point": (cx, cy), "text": t}
                continue
            if "三角洲行动" in t and x0 < 0.30 * w and not nav_hit:
                nav_hit = {"kind": "nav", "point": (cx, cy), "text": t}
        return start_hit or nav_hit

    def click_start(self) -> bool:
        """在 WeGame 界面找到「启动」并点击，直到观察到游戏进程/窗口。"""
        deadline = time.time() + 240
        tries = 0
        while time.time() < deadline and tries < 10:
            vis = find_wegame_visible()
            if vis is None:
                if self.wait_game_window(10):
                    return self.step("点击「启动」成功（WeGame 已隐藏）", True, {"tries": tries})
                time.sleep(2.0)
                continue
            l, t, r, b = vis["rect"]
            img = grab_region(l, t, r, b)
            shot = self.save_shot(f"wegame_page_try{tries}", img)
            hit = self.find_start_button(img)
            if hit is None:
                # 可能是加载中的页面，等一会再看
                time.sleep(2.5)
                tries += 1
                continue
            kind, (cx, cy), text = hit["kind"], hit["point"], hit["text"]
            sx, sy = l + cx, t + cy
            print(f"  命中[{kind}]: {text!r} 窗口内({cx},{cy}) 屏幕({sx},{sy})")
            if kind == "nav":
                # 进入「三角洲行动」游戏页，不消耗启动尝试次数
                self.agent("screen_click", {"x": sx, "y": sy, "wait": 0.8})
                self.agent("screen_click", {"x": sx, "y": sy, "wait": 2.0})
                time.sleep(2.5)
                continue
            if kind == "launching":
                if self.wait_game_window(40):
                    return self.step("游戏正在启动（按钮为「正在启动」）", True,
                                     {"at": [sx, sy], "text": text}, shot=shot)
                tries += 1
                continue
            if self.dry:
                return self.step("点击「启动」(dry)", True, {"at": [sx, sy]})
            # 两次点击：第一次激活窗口，第二次触发
            r1 = self.agent("screen_click", {"x": sx, "y": sy, "wait": 0.9})
            r2 = self.agent("screen_click", {"x": sx, "y": sy, "wait": 1.0})
            if not (r1.get("ok") and r2.get("ok")):
                return self.step("点击「启动」失败（agent 异常）", False, {"r1": r1, "r2": r2})
            if self.wait_game_window(35):
                return self.step("点击「启动」成功（游戏进程已出现）", True,
                                 {"at": [sx, sy], "text": text, "tries": tries}, shot=shot)
            tries += 1
        return self.step("点击「启动」未观察到游戏启动", False, {"tries": tries})

    def wait_game_window(self, timeout: float) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            for w in winio.iter_windows():
                if "DeltaForceClient" in (w.exe or ""):
                    return True
            time.sleep(1.5)
        return False

    # -- 4) 游戏内：等窗口 → 烽火地带 → 大厅 → 特勤处
    def wait_game(self) -> bool:
        r = self.agent("wait_game", {"timeout": self.timeout}, timeout=self.timeout + 120)
        return self.step("游戏窗口出现", bool(r.get("ok")),
                         {k: r.get(k) for k in ("hwnd", "rect", "elapsed", "error")})

    def to_specops(self) -> bool:
        # 等「烽火地带」模式页
        ok, blob = self.wait_ocr(["前往游玩", "烽火地带"], self.timeout, "boot_mode_page")
        if not self.step("加载到「烽火地带」界面", ok, {"ocr_tail": blob[-80:]}):
            return False
        self.agent("click", {"nx": 0.11, "ny": 0.845, "tag": "boot_click_play", "wait": 2.0})
        # 关弹窗 + 进大厅
        deadline = time.time() + 90
        popups = 0
        while time.time() < deadline:
            r = self.agent("cap", {"tag": "boot_lobby_probe"})
            blob = "".join(str(x.get("text") or "") for x in (r.get("ocr") or []))
            if any(k in blob for k in ("捆绑包", "前往获取", "领取", "公告", "活动")):
                self.agent("key", {"key": "esc", "tag": f"boot_popup_esc_{popups}"})
                popups += 1
                time.sleep(1.5)
                continue
            if "开始游戏" in blob or "特勤处" in blob:
                break
            time.sleep(2.0)
        self.step("处理活动弹窗/进入大厅", True, {"popups_closed": popups})
        # 顶栏不在（3D 大厅）→ TAB
        r = self.agent("cap", {"tag": "boot_lobby_check"})
        blob = "".join(str(x.get("text") or "") for x in (r.get("ocr") or []))
        if "特勤处" not in blob:
            self.agent("key", {"key": "tab", "tag": "boot_tab"})
            r = self.agent("cap", {"tag": "boot_after_tab"})
            blob = "".join(str(x.get("text") or "") for x in (r.get("ocr") or []))
        if not self.step("顶栏菜单出现（TAB）", "特勤处" in blob, {"ocr_tail": blob[-60:]}):
            return False
        self.agent("click", {"nx": 0.439, "ny": 0.051, "tag": "boot_click_specops", "wait": 2.0})
        ok, blob = self.wait_ocr(["升级制造", "技术中心", "制药台"], 40, "boot_specops")
        return self.step("到达特勤处总览", ok, {"ocr_tail": blob[-80:]})

    def wait_ocr(self, needles: list[str], timeout: float, tag: str,
                 interval: float = 4.0) -> tuple[bool, str]:
        deadline = time.time() + timeout
        last = ""
        while time.time() < deadline:
            r = self.agent("cap", {"tag": tag})
            last = "".join(str(x.get("text") or "") for x in (r.get("ocr") or []))
            if any(n in last for n in needles):
                return True, last
            time.sleep(interval)
        return False, last

    # -- 状态判断
    def game_present(self) -> bool:
        if proc_running("DeltaForceClient-Win64-Shipping.exe"):
            return True
        for w in winio.iter_windows():
            if "DeltaForceClient" in (w.exe or ""):
                return True
        return False

    # -- 主流程
    def run(self) -> int:
        print(f"=== DFAuto P0 启动模块 · until={self.until} · 证据目录 {self.dir} ===")
        if not self.agent("status").get("ok"):
            self.step("提权代理不可用", False, {"hint": "先启动 tools/live_agent.py（UAC 提权）"})
            self.save()
            return 1
        self.step("提权代理在线", True, {"admin": self.agent("status").get("admin")})
        # 游戏已在运行/启动中：跳过 WeGame 环节（WeGame 此时通常是隐藏状态）
        if self.game_present():
            self.step("检测到游戏已在运行/启动中，跳过 WeGame 启动", True)
            self.ensure_game_foreground()
            if self.until in ("wegame", "game"):
                self.save()
                return 0
            if not self.wait_game():
                self.save()
                return 1
            if not self.to_specops():
                self.save()
                return 1
            self.save()
            print(f"启动成功（已到特勤处），总耗时 {round(time.time() - self.t0,1)}s")
            return 0
        if not self.open_wegame():
            self.save()
            return 1
        if self.until == "wegame":
            self.save()
            return 0
        # WeGame 启动过程中可能已经把游戏拉起来（WeGame 随游戏启动而隐藏）
        if not self.game_present() and not self.click_start():
            self.save()
            return 1
        if self.until == "game":
            self.save()
            print(f"已完成「打开 WeGame + 点击启动」，总耗时 {round(time.time() - self.t0,1)}s")
            return 0
        if not self.wait_game():
            self.save()
            return 1
        if not self.to_specops():
            self.save()
            return 1
        self.save()
        print(f"启动成功（已到特勤处），总耗时 {round(time.time() - self.t0,1)}s")
        return 0

    def save(self) -> Path:
        p = self.dir / "boot_log.json"
        p.write_text(json.dumps({"started": self.t0, "until": self.until, "steps": self.log},
                                ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"日志: {p}")
        return p


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--until", choices=["wegame", "game", "specops"], default="game")
    ap.add_argument("--timeout", type=float, default=480.0)
    ap.add_argument("--check", action="store_true", help="只检测并打印 WeGame/游戏状态")
    ns = ap.parse_args(argv)
    if ns.check:
        b = Boot(until="wegame", timeout=ns.timeout, dry=True)
        info = b.detect()
        gw = info.get("game_window")
        print("\n==== P0 状态摘要 ====")
        print(f"  WeGame 进程   : {info['wegame_process']}")
        print(f"  WeGame 可见窗 : {info['visible_window']}")
        print(f"  游戏进程      : {info['game_process']}")
        print(f"  游戏窗口      : {gw}")
        if gw:
            print(f"  是否前台      : {gw['foreground']}")
        b.save()
        return 0
    return Boot(until=ns.until, timeout=ns.timeout).run()


if __name__ == "__main__":
    raise SystemExit(main())
