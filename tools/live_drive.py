# -*- coding: utf-8 -*-
"""实机驾驶台（Live Driver）—— 一次动作一次截图.

用法（每次进程独立、不保留状态，所有状态都落到磁盘 session 目录）：
  python tools/live_drive.py status                      # 环境/窗口/是否管理员
  python tools/live_drive.py cap    [--tag name]         # 截图 + OCR 摘要（不点击）
  python tools/live_drive.py click  NX NY [--tag name]   # 点击归一化坐标 + 截图 + OCR
  python tools/live_drive.py clicktext TEXT [--tag name] # OCR 找文字并点它
  python tools/live_drive.py key    KEY                 # 按键（esc/enter/f12…）+ 截图
  python tools/live_drive.py wheel  N                   # 滚轮 + 截图
  python tools/live_drive.py shot                        # 只截图（不 OCR，快）

截图统一存到 _shots/live_<YYYYmmdd_HHMMSS>/ 下（同一分钟内复用同一目录），
并把每次动作的 {step, action, screenshot, ocr_lines} 追加进该目录的 memory.jsonl。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import winio  # noqa: E402
from dfauto.ocr import Ocr  # noqa: E402
from dfauto.session import GameSession  # noqa: E402
from dfauto.submit_guard import BypassBlocked, guard_bus_action  # noqa: E402
from dfauto.config import CONFIG_FILE  # noqa: E402

SHOTS = ROOT / "_shots"


def _admin() -> bool:
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def _session_dir() -> Path:
    # 同一分钟内复用同一目录（跨分钟自动新建，方便按动作序列分段）
    now = datetime.now()
    stamp = now.strftime("%Y%m%d_%H%M")
    d = SHOTS / f"live_{stamp}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _append_memory(d: Path, rec: dict) -> None:
    with open(d / "memory.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _ocr_dump(lines, w: int, h: int) -> list[dict]:
    out = []
    for ln in lines:
        x0, y0, x1, y1 = ln.box
        out.append({"text": ln.text, "score": round(float(ln.score), 3),
                    "box": [round(x0 / w, 3), round(y0 / h, 3), round(x1 / w, 3), round(y1 / h, 3)],
                    "center": [round((x0 + x1) / 2 / w, 3), round((y0 + y1) / 2 / h, 3)]})
    return out


def cmd_status(s: GameSession) -> int:
    win = winio.find_game_window()
    print(f"管理员权限: {_admin()}")
    print(f"虚拟屏幕: {winio.virtual_screen()}")
    if win is None:
        print("游戏窗口: 未找到（标题 三角洲行动）")
        return 1
    print(f"游戏窗口: hwnd={win.hwnd} pid={win.pid} rect={win.rect} client={win.client_rect()}")
    print(f"客户区尺寸: {win.client_size()}  前台={win.is_foreground()}")
    print(f"会话目录: {_session_dir()}")
    return 0


def _snap(s: GameSession, tag: str) -> tuple[Path, list]:
    d = _session_dir()
    fr = s.shot()
    ts = datetime.now().strftime("%H%M%S")
    p = d / f"{ts}_{tag}.png"
    import cv2
    cv2.imwrite(str(p), fr.img)
    lines = s.read()
    return p, lines


def _record(d: Path, action: str, p: Path, lines, extra: dict | None = None) -> None:
    h, w = cv2_size(p)
    rec = {"ts": datetime.now().strftime("%H:%M:%S"), "action": action,
           "shot": str(p.relative_to(ROOT)), "ocr": _ocr_dump(lines, w, h)}
    if extra:
        rec.update(extra)
    _append_memory(d, rec)


def cv2_size(p: Path) -> tuple[int, int]:
    import cv2
    img = cv2.imread(str(p))
    h, w = img.shape[:2]
    return h, w


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["status", "cap", "shot", "click", "clicktext", "key", "wheel"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--tag", default="")
    ap.add_argument("--no-ocr", action="store_true")
    ns = ap.parse_args(argv)
    s = GameSession()
    s.dry_run = False
    if ns.cmd == "status":
        return cmd_status(s)
    if ns.cmd not in ("cap", "shot"):
        try:
            guard_bus_action(ns.cmd)
        except BypassBlocked as exc:
            print(f"[blocked] 实机动作被安全守卫拒绝: {exc}")
            return 3
    tag = ns.tag or ns.cmd
    if ns.cmd == "shot":
        p, _ = _snap(s, tag)
        print(p)
        return 0
    if ns.cmd == "cap":
        p, lines = _snap(s, tag)
        d = _session_dir()
        _record(d, f"cap:{tag}", p, lines)
        print(f"截图: {p}")
        for ln in lines:
            h, w = cv2_size(p)
            x0, y0, x1, y1 = ln.box
            print(f"  {x0/w:.3f},{y0/h:.3f}  {ln.score:.2f}  {ln.text}")
        return 0
    if ns.cmd == "click":
        nx, ny = float(ns.args[0]), float(ns.args[1])
        s.click_norm(nx, ny, tag=f"live:{tag}")
        time.sleep(0.9)
        p, lines = _snap(s, tag)
        d = _session_dir()
        _record(d, f"click:({nx:.3f},{ny:.3f}):{tag}", p, lines)
        print(f"已点击 ({nx:.3f},{ny:.3f}) 截图: {p}")
        h, w = cv2_size(p)
        for ln in lines[:25]:
            x0, y0, _x1, _y1 = ln.box
            print(f"  {x0/w:.3f},{y0/h:.3f}  {ln.score:.2f}  {ln.text}")
        return 0
    if ns.cmd == "clicktext":
        text = ns.args[0]
        ok = s.click_text(text, timeout=1.0)
        time.sleep(0.9)
        p, lines = _snap(s, tag)
        d = _session_dir()
        _record(d, f"clicktext:{text}:{tag}", p, lines, {"hit": ok})
        print(f"clicktext {text!r} -> {ok} 截图: {p}")
        return 0 if ok else 2
    if ns.cmd == "key":
        key = ns.args[0]
        s.press(key)
        time.sleep(0.9)
        p, lines = _snap(s, f"key_{key}")
        d = _session_dir()
        _record(d, f"key:{key}", p, lines)
        print(f"按键 {key} 截图: {p}")
        return 0
    if ns.cmd == "wheel":
        n = int(ns.args[0])
        s.scroll(n)
        time.sleep(0.6)
        p, lines = _snap(s, f"wheel_{n}")
        d = _session_dir()
        _record(d, f"wheel:{n}", p, lines)
        print(f"滚轮 {n} 截图: {p}")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())


