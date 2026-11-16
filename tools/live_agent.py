# -*- coding: utf-8 -*-
"""实机操作代理（需要管理员权限运行）—— 文件总线驱动.

游戏进程是 High integrity，普通(Medium)进程的 SendInput 会被 UIPI 静默丢弃，
所以由本代理以管理员身份执行点击/截图，主控(lead) 通过文件总线下指令：

  _shots/live_bus/commands.jsonl   主控追加 {"id":1,"cmd":"click","args":{"nx":0.1,"ny":0.2,"tag":"x"}}
  _shots/live_bus/results.jsonl    代理执行后追加 {"id":1,"ok":true,"shot":"...","ocr":[...]}

cmd: status / cap / shot / click / clicktext / key / wheel / stop
代理只做"单次动作+截图"，不做任何自动决策。
"""
from __future__ import annotations

import json
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import winio  # noqa: E402
from dfauto.session import GameSession  # noqa: E402
from dfauto.submit_guard import BypassBlocked, guard_bus_action  # noqa: E402

BUS = ROOT / "_shots" / "live_bus"
CMDS = BUS / "commands.jsonl"
RESULTS = BUS / "results.jsonl"
STATE = BUS / "agent_state.json"


def _admin() -> bool:
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def _dump(lines, w, h) -> list[dict]:
    out = []
    for ln in lines:
        x0, y0, x1, y1 = ln.box
        out.append({"text": ln.text, "score": round(float(ln.score), 3),
                    "box": [round(x0 / w, 3), round(y0 / h, 3), round(x1 / w, 3), round(y1 / h, 3)],
                    "center": [round((x0 + x1) / 2 / w, 3), round((y0 + y1) / 2 / h, 3)]})
    return out


def _snap(s: GameSession, tag: str):
    import cv2
    fr = s.shot()
    h, w = fr.img.shape[:2]
    d = BUS / "shots"
    d.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%H%M%S_%f")[:-3]
    p = d / f"{ts}_{tag}.png"
    cv2.imwrite(str(p), fr.img)
    lines = s.read()
    return p, lines, w, h


def execute(s: GameSession, cmd: str, args: dict) -> dict:
    tag = str(args.get("tag") or cmd)
    if cmd not in ("status", "shot", "cap", "screen_cap", "stop", "wait_game"):
        try:
            guard_bus_action(cmd)
        except BypassBlocked as exc:
            return {"ok": False, "blocked": True, "error": "bypass_blocked",
                    "reason": str(exc)}
    if cmd == "status":
        win = winio.find_game_window()
        return {"ok": True, "admin": _admin(), "virtual_screen": winio.virtual_screen(),
                "game": None if win is None else {
                    "hwnd": win.hwnd, "pid": win.pid, "client": win.client_rect(),
                    "client_size": win.client_size(), "foreground": win.is_foreground()},
                "session_dir": str(BUS)}
    if cmd == "shot":
        p, _lines, _w, _h = _snap(s, tag)
        return {"ok": True, "shot": str(p)}
    if cmd == "cap":
        p, lines, w, h = _snap(s, tag)
        return {"ok": True, "shot": str(p), "ocr": _dump(lines, w, h)}
    if cmd == "click":
        s.click_norm(float(args["nx"]), float(args["ny"]), tag=f"live:{tag}")
        time.sleep(float(args.get("wait", 0.9)))
        p, lines, w, h = _snap(s, tag)
        return {"ok": True, "shot": str(p), "ocr": _dump(lines, w, h),
                "clicked": [float(args["nx"]), float(args["ny"])]}
    if cmd == "clicktext":
        ok = s.click_text(str(args["text"]), timeout=float(args.get("timeout", 1.0)))
        time.sleep(float(args.get("wait", 0.9)))
        p, lines, w, h = _snap(s, tag)
        return {"ok": bool(ok), "hit": bool(ok), "shot": str(p), "ocr": _dump(lines, w, h)}
    if cmd == "key":
        s.press(str(args["key"]))
        time.sleep(float(args.get("wait", 0.8)))
        p, lines, w, h = _snap(s, tag)
        return {"ok": True, "shot": str(p), "ocr": _dump(lines, w, h)}
    if cmd == "wheel":
        s.scroll(int(args.get("n", -3)), at=tuple(args["at"]) if args.get("at") else None)
        time.sleep(0.6)
        p, lines, w, h = _snap(s, tag)
        return {"ok": True, "shot": str(p), "ocr": _dump(lines, w, h)}
    if cmd == "stop":
        return {"ok": True, "stop": True}
    if cmd == "screen_cap":
        img = _grab_full()
        out = Path(str(args.get("path") or (BUS / "shots" / "screen.png")))
        out.parent.mkdir(parents=True, exist_ok=True)
        img.save(str(out))
        return {"ok": True, "shot": str(out)}
    if cmd == "screen_click":
        x, y = int(args["x"]), int(args["y"])
        winio.click_at(x, y, human=bool(args.get("human", True)))
        time.sleep(float(args.get("wait", 0.8)))
        res: dict = {"ok": True, "clicked": [x, y]}
        if args.get("cap"):
            img = _grab_full()
            out = BUS / "shots" / str(args["cap"])
            img.save(str(out))
            res["shot"] = str(out)
        return res
    if cmd == "wegame_ensure":
        return _wegame_ensure(wait=float(args.get("wait", 60)))
    if cmd == "wegame_launch":
        return _wegame_launch(max_tries=int(args.get("tries", 6)))
    if cmd == "wait_game":
        return _wait_game(timeout=float(args.get("timeout", 420)))
    if cmd == "kill_proc":
        import subprocess
        names = args.get("names") or ([args["name"]] if args.get("name") else [])
        out = []
        for n in names:
            n = str(n or "").strip()
            if not n:
                continue
            r = subprocess.run(["taskkill", "/F", "/IM", n],
                               capture_output=True, text=True, timeout=30)
            out.append({"name": n, "rc": r.returncode,
                        "msg": (r.stdout + r.stderr).strip()[:200]})
        return {"ok": all(x["rc"] == 0 for x in out) if out else False, "results": out}
    return {"ok": False, "error": f"unknown cmd {cmd}"}


