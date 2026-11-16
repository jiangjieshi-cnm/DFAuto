"""AutomationRunner 纯离线契约测试（不启动线程/游戏/键鼠）."""
from __future__ import annotations

import sys
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import config as C  # noqa: E402
from dfauto.automation import AutomationRunner, hotkey_down  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))


def main() -> int:
    cfg = C.load()
    cfg["automation"]["dry_run"] = True
    cfg["automation"]["respect_daily_windows"] = "advise"
    runner = AutomationRunner(cfg, plan=None)
    check("dry_run 默认 true（测试配置）", cfg["automation"]["dry_run"] is True)
    check("无计划时任务队列回退", runner._task_queue() == [("workbench", ".300 BLK TTV")],
          str(runner._task_queue()))
    check("advise 模式不拦截窗口", runner._window_decision("x") == ("ok", None))
    cfg2 = dict(cfg)
    cfg2["automation"] = dict(cfg["automation"], respect_daily_windows="enforce")
    now_h = time.localtime().tm_hour
    plan = SimpleNamespace(windows={"x": {"data": {"available": True,
                                                   "best_schedule": [{"craft_hour": now_h}]}}})
    r2 = AutomationRunner(cfg2, plan=plan)
    check("enforce 当前小时放行", r2._window_decision("x") == ("ok", 0))
    plan2 = SimpleNamespace(windows={"y": {"data": {"available": True,
                                                    "best_schedule": [{"craft_hour": (now_h + 1) % 24}]}}})
    r3 = AutomationRunner(cfg2, plan=plan2)
    dec, wait = r3._window_decision("y")
    check("enforce 非窗口延后", dec == "defer" and isinstance(wait, int), f"{dec},{wait}")

    # 交易默认关闭：任何属性访问都不应发生
    class MustNotCall:
        def __getattr__(self, name):
            raise AssertionError(f"flows 不应被调用: {name}")

    r4 = AutomationRunner(cfg, plan=SimpleNamespace(buy_list=[], sell_list=[]))
    r4._maybe_trade(MustNotCall())
    check("交易默认关闭不触 flows", True)

    # 未知界面累计 3 次停止；dump 走 fake
    class DumpFlows:
        def __init__(self): self.dumps = []
        def dump(self, tag): self.dumps.append(tag)

    r5 = AutomationRunner(cfg, plan=None)
    f = DumpFlows()
    for _ in range(3):
        r5._on_unknown(f)
    check("未知界面 3 次自停", r5._stop.is_set() and r5._fail_count == 3, str(r5._fail_count))
    check("未知界面 dump 证据", f.dumps == ["unknown_screen"] * 3, str(f.dumps))

    # 连续失败达到上限停止
    cfg3 = dict(cfg)
    cfg3["automation"] = dict(cfg["automation"], max_consecutive_failures=2)
    r6 = AutomationRunner(cfg3, plan=None)
    r6._on_failure(DumpFlows(), "e1")
    check("第一次失败未停", not r6._stop.is_set())
    r6._on_failure(DumpFlows(), "e2")
    check("连续失败上限停止", r6._stop.is_set())

    logs = []
    r7 = AutomationRunner(cfg, plan=None, log_cb=lambda m, lv: logs.append((m, lv)))
    r7._emit("hello", "warning")
    check("日志回调", logs == [("hello", "warning")], str(logs))
    check("hotkey_down 未知键 false", hotkey_down("no_such_key") is False)
    failed = [c for c in CHECKS if not c[1]]
    print(f"[test_automation_contract] {len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
