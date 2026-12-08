# -*- coding: utf-8 -*-
"""F9 同款后端控制器：等价"按 F9 启动"SupervisorRuntime，日志落盘，跑满 --seconds。

与 GUI 按 F9 走的是同一个后端（build_gui_supervisor -> SupervisorRuntime -> drain），
自带 SubmitAuthority 通行证，领取不会被旧入口守卫拦截。区别只在：
  * 全部日志落盘 logs/f9_live_<stamp>.log（GUI 界面日志不落盘，看护会读到空）；
  * 自己计时到 --seconds（SupervisorRuntime.drain 是任务跑完即停，不常驻）；
  * 监听急停标记 data/supervisor/f9_emergency_stop.flag（看护脚本异常时写）；
  * 启动时若标记残留会清除（避免上次急停影响本次）。

不临时改任何规则：live 由 config.live_enabled 决定，respect_daily_windows 不动。
用法：python tools/f9_live_control.py --seconds 3600
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from dfauto import config as config_mod  # noqa: E402
from dfauto.gui_supervisor import build_gui_supervisor  # noqa: E402

LOG_DIR = ROOT / "logs"
AUDIT_DIR = ROOT / "docs" / "audit" / "f9_live_1h"
FLAG_PATH = ROOT / "data" / "supervisor" / "f9_emergency_stop.flag"
LOG_DIR.mkdir(exist_ok=True)
AUDIT_DIR.mkdir(parents=True, exist_ok=True)

stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
logfile = LOG_DIR / f"f9_live_{stamp}.log"
heartbeat = LOG_DIR / f"f9_live_{stamp}.heartbeat"
statefile = LOG_DIR / f"f9_live_{stamp}.state.json"
events: list[str] = []


def log(msg: str, level: str = "info") -> None:
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} [{level}] {msg}"
    events.append(line)
    try:
        with logfile.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:  # noqa: BLE001
        pass
    print(line, flush=True)


def load_plan():
    """从持久化的 data/plan.json 构造 Supervisor 所需 plan（与 GUI build_plan_sync 同款纯 dict）。

    注意：option/slots 必须保留原始 dict，不能包成 SimpleNamespace——
    converter 会对 dataclass 用 asdict，但 SimpleNamespace 不是 dataclass，
    会被原样塞进 task.payload，导致 WAL 写事件时 json.dumps 失败。
    """
    p = json.loads((config_mod.DATA / "plan.json").read_text(encoding="utf-8"))
    return {
        "slots": p.get("slots") or {},
        "windows": p.get("windows") or {},
        "buy_list": p.get("buy_list") or [],
        "sell_list": p.get("sell_list") or [],
        "quotes": p.get("quotes") or {},
        "generated_at": p.get("generated_at", time.time()),
    }


def write_state(status: str, **extra) -> None:
    data = {
        "stamp": stamp, "status": status,
        "updated": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "pid": __import__("os").getpid(),
        "logfile": str(logfile),
        **extra,
    }
    try:
        statefile.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def main() -> int:
    ap = argparse.ArgumentParser(description="F9 同款后端实跑控制器")
    ap.add_argument("--seconds", type=int, default=3600, help="运行时长（默认3600秒=1小时）")
    ap.add_argument("--max-tasks", type=int, default=None, help="最多执行任务数（默认全部）")
    args = ap.parse_args()

    cfg = config_mod.load()
    live = config_mod.live_enabled(cfg)
    log(f"F9 实跑控制器启动：live={live} 时长={args.seconds}s "
        f"respect_daily_windows={(cfg.get('automation') or {}).get('respect_daily_windows')}")

    # 清除上次可能残留的急停标记
    try:
        if FLAG_PATH.exists():
            FLAG_PATH.unlink()
            log("清除残留急停标记", "info")
    except Exception as exc:  # noqa: BLE001
        log(f"清除急停标记失败：{exc!r}", "warn")

    heartbeat.write_text(str(int(time.time())), encoding="utf-8")
    write_state("starting", live=live, seconds=args.seconds)

    # ---- 构建 F9 同款后端（自带 SubmitAuthority 通行证）----
    try:
        plan = load_plan()
        _names = [(fac, [o.get("output", "?") if isinstance(o, dict) else getattr(o, "output", "?")
                         for o in opts]) for fac, opts in (plan["slots"] or {}).items()]
        log(f"plan 任务：{_names}")
        runtime, meta = build_gui_supervisor(
            cfg, plan, log_cb=lambda m, lvl="info": log(m, lvl),
            operator="f9_harness", assist=False)
        mode = meta.get("mode_controller").state.mode.value if meta.get("mode_controller") else "?"
        log(f"F9 后端构建完成：mode={mode} live={live} run_id={meta.get('run_id')} "
            f"store_dir={meta.get('store_dir')}")
    except Exception as exc:  # noqa: BLE001
        import traceback
        log(f"F9 后端构建失败：{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=4)}", "error")
        write_state("build_failed", error=f"{type(exc).__name__}: {exc}")
        return 2

    # ---- 入队并启动（等价 GUI 按 F9）----
    try:
        count = runtime.start()
        log(f"F9 启动：SupervisorRuntime 入队 {count} 个任务"
            f"（{'LIVE 真实提交' if live else 'dry-run'}）", "ok")
        write_state("running", count=count, mode=mode)
        result = runtime.drain(max_tasks=args.max_tasks)
        rdict = result.to_dict()
        log(f"Supervisor 任务执行完毕：{rdict}", "ok")
        write_state("drained", drain=rdict)
    except Exception as exc:  # noqa: BLE001
        import traceback
        log(f"Supervisor 启动/执行异常：{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=4)}",
            "error")
        write_state("run_error", error=f"{type(exc).__name__}: {exc}")
        result = None

    # ---- 保持进程存活到 --seconds，期间心跳 + 响应急停标记 ----
    stop_reason = "drained_early"
    deadline = time.time() + args.seconds
    try:
        while time.time() < deadline:
            heartbeat.write_text(str(int(time.time())), encoding="utf-8")
            if FLAG_PATH.exists():
                stop_reason = "emergency_flag"
                log("检测到急停标记，停止", "warn")
                break
            time.sleep(2)
        else:
            stop_reason = "timeout"
    except KeyboardInterrupt:
        stop_reason = "keyboard"
    log(f"控制器停止：reason={stop_reason}", "info")

    # 干净停止 runtime（manual 会 mark_clean，避免留下 dirty_shutdown 锁）
    try:
        if getattr(runtime, "is_running", False):
            runtime.stop(reason="manual", clean=True)
    except Exception:  # noqa: BLE001
        pass
    try:
        runtime.close()
    except Exception:  # noqa: BLE001
        pass
    write_state("done", stop_reason=stop_reason)
    heartbeat.write_text(str(int(time.time())), encoding="utf-8")

    # ---- 报告（F9/Supervisor 口径）----
    def count(sub: str) -> int:
        return sum(1 for e in events if sub in e)

    stats = {
        "run_id": meta.get("run_id"), "mode": mode, "live": live,
        "task_count": 0,  # 下方从 state 文件回填
        "领取相关日志行数": count("领取"),
        "制造相关日志行数": count("制造"),
        "上架/出售日志行数": count("上架") + count("出售"),
        "SubmitAuthority拒绝行数": count("未配置 SubmitAuthority") + count("拒绝"),
        "异常/失败行数": count("异常") + count("失败") + count("[error]"),
        "停止原因": stop_reason,
        "drain": rdict if result is not None else None,
    }
    task_count_local = 0
    try:
        task_count_local = int(json.loads(statefile.read_text(encoding="utf-8")).get("count", 0))
    except Exception:  # noqa: BLE001
        pass
    stats["task_count"] = task_count_local
    status_txt = "成功领取、领取被拦" if stats["SubmitAuthority拒绝行数"] else "未见 SubmitAuthority 拒绝"
    summary = [
        "# F9 同款后端 1 小时实机验证报告",
        "",
        f"- 生成时间：{datetime.now():%Y-%m-%d %H:%M:%S}",
        f"- 运行时长：{args.seconds}s；停止原因：{stop_reason}",
        f"- 真实模式 live={live}；Supervisor mode={mode}；"
        f"respect_daily_windows={(cfg.get('automation') or {}).get('respect_daily_windows')}（未改）",
        f"- run_id：{meta.get('run_id')}；入队任务数：{task_count_local}",
        "",
        "## 报告口径",
        "- 本次走 **F9 → build_gui_supervisor → SupervisorRuntime.drain**，"
        "与 GUI 按 F9 同一后端、自带 SubmitAuthority 通行证；"
        "不是脚本直驱旧入口 AutomationRunner 的完整主循环，结论不混用。",
        "",
        "## 关键结论",
        f"- 领取相关日志行数：{stats['领取相关日志行数']}",
        f"- 制造相关日志行数：{stats['制造相关日志行数']}",
        f"- 上架/出售日志行数：{stats['上架/出售日志行数']}",
        f"- SubmitAuthority 拒绝行数：{stats['SubmitAuthority拒绝行数']}（{status_txt}）",
        f"- 异常/失败行数：{stats['异常/失败行数']}",
        f"- drain 结果：`{json.dumps(stats['drain'], ensure_ascii=False) if stats['drain'] else '无'}`",
        "",
        "## 完整运行轨迹（log_cb 全量）",
        "```text",
        *events,
        "```",
    ]
    report = AUDIT_DIR / f"f9_live_report_{stamp}.md"
    try:
        report.write_text("\n".join(summary), encoding="utf-8")
        log(f"报告已写入 {report}", "ok")
    except Exception as exc:  # noqa: BLE001
        log(f"写报告失败：{exc!r}", "error")

    # 最终统计落盘（供看护/会话唤醒读取）
    try:
        (AUDIT_DIR / f"f9_live_stats_{stamp}.json").write_text(
            json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    log(f"实验结束，统计：{json.dumps(stats, ensure_ascii=False)}", "info")
    return 0


if __name__ == "__main__":
    sys.exit(main())