def _grab_full():
    from PIL import ImageGrab
    return ImageGrab.grab(all_screens=True)


def _find_wegame_window():
    cands = []
    for w in winio.iter_windows():
        exe = (w.exe or "").lower()
        if "browser.exe" in exe and w.title == "WeGame" and w.client_size() != (0, 0):
            cands.append(w)
        elif w.title == "WeGame" and "wegame" in exe and w.client_size() != (0, 0):
            cands.append(w)
    return cands[0] if cands else None


def _wegame_ensure(wait: float = 60) -> dict:
    wg = _find_wegame_window()
    if wg is None:
        exe = Path(r"E:\WeGame\wegame.exe")
        if not exe.exists():
            return {"ok": False, "error": "WeGame exe not found at E:\\WeGame\\wegame.exe"}
        import subprocess
        subprocess.Popen([str(exe)], cwd=str(exe.parent))
        deadline = time.time() + wait
        while time.time() < deadline:
            time.sleep(1.0)
            wg = _find_wegame_window()
            if wg is not None:
                break
    if wg is None:
        return {"ok": False, "error": "WeGame window not found after start"}
    winio.user32.ShowWindow(wg.hwnd, 9)
    time.sleep(0.25)
    wg.foreground()
    time.sleep(0.4)
    return {"ok": True, "hwnd": wg.hwnd, "rect": wg.client_rect(),
            "foreground": wg.is_foreground()}


def _ocr_lines(img):
    from dfauto.ocr import Ocr
    global _OCR
    try:
        ocr = _OCR  # type: ignore[name-defined]
    except NameError:
        ocr = Ocr()
        _OCR = ocr  # type: ignore[assignment]
    return ocr.read(__import__("numpy").array(img))


def _find_start_button(img):
    """在 WeGame 截图里找「启动」按钮，返回 (屏幕坐标x, 屏幕坐标y) 或 None."""
    import numpy as np
    w, h = img.size
    for ln in _ocr_lines(img):
        t = (ln.text or "").replace(" ", "")
        if "启动" not in t and "开始游戏" not in t:
            continue
        x0, y0, x1, y1 = ln.box
        if (x1 - x0) < 30:
            continue
        # 只认右下角区域
        if not (y0 > 0.78 * h and x0 > 0.55 * w):
            continue
        return (int((x0 + x1) / 2), int((y0 + y1) / 2)), ln.text
    # 颜色兜底：橙黄按钮
    a = np.array(img.convert("RGB")).astype(int)
    r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    mask = (r > 200) & (g > 140) & (g < 215) & (b < 110)
    ys, xs = np.where(mask)
    if len(xs) > 3000:
        sel = (ys > 0.80 * h) & (xs > 0.55 * w) & (xs < 0.92 * w)
        ys2, xs2 = ys[sel], xs[sel]
        if len(xs2) > 3000:
            return (int(xs2.mean()), int(ys2.mean())), "color:orange"
    return None


def _launch_indicator() -> dict:
    # 游戏进程/窗口出现？
    for w in winio.iter_windows():
        if "DeltaForceClient" in (w.exe or ""):
            return {"game_window": w.hwnd, "game_title": w.title, "rect": w.client_rect()}
    import subprocess
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq DeltaForceClient-Win64-Shipping.exe"],
                             capture_output=True, text=True, timeout=15).stdout
        if "DeltaForceClient" in out:
            return {"game_process": True}
    except Exception:  # noqa: BLE001
        pass
    return {}


