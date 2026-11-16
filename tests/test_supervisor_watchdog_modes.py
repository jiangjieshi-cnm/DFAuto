"""阶段 5C 测试：Watchdog/停止/dump/模式（离线，fake health probe）。"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.supervisor import (  # noqa: E402
    CallableHealthProbe, EventJournal, EventType, EvidenceDumper, HealthSnapshot,
    ModeController, ModeError, StopController, SupervisorMode, Watchdog,
    WatchdogAction, WatchdogMonitor, WatchdogThresholds, WatchdogVerdict,
)

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        PASS.append(name)
    else:
        FAIL.append(f"{name} :: {detail}")


def snap(**kw) -> HealthSnapshot:
    base = dict(now=1000.0, executor_heartbeat_at=999.0, agent_last_seen_at=999.0,
                journal_last_write_at=999.0, disk_free_mb=4096)
    base.update(kw)
    return HealthSnapshot(**base)


def test_watchdog_actions() -> None:
    w = Watchdog(WatchdogThresholds())
    check("健康快照 → OK", w.evaluate(snap()).action is WatchdogAction.OK)
    check("人工急停 → HALT_SAFETY",
          w.evaluate(snap(manual_stop=True)).action is WatchdogAction.HALT_SAFETY)
    check("Safety 停止 → HALT_SAFETY",
          w.evaluate(snap(safety_stopped=True)).reason_code == "safety_stopped")
    check("窗口丢失（超宽限）→ HALT_SAFETY",
          w.evaluate(snap(window_alive=False, task_started_at=990.0)).reason_code
          == "window_lost")
    check("窗口丢失（宽限内）不停止",
          w.evaluate(snap(window_alive=False, task_started_at=999.5)).action
          is WatchdogAction.OK)
    check("Agent 失联 → HALT_SAFETY",
          w.evaluate(snap(agent_last_seen_at=980.0)).reason_code == "agent_silent")
    check("journal 停滞 → HALT_SAFETY",
          w.evaluate(snap(journal_last_write_at=990.0)).reason_code == "journal_stall")
    check("磁盘不足 → HALT_SAFETY",
          w.evaluate(snap(disk_free_mb=10)).reason_code == "disk_low")
    check("UNKNOWN 提交 → HALT_HUMAN",
          w.evaluate(snap(unknown_operations=1)).action is WatchdogAction.HALT_HUMAN)
    check("连续失败 → HALT_HUMAN",
          w.evaluate(snap(consecutive_failures=3)).reason_code == "consecutive_failures")
    check("未知页面 → HALT_HUMAN",
          w.evaluate(snap(unknown_screens=3)).reason_code == "unknown_screen")
    check("任务超时 → HALT_HUMAN",
          w.evaluate(snap(task_started_at=600.0, task_id="t1")).reason_code
          == "task_timeout")
    check("提交标记超时 → HALT_HUMAN",
          w.evaluate(snap(submit_marker_age_s=99.0)).reason_code == "submit_marker_timeout")
    check("验证超时 → HALT_HUMAN",
          w.evaluate(snap(verify_age_s=99.0)).reason_code == "verify_timeout")
    check("心跳超时 → HALT_HUMAN",
          w.evaluate(snap(executor_heartbeat_at=900.0)).reason_code == "executor_heartbeat")
    check("安全异常优先于人工异常",
          w.evaluate(snap(manual_stop=True, consecutive_failures=9)).action
          is WatchdogAction.HALT_SAFETY)
    t = WatchdogThresholds(task_timeout_s=10.0)
    check("阈值可配置", Watchdog(t).evaluate(snap(task_started_at=980.0, task_id="t"))
          .reason_code == "task_timeout")


def test_stop_controller_and_dump() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        journal = EventJournal(Path(tmp) / "events.jsonl", run_id="run_wd")
        dumper = EvidenceDumper(Path(tmp) / "dumps")
        stamp = {"now": 1000.0, "manual_stop": False}
        probe = CallableHealthProbe(lambda: snap(now=stamp["now"],
                                                 manual_stop=stamp["manual_stop"]))
        sc = StopController(Watchdog(), probe, dumper, journal=journal)
        check("正常时不停止", not sc.check().stop)
        stamp["manual_stop"] = True
        v = sc.check()
        check("触发停止", v.stop and v.reason_code == "manual_stop")
        check("停止事件落盘", any(e.event_type == EventType.WATCHDOG_TRIGGERED
                                  for e in journal.replay()))
        dumps = list((Path(tmp) / "dumps").glob("dump_*"))
        check("证据 dump 生成", len(dumps) == 1 and (dumps[0] / "summary.json").exists(),
              str(dumps))
        data = json.loads((dumps[0] / "summary.json").read_text(encoding="utf-8"))
        check("dump 含 verdict/health", data["verdict"]["reason_code"] == "manual_stop"
              and data["health"]["manual_stop"] is True)
        check("停止后保持停止", sc.check().stop)
        sc.reset()
        stamp["manual_stop"] = False
        check("reset 后可恢复", not sc.check().stop)


def test_watchdog_monitor_thread() -> None:
    verdicts = []
    probe = CallableHealthProbe(lambda: snap(manual_stop=True))
    mon = WatchdogMonitor(probe, Watchdog(), verdicts.append, interval_s=0.05)
    mon.start()
    mon.join(timeout=2.0)
    check("监控线程触发回调", bool(verdicts) and verdicts[0].action
          is WatchdogAction.HALT_SAFETY)


def test_modes() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        path = Path(tmp) / "mode.json"
        mc = ModeController(path)
        check("默认 OFF", mc.state.mode is SupervisorMode.OFF)
        check("配置 enforce 但上次 OFF → 只降不升",
              mc.startup_effective_mode("enforce") is SupervisorMode.OFF)
        mc.mark_running()
        mc2 = ModeController(path)
        check("非正常停止→启动 OBSERVE",
              mc2.startup_effective_mode("enforce") is SupervisorMode.OBSERVE)
        check("非正常停止需要解锁", mc2.state.needs_unlock)
        try:
            mc2.require_enforce(operator="human", confirm=True,
                                preconditions={"window": True})
            check("未解锁拒绝升级", False)
        except ModeError:
            check("未解锁拒绝升级", True)
        mc2.unlock(operator="human", reason="reviewed")
        mc2.require_enforce(operator="human", confirm=True,
                            preconditions={"window": True, "agent": True})
        check("人工确认后 ENFORCE", mc2.state.mode is SupervisorMode.ENFORCE)
        check("真实提交需 real_enabled",
              not mc2.real_submit_allowed(real_enabled=False)
              and mc2.real_submit_allowed(real_enabled=True))
        try:
            mc2.require_enforce(operator="human", confirm=False, preconditions={})
            check("拒绝无 confirm", False)
        except ModeError:
            check("拒绝无 confirm", True)
        mc2.downgrade("watchdog fault")
        check("降级 OBSERVE", mc2.state.mode is SupervisorMode.OBSERVE)
        check("降级后真实提交禁用", not mc2.real_submit_allowed(real_enabled=True))
        mc2.trigger_safety_stop("safety")
        check("安全停止标记未解锁", mc2.state.needs_unlock
              and mc2.state.mode is SupervisorMode.OBSERVE)
        mc3 = ModeController(path)
        check("模式持久化", mc3.state.mode is SupervisorMode.OBSERVE
              and mc3.state.needs_unlock)


def main() -> int:
    test_watchdog_actions()
    test_stop_controller_and_dump()
    test_watchdog_monitor_thread()
    test_modes()
    print(f"[test_supervisor_watchdog_modes] pass={len(PASS)} fail={len(FAIL)}")
    for f in FAIL:
        print("  FAIL:", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
