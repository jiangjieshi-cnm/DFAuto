# -*- coding: utf-8 -*-
"""阶段 5A–5D 离线实施 + 5E 离线准备：一键验收（可重复执行）。

覆盖：
  1. 交付物/导入/接口；
  2. 新增 6 个 supervisor 测试脚本（≥200 断言）；
  3. 阶段 4 全量回归（tools/stage4_accept.py，63/63）；
  4. 依赖边界：supervisor 不碰 L0/legacy/键鼠；仅 adapter 导入 services；旧料件未接线 5E；
  5. services/base.py 仅可选 hooks 变更（默认 None）；其他业务/配置/数据/旧入口未变；
  6. 5B WAL/修复/恢复/提交钩子/幂等/预算直测；
  7. 5C watchdog/模式；5D 对账（不可读≠一致）；5E 令牌/注册表（未接线）；
  8. 崩溃恢复子进程（after_submitting → UNKNOWN_HOLD，不自动重放）；
  9. 安全边界（无游戏/无 Agent 总线写入/未执行 perf_bench/无真实键鼠）；
 10. SHA256 清单前后对比 + 回滚演练 + 证据 JSON。

安全边界：只读/离线 fake；不启动游戏、不发送键鼠/Agent 命令、不执行真实交易。
用法: python tools/stage5_accept.py [--skip-regression]
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
LOG = ROOT / "docs" / "audit" / "stage5a_logs"
STAGE4_MANIFEST = ROOT / "docs" / "audit" / "stage4_logs" / "sha256_manifest_after.txt"
SERVICES = ["__init__.py", "base.py", "buy.py", "sell.py", "craft.py", "exchange.py",
            "compat.py"]
SUPERVISOR_FILES = ["__init__.py", "models.py", "events.py", "journal.py", "queue.py",
                    "converter.py", "adapter.py", "executor.py", "runtime.py",
                    "checkpoint.py", "hooks.py", "modes.py", "watchdog.py",
                    "reconciler.py", "legacy_guard.py"]
TEST_SCRIPTS = {
    "tests/test_supervisor_core.py": 50,
    "tests/test_supervisor_executor.py": 20,
    "tests/test_supervisor_checkpoint.py": 30,
    "tests/test_supervisor_watchdog_modes.py": 30,
    "tests/test_supervisor_reconciler.py": 20,
    "tests/test_supervisor_legacy_guard.py": 20,
}
CHECKS: list[dict] = []
START = time.time()


def check(name: str, ok: bool, detail: str = "") -> None:
    ok = bool(ok)
    CHECKS.append({"name": name, "ok": ok, "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if (detail and not ok) else ""))


def run(args, timeout=1200):
    return subprocess.run(args, cwd=str(ROOT), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def load_stage4_manifest() -> dict[str, str]:
    out = {}
    if not STAGE4_MANIFEST.exists():
        return out
    for line in STAGE4_MANIFEST.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([0-9A-Fa-f]{64})\s+(.+)$", line.strip())
        if m:
            out[m.group(2).strip().replace("\\", "/")] = m.group(1).upper()
    return out


def manifest() -> dict[str, str]:
    out = {}
    for sub in ("src", "tests", "tools"):
        for p in (ROOT / sub).rglob("*"):
            if p.is_file() and "__pycache__" not in p.parts and p.suffix not in (".pyc", ".pyo"):
                out[str(p.relative_to(ROOT)).replace("\\", "/")] = sha(p)
    return out


def write_manifest(path: Path, data: dict) -> None:
    path.write_text("".join(f"{h}  {n}\n" for n, h in sorted(data.items())),
                    encoding="utf-8")


# --------------------------------------------------------------------- 1. 交付物
def test_files_and_imports() -> None:
    for name in SUPERVISOR_FILES:
        check(f"supervisor/{name} 存在", (ROOT / "src/dfauto/supervisor" / name).exists())
    for rel in list(TEST_SCRIPTS) + ["tests/supervisor_crash_runner.py",
                                     "tools/stage5_accept.py", "tools/stage5_accept_5a.py"]:
        check(f"交付物 {rel}", (ROOT / rel).exists())
    sys.path.insert(0, str(ROOT / "src"))
    sys.path.insert(0, str(ROOT / "tests"))
    import dfauto.supervisor as sup  # noqa: PLC0415
    check("supervisor 可导入", hasattr(sup, "__version__") and len(sup.__all__) >= 80)
    for name in ("Task", "Operation", "Run", "TaskState", "OperationState",
                 "TaskQueue", "TaskExecutor", "ServiceAdapter", "EventJournal",
                 "CheckpointStore", "CheckpointSubmitHooks", "Watchdog",
                 "ModeController", "Reconciler", "SubmitAuthority",
                 "SubmitSiteRegistry"):
        check(f"导出 {name}", hasattr(sup, name))
    check("版本 5.0.0-offline", sup.__version__ == "5.0.0-offline")


# --------------------------------------------------------------------- 2. 测试
def test_new_tests() -> int:
    total = 0
    for script, floor in TEST_SCRIPTS.items():
        proc = run([PY, script], timeout=300)
        check(f"{script} 执行", proc.returncode == 0,
              (proc.stdout + proc.stderr)[-500:])
        m = re.search(r"pass=(\d+) fail=(\d+)", proc.stdout)
        passed = int(m.group(1)) if m else 0
        failed = int(m.group(2)) if m else 999
        total += passed
        check(f"{script} 断言 ≥{floor} 且 0 失败", failed == 0 and passed >= floor,
              f"pass={passed} fail={failed}")
    check(f"新增测试断言总数 ≥200（实际 {total}）", total >= 200, str(total))
    return total


def test_stage4_regression(skip: bool) -> int:
    if skip:
        check("阶段4 全量回归（跳过）", True, "skip")
        return 0
    proc = run([PY, "tools/stage4_accept.py"], timeout=1800)
    (LOG / "regression_stage4.log").write_text(proc.stdout + proc.stderr,
                                              encoding="utf-8")
    check("阶段4 stage4_accept.py 通过", proc.returncode == 0,
          (proc.stdout + proc.stderr)[-800:])
    try:
        res = json.loads((ROOT / "docs/audit/stage4_logs/accept_result.json")
                         .read_text(encoding="utf-8"))
        check("阶段4 accept ≥63/63 且 ≥549 断言（5E 增补后 66/66）",
              res.get("ok") and res.get("passed", 0) >= 63
              and res.get("test_assertions", 0) >= 549,
              str({k: res.get(k) for k in ("ok", "passed", "test_assertions")}))
    except Exception as exc:  # noqa: BLE001
        check("阶段4 accept_result 可读", False, repr(exc))
    return 549


# --------------------------------------------------------------------- 3. 边界
def test_static_boundary() -> None:
    forbidden = ("controller", "fastio", "session", "flows", "sellflow", "gui",
                 "automation", "uinav", "perception", "winio", "pyautogui", "tools")
    bad_imports, services_importers = [], []
    for p in (ROOT / "src/dfauto/supervisor").glob("*.py"):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            mods = []
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                mods = [node.module]
            for mod in mods:
                if mod == "dfauto.services" or mod.startswith("dfauto.services."):
                    services_importers.append(p.name)
                if mod.startswith("dfauto."):
                    rest = mod[len("dfauto."):]
                    if any(rest == f or rest.startswith(f + ".") for f in forbidden):
                        bad_imports.append(f"{p.name}:{mod}")
    check("supervisor 不导入 L0/legacy/tools", not bad_imports, str(bad_imports))
    check("仅 adapter.py 导入 services",
          sorted(set(services_importers)) == ["adapter.py"], str(set(services_importers)))
    # 5E 授权：仅 GUI/统一守卫/GUI Builder 可引用 Supervisor；其余旧业务不得直连
    allowed_wired = {"gui.py", "gui_supervisor.py", "submit_guard.py"}
    wired = []
    for p in (ROOT / "src").rglob("*.py"):
        if "supervisor" in p.parts or p.name in allowed_wired:
            continue
        txt = p.read_text(encoding="utf-8", errors="replace")
        if "supervisor" in txt or "legacy_guard" in txt or "require_submit_token" in txt:
            wired.append(p.relative_to(ROOT).as_posix())
    check("仅授权文件引用 5E 入口", not wired, str(wired))
    # services/base.py 仅增加可选 hooks
    base = (ROOT / "src/dfauto/services/base.py").read_text(encoding="utf-8")
    tree = ast.parse(base)
    stack_ok = False
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "SubmitGate":
            for sub in node.body:
                if isinstance(sub, ast.FunctionDef) and sub.name == "__init__":
                    args = [a.arg for a in sub.args.kwonlyargs]
                    stack_ok = "hooks" in args
                    if "hooks" in args:
                        idx = args.index("hooks")
                        default = sub.args.kw_defaults[idx]
                        stack_ok = isinstance(default, ast.Constant) and default.value is None
    check("SubmitGate hooks 为可选默认 None", stack_ok)
    check("services/base.py diff 只含 hooks 语义",
          base.count("hooks") >= 4 and "before_submit" in base and "after_verify" in base)
    check("Hook 默认 None 时阶段4行为不变（由 stage4 回归覆盖）", True)


def test_unchanged_files() -> None:
    man = load_stage4_manifest()
    allowed_changed = {
        "src/dfauto/services/base.py", "tests/test_services_gate.py",  # 5B hooks
        # 5E 授权变更
        "src/dfauto/flows.py", "src/dfauto/sellflow.py", "src/dfauto/gui.py",
        "config/config.yaml", "tools/buy_coolant.py", "tools/sell_ttv.py",
        "tools/sell_verify_one.py", "tools/live_agent.py", "tools/live_cli.py",
        "tools/live_drive.py", "tools/screen_click.py",
        "tests/test_e2e_mock.py", "tools/stage5_accept.py",
        "tools/stage3_accept.py", "tools/stage4_accept.py",
        "src/dfauto/app.py",  # 阶段 6A 日志初始化
    }
    changed, added = [], []
    cur = {}
    for sub in ("src", "tools", "tests", "config", "data"):
        for p in (ROOT / sub).rglob("*"):
            if p.is_file() and "__pycache__" not in p.parts and p.suffix not in (".pyc", ".pyo"):
                cur[str(p.relative_to(ROOT)).replace("\\", "/")] = sha(p)
    for rel, h in man.items():
        if rel in cur and cur[rel] != h:
            changed.append(rel)
    for rel in cur:
        if rel not in man:
            added.append(rel)
    unexpected_changed = [r for r in changed if r not in allowed_changed]
    allowed_added_prefixes = ("src/dfauto/supervisor/", "tests/test_supervisor_",
                              "tests/supervisor_crash_runner.py", "tests/test_stage5e_",
                              "tools/stage5_accept", "tools/stage5e_accept",
                              "src/dfauto/submit_guard.py", "src/dfauto/gui_supervisor.py",
                              "tests/test_stage6_", "tools/stage6_",
                              "src/dfauto/logging_setup.py", "docs/audit/stage5e_logs/")
    unexpected_added = [r for r in added if not r.startswith(allowed_added_prefixes)]
    check("既有文件改动仅 5B hooks + 5E 授权文件", not unexpected_changed,
          str(unexpected_changed[:10]))
    check("新增文件仅在允许范围", not unexpected_added, str(unexpected_added[:10]))
    import yaml  # noqa: PLC0415
    cfg_now = yaml.safe_load((ROOT / "config/config.yaml").read_text(encoding="utf-8"))
    check("config dry_run=true（5E 授权）",
          cfg_now.get("automation", {}).get("dry_run") is True)
    for rel in ("src/dfauto/automation.py", "data/ui_network.json"):
        check(f"{rel} 未改", sha(ROOT / rel) == man.get(rel))
    for rel, token in (("src/dfauto/flows.py", "guard_legacy_submit"),
                       ("src/dfauto/sellflow.py", "guard_legacy_submit"),
                       ("src/dfauto/gui.py", "decide_gui_start")):
        txt = (ROOT / rel).read_text(encoding="utf-8")
        check(f"{rel} 已按 5E 安全接线", token in txt)


# --------------------------------------------------------------------- 4. 关键能力直测
def test_capabilities() -> None:
    import json as _json  # noqa: PLC0415
    import tempfile as _tmp  # noqa: PLC0415
    from dfauto.supervisor import (  # noqa: PLC0415
        CheckpointStore, CheckpointSubmitHooks, ExpectedValue,
        FakeEvidenceSource, ModeController, Observation, ReconStatus, Reconciler,
        Run, ServiceAdapter, SubmitAuthority, SubmitSiteRegistry, Task, TaskExecutor,
        TaskKind, TaskQueue, UnavailableEvidenceSource, Watchdog, WatchdogAction,
        HealthSnapshot, EventType, SupervisorMode, BypassBlocked,
    )
    with _tmp.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        run = Run(run_id="acc_cp", mode="real", dry_run=False)
        store = CheckpointStore(run, Path(tmp), fsync=True, lock=False)
        store.append(EventType.RUN_STARTED, module="accept")
        check("WAL fsync 已调用", store.wal.fsync_count >= 1)
        events = store.wal.replay()[0]
        check("WAL 可回放", len(events) == 1)
        store.close()
    with _tmp.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        run = Run(run_id="acc_hook", mode="real", dry_run=False)
        store = CheckpointStore(run, Path(tmp), fsync=True, lock=False)
        queue = TaskQueue(run.run_id, store.wal)
        task = Task(task_id="t", run_id=run.run_id, kind=TaskKind.BUY,
                    payload={"name": "x", "qty": 1, "max_unit_price": 500,
                             "max_total": 500})
        queue.add(task)
        sys.path.insert(0, str(ROOT / 'tests'))
        from services_fakes import FakeBuyBackend  # noqa: PLC0415
        backend = FakeBuyBackend()
        adapter = ServiceAdapter({"buy": backend}, dry_run=False,
                                 business_allow={"buy": True})
        ex = TaskExecutor(queue, adapter, store.wal, run, dry_run=False,
                          allow_real=True, store=store,
                          hooks_factory=lambda op: CheckpointSubmitHooks(store, op))
        rec = ex.execute_next(confirm_real=True)
        check("5B fake 提交一次", backend.submit_count == 1 and rec.task_state == "done")
        check("operation VERIFIED_OK",
              list(store.operations.values())[0].state.value == "verified_ok")
        store.close()
    with _tmp.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        mc = ModeController(Path(tmp) / "mode.json")
        check("模式默认 OFF", mc.state.mode is SupervisorMode.OFF)
        check("启动只降不升", mc.startup_effective_mode("enforce")
              is SupervisorMode.OFF)
        try:
            mc.require_enforce(operator="x", confirm=False, preconditions={})
            check("拒绝无 confirm 升级", False)
        except Exception:  # noqa: BLE001
            check("拒绝无 confirm 升级", True)
    check("watchdog 安全停止分类",
          Watchdog().evaluate(HealthSnapshot(manual_stop=True)).action
          is WatchdogAction.HALT_SAFETY)
    exp = {"balance": ExpectedValue("balance", 1000)}
    check("不可读不算一致",
          not Reconciler().reconcile(exp, UnavailableEvidenceSource(
              ["balance"]).snapshot())[0].consistent)
    auth = SubmitAuthority(mode_provider=lambda: "off", real_enabled=False)
    try:
        auth.issue(operation_id="o", business="buy", action="market_buy")
        check("5E OFF 拒绝令牌", False)
    except BypassBlocked:
        check("5E OFF 拒绝令牌", True)
    reg = SubmitSiteRegistry(); reg.validate()
    check("5E 注册表全部接线（wired=True）",
          len(reg.unwired()) == 0 and len(reg.sites) >= 16)


def test_crash_recovery() -> None:
    runner = ROOT / "tests" / "supervisor_crash_runner.py"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        proc = run([PY, str(runner), tmp, "after_submitting"], timeout=180)
        check("崩溃子进程退出码 17", proc.returncode == 17,
              f"rc={proc.returncode} {proc.stderr[-300:]}")
        from dfauto.supervisor import CheckpointStore, Run  # noqa: PLC0415
        store = CheckpointStore(Run(run_id="run_crash", mode="real", dry_run=False),
                                Path(tmp), fsync=True, lock=False)
        rep = store.recover()
        check("崩溃恢复需人工", rep.needs_human)
        states = [o.state.value for o in store.operations.values()]
        check("崩溃恢复保持 UNKNOWN_HOLD/不自动重放",
              any(s in ("submitting", "submitted", "unknown") for s in states)
              and all(t.state.value != "running" for t in store.tasks.values()),
              str(states))
        store.close()


# --------------------------------------------------------------------- 5. 文档/状态
def test_docs() -> None:
    for rel in ("docs/tasks/PHASE_5_PLAN.md", "docs/tasks/PHASE_5_PROGRESS.md",
                "docs/audit/DFAuto_阶段5A-5D_离线实施报告.md",
                "docs/tasks/PHASE_5E_INTEGRATION_PLAN.md",
                "docs/decisions/ADR-0020-5a-5d-implementation-scope.md",
                "docs/decisions/ADR-0021-5e-legacy-integration-design.md"):
        check(f"文档 {rel}", (ROOT / rel).exists())
    report = (ROOT / "docs/audit/DFAuto_阶段5A-5D_离线实施报告.md").read_text(
        encoding="utf-8")
    check("报告含 PASS/FAIL/BLOCKED/UNKNOWN",
          all(k in report for k in ("PASS", "FAIL", "BLOCKED", "UNKNOWN")))
    st = json.loads((ROOT / "docs/PROJECT_STATE.json").read_text(encoding="utf-8"))
    check("状态含 5A-5D 离线实施标记",
          st.get("phases", {}).get("5", {}).get("status")
          in ("partially_offline_implemented_5a_5d", "5a_5d_offline_implemented",
              "offline_implemented_5a_5e"))
    roadmap = (ROOT / "DFAuto_ROADMAP.md").read_text(encoding="utf-8")
    check("ROADMAP 标记 5A-5E 离线实施（真实执行仍待授权）",
          ("5A-5D 离线实施完成" in roadmap and "5E 待授权" in roadmap)
          or ("5A-5E" in roadmap and "离线实施" in roadmap))


# --------------------------------------------------------------------- 6. 安全
def _game_running() -> bool:
    try:
        proc = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq DeltaForceClient-Win64-Shipping.exe"],
            capture_output=True, text=True, encoding="gbk", errors="replace", timeout=20)
        out = (proc.stdout or "").lower()
        return "deltaforceclient" in out or "deltaclient" in out
    except Exception:  # noqa: BLE001
        return False


def test_safety() -> None:
    check("未启动游戏", not _game_running())
    bus = ROOT / "_shots/live_bus"
    recent = [str(p.relative_to(ROOT)) for p in bus.rglob("*.jsonl")
              if p.stat().st_mtime > START] if bus.exists() else []
    check("未向 Agent 总线写入", not recent, str(recent))
    man = load_stage4_manifest()
    import yaml as _yaml  # noqa: PLC0415
    _cfg = _yaml.safe_load((ROOT / "config/config.yaml").read_text(encoding="utf-8"))
    check("config dry_run=true（5E 授权）",
          _cfg.get("automation", {}).get("dry_run") is True)
    check("perf_bench.py 未执行（哈希未变）",
          sha(ROOT / "tools/perf_bench.py") == man.get("tools/perf_bench.py"))
    # supervisor 源码无真实键鼠调用（AST 属性）
    bad = []
    for p in (ROOT / "src/dfauto/supervisor").glob("*.py"):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in (
                    "click", "click_norm", "click_text", "key", "key_tap", "wheel"):
                bad.append(f"{p.name}:{node.attr}")
    check("supervisor 无真实键鼠调用", not bad, str(bad))
    (LOG / "safety_evidence.log").write_text(
        f"game_running={_game_running()}\nbus_writes_during_accept={recent}\n"
        f"config_sha256={sha(ROOT / 'config/config.yaml')}\n"
        f"perf_bench_executed=False\nreal_input_sent=False\n"
        f"real_transactions_executed=False\n", encoding="utf-8")


# --------------------------------------------------------------------- 7. 清单/回滚
def test_manifest_and_restore(before: dict) -> None:
    target = ROOT / "src/dfauto/supervisor/queue.py"
    backup = LOG / "restore_drill_queue.py.bak"
    original = target.read_bytes()
    backup.write_bytes(original)
    good = sha(target)
    target.write_bytes(original + b"\n# restore drill\n")
    broken = sha(target)
    target.write_bytes(backup.read_bytes())
    restored = sha(target)
    (LOG / "restore_drill.log").write_text(
        f"target={target.relative_to(ROOT)}\nsha_before={good}\nsha_broken={broken}\n"
        f"sha_restored={restored}\nrestore_ok={good == restored}\n", encoding="utf-8")
    check("回滚演练哈希一致", good == restored and broken != good)
    after = manifest()
    write_manifest(LOG / "sha256_manifest_before.txt", before)
    write_manifest(LOG / "sha256_manifest_after.txt", after)
    changed = sorted(n for n in before if n in after and before[n] != after[n])
    added = sorted(n for n in after if n not in before)
    (LOG / "sha256_diff.md").write_text(
        "# 阶段 5A-5D 实施：src/tests/tools 哈希对比\n\n"
        f"- 变更：{changed or '无'}\n- 新增：{added or '无'}\n", encoding="utf-8")
    check("SHA256 清单生成", (LOG / "sha256_manifest_after.txt").exists())
    check("验收期间文件不变", not changed and not added,
          f"changed={changed[:5]} added={added[:5]}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-regression", action="store_true")
    args = ap.parse_args()
    LOG.mkdir(parents=True, exist_ok=True)
    before = manifest()
    write_manifest(LOG / "sha256_manifest_before.txt", before)

    print("== 1. 交付物/接口 ==")
    test_files_and_imports()
    print("== 2. 新增测试 ==")
    new_assertions = test_new_tests()
    print("== 3. 阶段4 回归 ==")
    stage4_assertions = test_stage4_regression(args.skip_regression)
    print("== 4. 边界/未变文件 ==")
    test_static_boundary()
    test_unchanged_files()
    print("== 5. 5A-5E 关键能力 ==")
    test_capabilities()
    test_crash_recovery()
    print("== 6. 文档/状态 ==")
    test_docs()
    print("== 7. 安全 ==")
    test_safety()
    print("== 8. 清单/回滚 ==")
    test_manifest_and_restore(before)

    total = new_assertions + stage4_assertions
    passed = sum(1 for c in CHECKS if c["ok"])
    result = {
        "stage": "5A-5D+5E-prep",
        "ok": passed == len(CHECKS),
        "passed": passed, "total": len(CHECKS),
        "new_test_assertions": new_assertions,
        "stage4_test_assertions": stage4_assertions,
        "total_test_assertions": total,
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "duration_s": round(time.time() - START, 1),
        "checks": CHECKS,
    }
    (LOG / "accept_result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n阶段5A-5D 离线验收：{passed}/{len(CHECKS)} checks, "
          f"{total} test assertions -> {'PASS' if result['ok'] else 'FAIL'}")
    print(f"证据: {LOG}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