def _wegame_launch(max_tries: int = 6) -> dict:
    t0 = time.time()
    tries = 0
    while tries < max_tries:
        tries += 1
        ensure = _wegame_ensure(wait=60)
        if not ensure.get("ok"):
            return {"ok": False, "error": ensure.get("error"), "tries": tries}
        wg = _find_wegame_window()
        if wg is None:
            return {"ok": False, "error": "WeGame window lost", "tries": tries}
        l, t, r, b = wg.client_rect()
        img = _grab_full().crop((l, t, r, b))
        shot = BUS / "shots"
        shot.mkdir(parents=True, exist_ok=True)
        img.save(str(shot / f"wegame_launch_try{tries}.png"))
        hit = _find_start_button(img)
        if hit is None:
            time.sleep(1.5)
            continue
        (bx, by), how = hit
        sx, sy = l + bx, t + by
        # 先点一次激活窗口，再点一次触发
        winio.click_at(sx, sy, human=True)
        time.sleep(0.9)
        winio.click_at(sx, sy, human=False)
        # 立刻看有没有启动迹象（WeGame 隐藏 / 进程出现）
        deadline = time.time() + 6.0
        while time.time() < deadline:
            time.sleep(1.0)
            ind = _launch_indicator()
            if ind:
                return {"ok": True, "clicked": [sx, sy], "how": how, "tries": tries,
                        "elapsed": round(time.time() - t0, 1), "indicator": ind,
                        "shot": str(shot / f"wegame_launch_try{tries}.png")}
            wg2 = _find_wegame_window()
            if wg2 is None or not winio.user32.IsWindowVisible(wg.hwnd):
                # WeGame 窗口隐藏通常表示正在启动
                return {"ok": True, "clicked": [sx, sy], "how": how, "tries": tries,
                        "elapsed": round(time.time() - t0, 1),
                        "indicator": "wegame_hidden",
                        "shot": str(shot / f"wegame_launch_try{tries}.png")}
    return {"ok": False, "error": "launch not observed", "tries": tries,
            "elapsed": round(time.time() - t0, 1)}


def _wait_game(timeout: float = 420) -> dict:
    t0 = time.time()
    while time.time() - t0 < timeout:
        for w in winio.iter_windows():
            if "DeltaForceClient" in (w.exe or ""):
                w.foreground()
                return {"ok": True, "hwnd": w.hwnd, "title": w.title,
                        "rect": w.client_rect(), "elapsed": round(time.time() - t0, 1)}
        time.sleep(3.0)
    return {"ok": False, "error": "game window timeout", "elapsed": round(time.time() - t0, 1)}


def main() -> int:
    BUS.mkdir(parents=True, exist_ok=True)
    for f in (CMDS, RESULTS):
        f.touch(exist_ok=True)
    done: set[int] = set()
    s = GameSession(dry_run=False)
    if not _admin():
        print("[!] 代理不是管理员，无法向 High integrity 游戏注入输入。请用 启动.bat 或 UAC 提权后运行。")
        return 2
    print(f"[live_agent] 管理员 OK · 游戏窗口={winio.find_game_window()} · 总线={BUS}")
    STATE.write_text(json.dumps({"pid": __import__("os").getpid(), "ts": time.time(),
                                 "alive": True}, ensure_ascii=False), encoding="utf-8")
    while True:
        # 已有命令里挑没处理过的
        try:
            lines = CMDS.read_text(encoding="utf-8").splitlines()
        except Exception:  # noqa: BLE001
            lines = []
        for raw in lines:
            if not raw.strip():
                continue
            try:
                req = json.loads(raw)
                rid = int(req["id"])
            except Exception:  # noqa: BLE001
                continue
            if rid in done:
                continue
            done.add(rid)
            cmd = str(req.get("cmd") or "")
            args = req.get("args") or {}
            t0 = time.time()
            try:
                res = execute(s, cmd, args)
            except Exception as exc:  # noqa: BLE001
                res = {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                       "trace": traceback.format_exc(limit=3)}
            res.update({"id": rid, "cmd": cmd, "elapsed": round(time.time() - t0, 2)})
            with open(RESULTS, "a", encoding="utf-8") as f:
                f.write(json.dumps(res, ensure_ascii=False) + "\n")
            if cmd == "stop":
                STATE.write_text(json.dumps({"pid": __import__("os").getpid(), "alive": False},
                                            ensure_ascii=False), encoding="utf-8")
                print("[live_agent] stop")
                return 0
        time.sleep(0.15)


if __name__ == "__main__":
    raise SystemExit(main())
