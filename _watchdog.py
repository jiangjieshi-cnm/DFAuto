# -*- coding: utf-8 -*-
"""静默死亡看护：心跳停了就重启 GUI + 常驻循环，带预算与安全闸.

为什么需要它：2026-11-30 02:31、2026-12-01 00:37 两次「进程凭空消失」——
`status.json` 心跳停、`dfauto_runtime.log` 无 traceback、`faulthandler.log` 空、
Windows 事件日志无崩溃记录、机器没睡也没重启。这种死法 Python 自己救不了自己，
只能靠外面一个只做「读心跳 + 拉进程」的笨外壳。

判活口径（三条同时成立才算活）：
  * `status.json` 里的 pid 进程还在
  * 心跳 `updated_at` 距今 < --stall 秒（程序有独立线程每 10s 刷一次）
  * 没有 `clean=True` 的主动停止记录（用户点了停止就不该被拉起来）

不做的事（宁可停着也不乱点）：
  * 游戏窗口不在 → 不重启（没法登录，硬拉只会卡在启动器）
  * 预算用完（默认 1 小时 4 次、1 天 12 次）→ 停手并写日志
  * 用户主动停止（stop_reason 非空且 clean）→ 直接退出

用法::

    python _watchdog.py --detach      # 后台常驻（推荐）
    python _watchdog.py               # 前台常驻，Ctrl+C 结束
    python _watchdog.py --once        # 只体检一次，不重启
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from dfauto.duty import LoopStore, _atomic_write, _read, pid_alive  # noqa: E402

LOG = ROOT / "logs" / "watchdog.log"
BUDGET = ROOT / "data" / "loop" / "watchdog.json"
RESTART = ROOT / "_restart_gui.py"
GAME_KEY = "三角洲"


def log(msg: str) -> None:
    line = f"{time.strftime('%m-%d %H:%M:%S')} {msg}"
    print(line, flush=True)
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:  # noqa: BLE001 - 日志失败不影响看护
        pass


def game_present() -> bool:
    """游戏窗口在不在（不在就别拉起，登录这步看护做不了）."""
    try:
        from dfauto import winio

        return any(GAME_KEY in (w.title or "") for w in winio.iter_windows())
    except Exception:  # noqa: BLE001
        return False


# --------------------------------------------------------------------------- 预算
def _load_budget() -> list[float]:
    d = _read(BUDGET, {}) or {}
    raw = d.get("attempts") or []
    now = time.time()
    keep = []
    for t in raw:
        try:
            if now - float(t) < 86400:
                keep.append(float(t))
        except Exception:  # noqa: BLE001
            continue
    return keep


def _save_budget(attempts: list[float]) -> None:
    try:
        BUDGET.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(BUDGET, {"attempts": attempts, "updated_at": time.time()})
    except Exception:  # noqa: BLE001
        pass


def budget_ok(attempts: list[float], per_hour: int, per_day: int) -> tuple[bool, str]:
    now = time.time()
    hour = [t for t in attempts if now - t < 3600]
    if len(hour) >= per_hour:
        return False, f"1 小时内已重启 {len(hour)} 次，达到上限 {per_hour}"
    if len(attempts) >= per_day:
        return False, f"24 小时内已重启 {len(attempts)} 次，达到上限 {per_day}"
    return True, ""


# --------------------------------------------------------------------------- 重启
def _detach_exe() -> str:
    """后台进程用 pythonw（GUI 子系统）：不产生黑色控制台窗口.

    2026-12-01 实测：`.venv/Scripts/python.exe` 是转发壳，会把 miniconda 的
    python 当子进程拉起，子进程拿不到 DETACHED 标记 → Windows 分配新控制台窗口，
    压在游戏上导致 OCR 全乱。pythonw 不产生任何控制台窗口。
    """
    pw = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    py = ROOT / ".venv" / "Scripts" / "python.exe"
    if pw.exists():
        return str(pw)
    return str(py) if py.exists() else sys.executable


def relaunch(timeout: float = 330.0) -> bool:
    """跑 _restart_gui.py --go：关旧进程 → 起 GUI → 点常驻循环 → 处理确认框.

    `_restart_gui.py` 也用 pythonw 起（否则它自己的控制台窗口会盖住游戏），
    输出改写到文件再读，不依赖管道（pythonw 的 stdout 在部分环境不可靠）。
    """
    exe = _detach_exe()
    out_path = ROOT / "logs" / "_restart_out.log"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    log("开始重启：执行 _restart_gui.py --go")
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("w", encoding="utf-8") as fh:
            p = subprocess.run(  # noqa: S603 - 固定脚本，无外部输入
                [exe, str(RESTART), "--go"], cwd=str(ROOT), env=env,
                stdout=fh, stderr=subprocess.STDOUT, timeout=timeout,
                creationflags=0x08000000 if os.name == "nt" else 0)  # CREATE_NO_WINDOW
        tail = ""
        try:
            tail = out_path.read_text(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
        for ln in tail.strip().splitlines()[-8:]:
            log(f"  restart| {ln.strip()}")
        if p.returncode != 0:
            log(f"重启脚本退出码 {p.returncode}")
            return False
        if "running: True" not in tail:
            log("重启脚本没报 running: True，按失败处理")
            return False
        return True
    except subprocess.TimeoutExpired:
        log("重启脚本超时（GUI 可能卡在确认框）")
        return False
    except Exception as exc:  # noqa: BLE001
        log(f"重启异常：{exc!r}")
        return False


# --------------------------------------------------------------------------- 体检
# 「用户主动停 / 正常收尾」的白名单：命中这些就不重启；
# 其余（hold / error / 空）都按掉线处理，交回预算去拉起来。
_USER_STOP_REASONS = ("f12", "user", "manual", "done", "deadline")


def check(store: LoopStore, stall: float) -> tuple[str, str]:
    """返回 (状态, 说明)：alive / stopped / dead / stalled."""
    st = store.load_status()
    pid = int(getattr(st, "pid", 0) or 0)
    clean = bool(getattr(st, "clean", False))
    reason = str(getattr(st, "stop_reason", "") or "")
    beat = float(getattr(st, "updated_at", 0) or 0)
    age = time.time() - beat if beat else 1e9
    phase = str(getattr(st, "phase", "") or "")

    # 只有「用户主动停」和「正常收尾」才不重启。`hold` / `error` 是程序自己停摆
    # （对账遇到结果不明的提交就 end("hold") 并写 clean=True），旧逻辑把它当成
    # 「用户主动停止」直接退出 —— 2026-12-02 05:00 就是这样整夜没人跑。
    if clean and reason:
        if reason.strip().lower() in _USER_STOP_REASONS:
            return "stopped", f"主动停止（{reason}），不重启"
        return "dead", f"程序自己停摆（{reason}），按掉线处理"
    if not pid_alive(pid):
        return "dead", f"进程 {pid} 已不在；心跳停在 {age / 60:.1f} 分钟前（phase={phase}）"
    if age > stall:
        return "stalled", f"进程 {pid} 在但心跳 {age / 60:.1f} 分钟没动（phase={phase}）"
    return "alive", f"pid {pid} 正常（phase={phase}，心跳 {age:.0f}s 前）"


def main() -> int:
    # 2026-12-02：看护必须是管理员。它起的 GUI 继承它的令牌，Medium 看护重启出来的
    # GUI 也是 Medium → 配置 require_admin=true 时 Automation.start() 直接拒绝启动，
    # 表现就是「看着被拉起来了，循环却没跑」。所以先自检，必要时 runas 提权重启自己。
    if "--elevated" not in sys.argv:
        try:
            from dfauto import elevate
        except Exception:  # noqa: BLE001 - 提权模块坏了不影响主流程
            elevate = None  # type: ignore[assignment]
        if elevate is not None:
            if not elevate.is_admin():
                log(f"非管理员（{elevate.integrity_name()}），请求提权重启看护")
                if elevate.relaunch_elevated(["--elevated", *sys.argv[1:]]):
                    log("已拉起管理员看护，本进程退出")
                    return 0
                log("提权被取消/失败，继续以受限权限运行（重启出的 GUI 会被 require_admin 拒绝）")
            else:
                log(f"看护已提权（{elevate.integrity_name()}）")

    ap = argparse.ArgumentParser(description="DFAuto 静默死亡看护")
    ap.add_argument("--interval", type=float, default=60.0, help="体检间隔秒")
    ap.add_argument("--stall", type=float, default=420.0, help="心跳多久不动算卡死")
    ap.add_argument("--cooldown", type=float, default=300.0, help="重启后先等多久再体检")
    ap.add_argument("--max-per-hour", type=int, default=4)
    ap.add_argument("--max-per-day", type=int, default=12)
    ap.add_argument("--once", action="store_true", help="只体检一次，不重启")
    ap.add_argument("--detach", action="store_true", help="后台常驻（脱离本控制台）")
    ap.add_argument("--dry", action="store_true", help="演练：只打印，不重启")
    args = ap.parse_args()

    if args.detach:
        exe = _detach_exe()
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT / "src")
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        flags = 0x00000008 | 0x00000200 if os.name == "nt" else 0
        p = subprocess.Popen(  # noqa: S603 - 固定脚本，无外部输入
            [exe, str(Path(__file__).resolve()),
             "--interval", str(args.interval), "--stall", str(args.stall),
             "--cooldown", str(args.cooldown), "--max-per-hour", str(args.max_per_hour),
             "--max-per-day", str(args.max_per_day)],
            cwd=str(ROOT), env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            close_fds=True, creationflags=flags)
        print(f"看护已在后台启动 pid={p.pid}（日志 logs/watchdog.log）", flush=True)
        return 0

    store = LoopStore()
    log(f"看护启动：间隔 {args.interval:.0f}s 判死 {args.stall:.0f}s "
        f"预算 {args.max_per_hour}/时 {args.max_per_day}/天"
        f"{'（演练模式）' if args.dry else ''}")

    while True:
        state, why = check(store, args.stall)
        log(f"体检：{state} — {why}")
        if state == "stopped":
            log("用户已主动停止，看护退出")
            return 0
        if state == "alive":
            if args.once:
                return 0
            time.sleep(args.interval)
            continue

        # 进程没了/卡死了 → 准备重启
        if not game_present():
            log("游戏窗口不在，无法自恢复；继续等（不硬拉）")
            if args.once:
                return 2
            time.sleep(args.interval)
            continue

        attempts = _load_budget()
        ok, limited = budget_ok(attempts, args.max_per_hour, args.max_per_day)
        if not ok:
            log(f"停止重启：{limited}")
            if args.once:
                return 3
            time.sleep(args.interval)
            continue

        if args.dry or args.once:
            log("（未实际重启）")
            return 1

        attempts.append(time.time())
        _save_budget(attempts)
        started = relaunch()
        if started:
            log("重启完成，进入冷却")
        else:
            log("重启失败，冷却后再试")
        time.sleep(max(60.0, args.cooldown))


if __name__ == "__main__":
    sys.exit(main())
