# -*- coding: utf-8 -*-
"""看护进程：拉起 custom_loop，按心跳判死并重启，**带预算**.

为什么要在主进程外面：主进程被 OCR 原生段错误打死时（2026-11-22 13:10 真实发生过
一次 SIGSEGV），它自己没法重启自己；一个只做"看心跳 + 拉进程"的笨外壳才活得下来。

判死口径（避免误杀）：

* 子进程已经退出 → 按退出码处理
* 子进程还在，但 ``data/loop/status.json`` 的心跳超过 ``--stall`` 秒没更新 → 判卡死
  （心跳由主进程的独立线程每 10 秒写，正常执行时也在写）

**不重启**的情况（宁可停一晚，也不乱点）：

* 退出码 3：主进程明确说"需要人工"（对账 hold / 提交结果不明 / 验证码 / 维护）
* 退出码 0：正常结束（跑到时限或按 F12）
* 预算用完：1 小时 3 次、1 天 10 次
* 重启后 10 分钟内又死在同一阶段（status.phase 相同）

用法::

    python tools/dfauto_guard.py                     # 常驻看护
    python tools/dfauto_guard.py --once -- --once --rehearse   # 只跑一次子进程
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.duty import LoopStore, _atomic_write, _read, pid_alive  # noqa: E402

LOOP = ROOT / "tools" / "custom_loop.py"
RESTART = ROOT / "data" / "loop" / "restart.json"
GUARD_PID = ROOT / "data" / "loop" / "guard.pid"


def log(msg: str) -> None:
    print(f"{datetime.now():%H:%M:%S} [guard] {msg}", flush=True)


def _events() -> list[float]:
    d = _read(RESTART, {})
    raw = d.get("events") if isinstance(d, dict) else None
    return [float(x) for x in (raw or [])]


def budget_check(per_hour: int, per_day: int) -> tuple[bool, str]:
    now = time.time()
    ev = [t for t in _events() if now - t <= 86400]
    h = len([t for t in ev if now - t <= 3600])
    d = len(ev)
    if h >= per_hour:
        return False, f"1 小时内已重启 {h} 次（上限 {per_hour}）"
    if d >= per_day:
        return False, f"24 小时内已重启 {d} 次（上限 {per_day}）"
    return True, f"预算内（1h {h}/{per_hour}，24h {d}/{per_day}）"


def budget_record() -> None:
    now = time.time()
    ev = [t for t in _events() if now - t <= 86400] + [now]
    _atomic_write(RESTART, {"events": ev})


def claim_guard_slot() -> bool:
    """同一时间只跑一个 guard（防止手滑开两个，各自拉一个 loop）."""
    try:
        pid = int(GUARD_PID.read_text(encoding="utf-8").strip() or 0)
    except (OSError, ValueError):
        pid = 0
    if pid and pid != os.getpid() and pid_alive(pid):
        log(f"已有一个看护进程在运行（pid={pid}），退出")
        return False
    GUARD_PID.parent.mkdir(parents=True, exist_ok=True)
    GUARD_PID.write_text(str(os.getpid()), encoding="utf-8")
    return True


def release_guard_slot() -> None:
    try:
        if GUARD_PID.read_text(encoding="utf-8").strip() == str(os.getpid()):
            GUARD_PID.unlink()
    except OSError:
        pass


def spawn(extra: list[str]) -> subprocess.Popen:
    cmd = [sys.executable, str(LOOP)] + extra
    log(f"启动子进程：{' '.join(cmd)}")
    return subprocess.Popen(cmd, cwd=str(ROOT), env={**os.environ, "PYTHONPATH": "src"})


def kill(p: subprocess.Popen) -> None:
    try:
        p.terminate()
        try:
            p.wait(timeout=8)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(timeout=5)
    except Exception:  # noqa: BLE001
        pass


def main() -> int:
    ap = argparse.ArgumentParser(description="DFAuto 看护进程")
    ap.add_argument("--stall", type=float, default=180.0, help="心跳停多久判卡死（秒）")
    ap.add_argument("--per-hour", type=int, default=3)
    ap.add_argument("--per-day", type=int, default=10)
    ap.add_argument("--max-minutes", type=float, default=0, help="看护总时长（0=不限）")
    ap.add_argument("--once", action="store_true", help="只跑一次子进程，不重启")
    ap.add_argument("child_args", nargs="*", help="透传给 custom_loop 的参数（放 -- 之后）")
    args = ap.parse_args()

    if not claim_guard_slot():
        return 1
    store = LoopStore()
    deadline = time.time() + args.max_minutes * 60 if args.max_minutes > 0 else float("inf")
    child: subprocess.Popen | None = None
    last_phase = ""
    last_start = 0.0
    code = 0
    try:
        while time.time() < deadline:
            ok, why = budget_check(args.per_hour, args.per_day)
            log(f"启动前检查：{why}")
            child = spawn(list(args.child_args))
            last_start = time.time()
            while True:
                time.sleep(5.0)
                if child.poll() is not None:
                    rc = child.returncode
                    break
                st = store.load_status()
                beat = float(st.updated_at or 0)
                silent = time.time() - beat if beat else 0.0
                if silent > args.stall:
                    log(f"心跳停了 {silent:.0f}s（>{args.stall:.0f}s），判卡死，杀掉重启")
                    kill(child)
                    rc = -99
                    break
                if time.time() > deadline:
                    log("看护时长到，停止")
                    kill(child)
                    rc = 0
                    break

            st = store.load_status()
            phase = str(st.phase or "")
            log(f"子进程结束 rc={rc} 阶段={phase} 干净退出={st.clean}")

            if args.once:
                code = 0 if rc == 0 else 1
                break
            if rc == 0:
                log("子进程正常结束，看护退出")
                break
            if rc == 3:
                log("子进程要求人工处理（对账 hold / 结果不明 / 验证码 / 维护），"
                    "不重启，保留现场")
                code = 3
                break
            ok, why = budget_check(args.per_hour, args.per_day)
            if not ok:
                log(f"重启预算已用尽：{why}；不再重启，保留现场")
                code = 4
                break
            # 同一阶段 10 分钟内连续死 → 不再重启（防止无限循环烧钱）
            if phase and phase == last_phase and time.time() - last_start < 600:
                log(f"10 分钟内在同一阶段 {phase} 再次崩溃，判为真实故障，停止")
                code = 5
                break
            last_phase = phase
            budget_record()
            log(f"准备重启（{budget_check(args.per_hour, args.per_day)[1]}）")
            time.sleep(30.0)
    except KeyboardInterrupt:
        log("收到 Ctrl+C，停止子进程")
        if child is not None:
            kill(child)
        code = 0
    finally:
        if child is not None and child.poll() is None:
            kill(child)
        release_guard_slot()
        log(f"看护退出 code={code}")
    return code


if __name__ == "__main__":
    sys.exit(main())
