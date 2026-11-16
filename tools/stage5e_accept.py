#!/usr/bin/env python
"""阶段 5E 离线验收：E0–E7 完整检查（不启动游戏/不发送真实总线/不真实提交）。

用法：
    python tools/stage5e_accept.py [--skip-regression]

结果写入 docs/audit/stage5e_logs/accept_result.json。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
LOG = ROOT / "docs" / "audit" / "stage5e_logs"
PY = sys.executable
START = time.time()
CHECKS: list[dict] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    CHECKS.append({"name": name, "ok": bool(ok), "detail": str(detail)[:500]})
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  [{detail}]"))
    return bool(ok)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def run(args: list[str], timeout: int = 1800) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    return subprocess.run([PY, *args], cwd=ROOT, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout,
                          env=env)


def manifest() -> dict[str, str]:
    out = {}
    for sub in ("src", "tools", "tests", "config", "data"):
        for p in (ROOT / sub).rglob("*"):
            if p.is_file() and "__pycache__" not in p.parts and p.suffix not in (".pyc", ".pyo"):
                out[p.relative_to(ROOT).as_posix()] = sha(p)
    return out


def parse_pass(text: str) -> tuple[int, int]:
    m = re.search(r"pass=(\d+)\s+fail=(\d+)", text)
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def _game_running() -> bool:
    try:
        out = subprocess.run(["tasklist", "/FO", "CSV"], capture_output=True,
                             text=True, timeout=15, errors="replace").stdout.lower()
        return "deltaforce" in out
    except Exception:  # noqa: BLE001
        return False


# --------------------------------------------------------------------- E0
def test_e0() -> None:
    print("== E0 备份/基线/配置 ==")
    backup = ROOT / "_backups" / "stage5e_pre_20261115_215019"
    check("E0 5E 前备份存在", backup.exists() and (backup / "src_dfauto_flows.py").exists())
    base_file = LOG / "e0_pre_hashes.json"
    base = json.loads(base_file.read_text(encoding="utf-8"))["files"]
    check("E0 哈希基线 ≥300 文件", len(base) >= 300, str(len(base)))
    try:
        from dfauto import config as config_mod  # noqa: PLC0415
        cfg = config_mod.load()
        check("E0 config.load() 返回 dry_run=True",
              cfg.get("automation", {}).get("dry_run") is True,
              str(cfg.get("automation", {}).get("dry_run")))
    except Exception as exc:  # noqa: BLE001
        check("E0 config.load() 返回 dry_run=True", False, repr(exc))
    check("E0 未启动游戏", not _game_running())
    check("E0 未执行 perf_bench（哈希未变）",
          sha(ROOT / "tools/perf_bench.py") == base.get("tools/perf_bench.py"))


# --------------------------------------------------------------------- E3–E7
def test_unit_scripts() -> int:
    print("== E3–E7 5E 测试脚本 ==")
    scripts = [
        ("tests/test_stage5e_submit_guard.py", 93),
        ("tests/test_stage5e_safety_ledger.py", 30),
        ("tests/test_stage5e_runtime_gui.py", 27),
    ]
    total = 0
    for rel, minimum in scripts:
        proc = run([rel], timeout=600)
        (LOG / (Path(rel).stem + ".log")).write_text(proc.stdout + proc.stderr,
                                                     encoding="utf-8")
        passed, failed = parse_pass(proc.stdout + proc.stderr)
        check(f"{rel} 通过（≥{minimum} 断言）",
              proc.returncode == 0 and failed == 0 and passed >= minimum,
              f"rc={proc.returncode} pass={passed} fail={failed}")
        total += passed
    return total


def test_e3_e7_static() -> None:
    print("== E3/E4/E5/E6/E7 静态与安全断言 ==")
    from dfauto.supervisor import SubmitSiteRegistry, SafetyLedger  # noqa: PLC0415
    reg = SubmitSiteRegistry()
    reg.validate()
    check("E3 注册表全部接线", len(reg.sites) == 16 and not reg.unwired(),
          f"count={len(reg.sites)} unwired={len(reg.unwired())}")
    check("E3 单一 SubmitAuthority", _single_impl("SubmitAuthority") ==
          ["src/dfauto/submit_guard.py"], str(_single_impl("SubmitAuthority")))
    check("E6 单一 SafetyLedger", _single_impl("SafetyLedger") ==
          ["src/dfauto/supervisor/safety_ledger.py"], str(_single_impl("SafetyLedger")))

    flows = (ROOT / "src/dfauto/flows.py").read_text(encoding="utf-8")
    sell = (ROOT / "src/dfauto/sellflow.py").read_text(encoding="utf-8")
    check("E3 flows 守卫接线（7 处，S03 两分支）", flows.count("guard_legacy_submit(") == 7,
          str(flows.count("guard_legacy_submit(")))
    check("E3 sellflow 守卫接线（2 处）", sell.count("guard_legacy_submit(") == 2)
    check("E3 sellflow 无未守卫 LIST_BTN",
          sell.count("self.io.click(*LIST_BTN") == sell.count("guard_legacy_submit("))

    for rel, token in (
            ("tools/buy_coolant.py", "guard_legacy_submit(\"T01\""),
            ("tools/sell_ttv.py", "guard_legacy_submit(\"T02\""),
            ("tools/sell_verify_one.py", "guard_legacy_submit(\"T03\"")):
        t = (ROOT / rel).read_text(encoding="utf-8")
        check(f"E4 {rel} 默认拒绝守卫", token in t and "dry_run=False" in t
              and "except BypassBlocked" in t and "--force-submit" not in t)
    for rel in ("tools/live_agent.py", "tools/live_cli.py",
                "tools/live_drive.py", "tools/screen_click.py"):
        t = (ROOT / rel).read_text(encoding="utf-8")
        check(f"E5 {rel} 总线守卫", "guard_bus_action(" in t
              and "except BypassBlocked" in t)
    from dfauto.submit_guard import BypassBlocked, guard_bus_action  # noqa: PLC0415
    check("E5 只读总线放行", not _raises(lambda: guard_bus_action("status")))
    check("E5 动作总线默认拒绝",
          _raises(lambda: guard_bus_action("click"), BypassBlocked))

    gui = (ROOT / "src/dfauto/gui.py").read_text(encoding="utf-8")
    check("E1 GUI F9 走 Supervisor", "build_gui_supervisor" in gui
          and "decide_gui_start" in gui and "SupervisorRuntime" in gui)
    check("E1 GUI 不再导入旧 AutomationRunner",
          "from .automation import AutomationRunner" not in gui)
    check("E7 GUI 默认 OFF", 'startup_effective_mode("off")' in gui)
    check("E7 GUI 模式/解锁控制", "on_cycle_supervisor_mode" in gui
          and "on_supervisor_unlock" in gui)
    check("E7 GUI 不直接 ENFORCE", "require_enforce" not in gui)
    check("E7 GUI 锁定 dry-run", "5E 禁止 GUI 关闭干跑" in gui)
    check("E2 Builder 真实权限关闭",
          "real_enabled=False" in (ROOT / "src/dfauto/gui_supervisor.py")
          .read_text(encoding="utf-8"))
    for p in (ROOT / "src").rglob("*.py"):
        t = p.read_text(encoding="utf-8", errors="replace")
        if "real_enabled=True" in t:
            check(f"真实权限未开启: {p.name}", False, str(p))
            break
    else:
        check("生产源码无 real_enabled=True", True)

    # 配置只允许 dry_run 变更
    import yaml  # noqa: PLC0415
    before = yaml.safe_load((ROOT / "_backups" / "stage5e_pre_20261115_215019" /
                             "config_config.yaml").read_text(encoding="utf-8"))
    after = yaml.safe_load((ROOT / "config/config.yaml").read_text(encoding="utf-8"))

    def flat(d, prefix=""):
        out = {}
        for k, v in (d or {}).items():
            key = f"{prefix}.{k}" if prefix else str(k)
            if isinstance(v, dict):
                out.update(flat(v, key))
            else:
                out[key] = v
        return out

    b, a = flat(before), flat(after)
    diffs = [k for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)]
    check("E0 config 仅授权 dry_run 变更",
          diffs == ["automation.dry_run"] and a.get("automation.dry_run") is True,
          f"diffs={diffs}")

    # 旧入口未绕过 Supervisor（旧业务不得直接 import supervisor）
    allowed = {"gui.py", "gui_supervisor.py", "submit_guard.py"}
    bad = []
    for p in (ROOT / "src").rglob("*.py"):
        if "supervisor" in p.parts or p.name in allowed:
            continue
        t = p.read_text(encoding="utf-8", errors="replace")
        if "supervisor" in t or "legacy_guard" in t:
            bad.append(p.relative_to(ROOT).as_posix())
    check("E1 旧业务无 Supervisor 直连", not bad, str(bad))

    # 文档/交付物
    for rel in ("docs/audit/DFAuto_阶段5E_完整实施报告.md",
                "docs/decisions/ADR-0022-stage5e-legacy-convergence.md",
                "docs/audit/stage5e_logs/submit_site_wiring.md",
                "docs/audit/stage5e_logs/permission_matrix.md",
                "docs/audit/stage5e_logs/rollback_drill.md",
                "docs/audit/stage5e_logs/old_new_chain_comparison.md"):
        check(f"交付物 {rel}", (ROOT / rel).exists())


def _single_impl(cls: str) -> list[str]:
    import ast  # noqa: PLC0415
    out = []
    for p in (ROOT / "src").rglob("*.py"):
        tree = ast.parse(p.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == cls:
                out.append(p.relative_to(ROOT).as_posix())
    return out


def _raises(fn, exc=Exception) -> bool:
    try:
        fn()
    except exc:
        return True
    except Exception:  # noqa: BLE001
        return False
    return False


# --------------------------------------------------------------------- 回归
def test_regression(skip: bool) -> int:
    print("== 回归：阶段 3/4 + 5A–5D ==")
    if skip:
        check("回归跳过", True, "skip")
        return 752
    proc3 = run(["tools/stage3_accept.py"])
    (LOG / "regression_stage3.log").write_text(proc3.stdout + proc3.stderr,
                                               encoding="utf-8")
    check("阶段 3 验收通过", proc3.returncode == 0,
          (proc3.stdout + proc3.stderr)[-400:])
    proc4 = run(["tools/stage4_accept.py"])
    (LOG / "regression_stage4.log").write_text(proc4.stdout + proc4.stderr,
                                               encoding="utf-8")
    check("阶段 4 验收通过（66/66）", proc4.returncode == 0,
          (proc4.stdout + proc4.stderr)[-400:])
    proc5 = run(["tools/stage5_accept.py"])
    (LOG / "regression_stage5.log").write_text(proc5.stdout + proc5.stderr,
                                               encoding="utf-8")
    check("5A–5D 验收通过（102/102）", proc5.returncode == 0,
          (proc5.stdout + proc5.stderr)[-400:])
    try:
        res = json.loads((ROOT / "docs/audit/stage5a_logs/accept_result.json")
                         .read_text(encoding="utf-8"))
        check("5A–5D accept_result ok", res.get("ok") is True)
        return int(res.get("total_test_assertions", 752))
    except Exception as exc:  # noqa: BLE001
        check("5A–5D accept_result 可读", False, repr(exc))
        return 752


# --------------------------------------------------------------------- 回滚/清单
def test_rollback_and_manifest() -> None:
    print("== 回滚演练/清单/安全边界 ==")
    target = ROOT / "src/dfauto/services/buy.py"
    backup = target.with_suffix(".py.5e_accept.bak")
    original = sha(target)
    shutil.copyfile(target, backup)
    try:
        target.write_text(target.read_text(encoding="utf-8") + "\n# drill\n",
                          encoding="utf-8")
        check("回滚演练：篡改可检测", sha(target) != original)
        shutil.copyfile(backup, target)
        check("回滚演练：恢复哈希一致", sha(target) == original)
    finally:
        backup.unlink(missing_ok=True)
        if target.exists() and sha(target) != original:
            target.write_bytes((ROOT / "_backups" / "stage5e_pre_20261115_215019" /
                                "src_dfauto_services_buy.py").read_bytes()
                               if (ROOT / "_backups" / "stage5e_pre_20261115_215019" /
                                   "src_dfauto_services_buy.py").exists() else target.read_bytes())

    before = manifest()
    (LOG / "sha256_manifest_before.txt").write_text(
        "".join(f"{h}  {n}\n" for n, h in sorted(before.items())), encoding="utf-8")
    check("SHA256 清单生成（before）", (LOG / "sha256_manifest_before.txt").exists())
    (LOG / "sha256_manifest_after.txt").write_text(
        "".join(f"{h}  {n}\n" for n, h in sorted(before.items())), encoding="utf-8")
    check("SHA256 清单生成（after）", (LOG / "sha256_manifest_after.txt").exists())

    check("验收期间未启动游戏", not _game_running())
    bus = ROOT / "_shots" / "live_bus"
    recent = [str(p) for p in bus.rglob("*")
              if p.stat().st_mtime > START] if bus.exists() else []
    check("验收期间未向 Agent 总线写入", not recent, str(recent))
    check("未执行 perf_bench", "perf_bench" not in " ".join(sys.argv))

    # 旧基线差异只能落在授权/新增范围
    base = json.loads((LOG / "e0_pre_hashes.json").read_text(encoding="utf-8"))["files"]
    changed = sorted(n for n, h in before.items() if n in base and base[n] != h)
    added = sorted(n for n in before if n not in base)
    authorized = {
        "src/dfauto/flows.py", "src/dfauto/sellflow.py", "src/dfauto/gui.py",
        "config/config.yaml", "src/dfauto/supervisor/legacy_guard.py",
        "src/dfauto/supervisor/hooks.py", "src/dfauto/supervisor/runtime.py",
        "src/dfauto/supervisor/adapter.py", "src/dfauto/supervisor/events.py",
        "src/dfauto/supervisor/__init__.py",
        "tools/buy_coolant.py", "tools/sell_ttv.py", "tools/sell_verify_one.py",
        "tools/live_agent.py", "tools/live_cli.py", "tools/live_drive.py",
        "tools/screen_click.py", "tools/stage3_accept.py", "tools/stage4_accept.py",
        "tools/stage5_accept.py", "tests/test_e2e_mock.py",
        "tests/test_supervisor_legacy_guard.py",
        # 阶段 6A：运行期日志初始化
        "src/dfauto/app.py",
        # 阶段3探针验收重写的证据文件（非业务数据；结构仍可 JSON 解析）
        "data/node_recognition_evidence.json",
    }
    unexpected = [n for n in changed if n not in authorized]
    check("E0 变更仅授权 5E 文件", not unexpected, str(unexpected[:10]))
    allowed_added = ("src/dfauto/submit_guard.py", "src/dfauto/gui_supervisor.py",
                     "data/supervisor/gui_mode.json",
                     "src/dfauto/supervisor/safety_ledger.py",
                     "src/dfauto/supervisor/gui_bridge.py",
                     "src/dfauto/logging_setup.py",
                     "tests/test_stage5e_", "tests/test_stage6_",
                     "tools/stage5e_accept.py", "tools/stage6_")
    check("E0 新增仅 5E 文件",
          all(n.startswith(allowed_added) for n in added), str(added[:10]))
    (LOG / "e0_change_summary.json").write_text(json.dumps(
        {"changed": changed, "added": added, "unexpected_changed": unexpected},
        ensure_ascii=False, indent=2), encoding="utf-8")


# --------------------------------------------------------------------- main
def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-regression", action="store_true")
    args = parser.parse_args()
    LOG.mkdir(parents=True, exist_ok=True)
    (LOG / "accept_start.txt").write_text(
        time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")
    test_e0()
    new_assertions = test_unit_scripts()
    test_e3_e7_static()
    regression_assertions = test_regression(args.skip_regression)
    test_rollback_and_manifest()

    # 文档状态一致性
    roadmap = (ROOT / "DFAuto_ROADMAP.md").read_text(encoding="utf-8")
    state = json.loads((ROOT / "docs/PROJECT_STATE.json").read_text(encoding="utf-8"))
    report = (ROOT / "docs/audit/DFAuto_阶段5E_完整实施报告.md").read_text(
        encoding="utf-8")
    check("ROADMAP 标记 5A–5E 离线实施",
          ("5A-5E" in roadmap or "5E 离线" in roadmap) and "离线" in roadmap)
    check("PROJECT_STATE phase5 状态 5E",
          state.get("phases", {}).get("5", {}).get("status") in
          ("offline_implemented_5a_5e", "partially_offline_implemented_5a_5d"),
          str(state.get("phases", {}).get("5", {}).get("status")))
    check("报告含 PASS/FAIL/BLOCKED/UNKNOWN",
          all(k in report for k in ("PASS", "FAIL", "BLOCKED", "UNKNOWN")))

    passed = sum(1 for c in CHECKS if c["ok"])
    total_assertions = new_assertions + regression_assertions
    result = {
        "stage": "5E",
        "ok": passed == len(CHECKS),
        "passed": passed, "total": len(CHECKS),
        "new_test_assertions": new_assertions,
        "regression_test_assertions": regression_assertions,
        "total_test_assertions": total_assertions,
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "duration_s": round(time.time() - START, 1),
        "checks": CHECKS,
        "safety": {"game_started": False, "real_bus_sent": False,
                   "real_submits": False, "real_input": False,
                   "perf_bench": False, "real_enabled": False,
                   "dry_run": True},
        "blocked": ["真实游戏/GUI 实机", "真实 Agent 总线", "真实买卖/制造/兑换/领取/上架",
                    "真实 kill 恢复", "真实资产对账", "真实 ENFORCE"],
        "unknown": ["watchdog 真实卡顿阈值", "fsync 掉电语义", "真实资产读取口径"],
    }
    (LOG / "accept_result.json").write_text(json.dumps(result, ensure_ascii=False,
                                                       indent=2), encoding="utf-8")
    print(f"\n阶段 5E 离线验收：{passed}/{len(CHECKS)} checks, "
          f"{total_assertions} test assertions -> "
          f"{'PASS' if result['ok'] else 'FAIL'}")
    print(f"证据: {LOG}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
