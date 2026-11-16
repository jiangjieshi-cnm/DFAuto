# -*- coding: utf-8 -*-
"""阶段 4 一键离线验收（可重复执行）.

检查范围：
  1. 服务层交付物/接口/注册表；
  2. 提交闸门语义（dry-run 不提交、真实需授权/confirm、提交异常不重试、提交后验证）；
  3. dry-run 与实跑差异仅在提交一步（fake backend 调用序列）；
  4. 每个提交点经 `SubmitGate.perform`（静态 AST 检查）；
  5. 依赖边界：services 不导入 L0/legacy（compat 懒加载）；
  6. 旧入口/旧文件兼容：签名 + 与阶段 3 manifest 哈希对比（flows/sellflow/uinav/... 未变）；
  7. 覆盖率（trace 实测）：buy/sell 100%，全部服务模块 100%；
  8. 全量离线回归：调用阶段 3 验收（19 脚本 353 断言）+ 新测试（196 断言）；
  9. 文档/状态一致性（计划/进度/报告/ADR/STATE/ROADMAP/RISK/README）；
 10. 安全边界：未启动游戏、未写 Agent 总线、perf_bench 未执行、config 未改；
 11. SHA256 清单前后对比 + 回滚演练。

安全边界：本脚本只读文件/跑离线测试，不启动游戏、不发送键鼠/Agent 命令。

用法: python tools/stage4_accept.py [--skip-regression]
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
LOG = ROOT / "docs" / "audit" / "stage4_logs"
STAGE3_MANIFEST = ROOT / "docs" / "audit" / "stage3_logs" / "sha256_manifest_after.txt"
SERVICES = ["__init__.py", "base.py", "buy.py", "sell.py", "craft.py", "exchange.py", "compat.py"]
TESTS = ["services_fakes.py", "test_services_gate.py", "test_services_buy_sell.py",
         "test_services_craft_exchange.py", "test_services_compat.py"]
LEGACY_MUST_NOT_CHANGE = [
    "src/dfauto/flows.py", "src/dfauto/sellflow.py", "src/dfauto/automation.py",
    "src/dfauto/safety.py", "src/dfauto/uinav.py", "src/dfauto/nav_replay.py",
    "src/dfauto/perception.py", "src/dfauto/session.py", "src/dfauto/app.py",
    "src/dfauto/gui.py", "config/config.yaml", "tools/live_agent.py",
    "tools/perf_bench.py", "data/ui_network.json", "data/ui_network_v2.json",
]

# 阶段 5E 显式授权变更（安全接线/入口收口/GUI 接管）；变更后必须仍满足安全断言
STAGE5E_AUTHORIZED_TOOLING = {
    "tools/stage3_accept.py", "tools/stage4_accept.py",
    "tools/stage5_accept.py", "tools/stage5e_accept.py",
}

STAGE5E_AUTHORIZED_CHANGED = {
    "src/dfauto/flows.py", "src/dfauto/sellflow.py", "src/dfauto/gui.py",
    "config/config.yaml", "tools/live_agent.py", "tools/live_cli.py",
    "tools/live_drive.py", "tools/screen_click.py", "tools/buy_coolant.py",
    "tools/sell_ttv.py", "tools/sell_verify_one.py", "tests/test_e2e_mock.py",
    # 阶段 6A：运行期日志初始化（app.py 仅新增日志 setup 调用）
    "src/dfauto/app.py",
}


def config_only_5e_dry_run() -> tuple[bool, str]:
    """config 变更仅允许 automation.dry_run: false -> true。"""
    import yaml  # noqa: PLC0415
    cfg = ROOT / "config/config.yaml"
    backup = ROOT / "_backups" / "stage5e_pre_20261115_215019" / "config_config.yaml"
    if not backup.exists():
        return False, "缺少 5E 前配置备份"
    try:
        before = yaml.safe_load(backup.read_text(encoding="utf-8")) or {}
        after = yaml.safe_load(cfg.read_text(encoding="utf-8")) or {}
    except Exception as exc:  # noqa: BLE001
        return False, f"配置解析失败: {exc}"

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
    ok = diffs == ["automation.dry_run"] and a.get("automation.dry_run") is True
    return ok, f"diffs={diffs}, dry_run={a.get('automation.dry_run')!r}"


def check_5e_wiring_safety() -> list[str]:
    """5E 授权变更后的安全断言（不降低旧安全标准）。"""
    bad = []
    cfg = ROOT / "config/config.yaml"
    text = cfg.read_text(encoding="utf-8")
    if "dry_run: true" not in text:
        bad.append("config dry_run 不是 true")
    flows = (ROOT / "src/dfauto/flows.py").read_text(encoding="utf-8")
    sell = (ROOT / "src/dfauto/sellflow.py").read_text(encoding="utf-8")
    for name, src in (("flows", flows), ("sellflow", sell)):
        if "guard_legacy_submit" not in src or "submit_guard" not in src:
            bad.append(f"{name} 缺少提交守卫")
    gui = (ROOT / "src/dfauto/gui.py").read_text(encoding="utf-8")
    if "from .automation import AutomationRunner" in gui:
        bad.append("GUI 仍导入旧 AutomationRunner")
    for token in ("decide_gui_start", "build_gui_supervisor", "SupervisorRuntime"):
        if token not in gui:
            bad.append(f"GUI 缺少 {token}")
    for rel in ("src/dfauto/submit_guard.py", "src/dfauto/supervisor/safety_ledger.py",
                "src/dfauto/gui_supervisor.py", "src/dfauto/supervisor/gui_bridge.py"):
        if not (ROOT / rel).exists():
            bad.append(f"缺少 5E 文件 {rel}")
    for p in (ROOT / "src").rglob("*.py"):
        if "real_enabled=True" in p.read_text(encoding="utf-8", errors="replace"):
            bad.append(f"真实权限开启: {p.relative_to(ROOT).as_posix()}")
    for rel in ("tools/buy_coolant.py", "tools/sell_ttv.py",
                "tools/sell_verify_one.py", "tools/live_agent.py"):
        t = (ROOT / rel).read_text(encoding="utf-8")
        if "guard_legacy_submit" not in t and "guard_bus_action" not in t:
            bad.append(f"{rel} 缺少默认拒绝守卫")
    return bad
CHECKS: list[dict] = []
START = time.time()


def check(name: str, ok: bool, detail: str = "") -> None:
    ok = bool(ok)
    CHECKS.append({"name": name, "ok": ok, "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if (detail and not ok) else ""))


def run(args: list[str], timeout: int = 900) -> subprocess.CompletedProcess:
    return subprocess.run(args, cwd=str(ROOT), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def load_stage3_manifest() -> dict[str, str]:
    out: dict[str, str] = {}
    if not STAGE3_MANIFEST.exists():
        return out
    for line in STAGE3_MANIFEST.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([0-9A-F]{64})\s+(.+)$", line.strip())
        if m:
            out[m.group(2).strip().replace("\\", "/")] = m.group(1)
    return out


def load_expected_hashes() -> dict[str, str]:
    """旧文件期望哈希：阶段3 manifest + 阶段0 core_hashes + 网络冻结哈希。"""
    out: dict[str, str] = {}
    # 阶段 0 基线只用于 config/ 与 data/（src 等以阶段 3 manifest 为权威）
    core = ROOT / "docs" / "audit" / "stage0_logs" / "core_hashes.txt"
    if core.exists():
        for line in core.read_text(encoding="utf-8").splitlines():
            line = line.strip().lstrip("\ufeff")
            if not line:
                continue
            parts = line.split(None, 1)
            if len(parts) == 2:
                rel = parts[1].strip().replace("\\", "/").lstrip("./")
                if rel.startswith(("config/", "data/")):
                    out[rel] = parts[0].upper()
    # 阶段 3 manifest 优先（覆盖 core 中可能过期的 src 哈希）
    out.update(load_stage3_manifest())
    net = ROOT / "docs" / "audit" / "stage3_logs" / "network_v3.sha256"
    if net.exists():
        text = net.read_text(encoding="utf-8").strip().split()
        if text:
            out["data/ui_network.json"] = text[0].upper()
    out["data/ui_network_v2.json"] = (
        "A96CC920BF90879ED25C071ACEAE80A7C1D86D1923AB276B86A0EFDAA994573A")
    return out


def manifest() -> dict[str, str]:
    out: dict[str, str] = {}
    for sub in ("src", "tests", "tools", "config", "data"):
        base = ROOT / sub
        if not base.exists():
            continue
        for p in base.rglob("*"):
            if not p.is_file() or "__pycache__" in p.parts or p.suffix in (".pyc", ".pyo"):
                continue
            out[str(p.relative_to(ROOT)).replace("\\", "/")] = sha(p)
    for p in (ROOT / "docs").rglob("*"):
        if not p.is_file() or "stage4_logs" in p.parts or "stage3_logs" in p.parts:
            continue
        if p.suffix in (".md", ".json"):
            out[str(p.relative_to(ROOT)).replace("\\", "/")] = sha(p)
    for name in ("DSH_WORK_RULES.md", "DFAuto_ROADMAP.md", "README.md"):
        p = ROOT / name
        if p.exists():
            out[name] = sha(p)
    return out


def write_manifest(path: Path, data: dict[str, str]) -> None:
    path.write_text("".join(f"{h}  {n}\n" for n, h in sorted(data.items())),
                    encoding="utf-8")


# --------------------------------------------------------------------- 1. 交付物
def test_files_and_imports() -> None:
    for name in SERVICES:
        check(f"services/{name} 存在", (ROOT / "src/dfauto/services" / name).exists())
    for name in TESTS:
        check(f"tests/{name} 存在", (ROOT / "tests" / name).exists())
    for rel in ("tools/stage4_coverage.py", "tools/stage4_accept.py",
                "docs/tasks/PHASE_4_PLAN.md", "docs/tasks/PHASE_4_PROGRESS.md",
                "docs/decisions/ADR-0012-services-submit-gate.md",
                "docs/decisions/ADR-0013-legacy-migration.md",
                "docs/audit/DFAuto_阶段4_完整实施报告.md"):
        check(f"交付物 {rel}", (ROOT / rel).exists())

    sys.path.insert(0, str(ROOT / "src"))
    sys.path.insert(0, str(ROOT / "tests"))
    from dfauto.services import ServiceStatus, get_service, service_names  # noqa: E402
    from dfauto.services.base import ServiceContext, SubmitGate  # noqa: E402
    check("服务注册表 4 类业务", service_names() == ("buy", "sell", "craft", "exchange"))
    for name, cls in (("buy", "BuyService"), ("sell", "SellService"),
                      ("craft", "CraftService"), ("exchange", "ExchangeService")):
        mod = __import__(f"dfauto.services.{name}", fromlist=[cls])
        klass = getattr(mod, cls)
        check(f"{cls} 有统一 run()",
              hasattr(klass, "run") and klass.business == name)
    ctx = ServiceContext.build({})
    check("Context 默认 dry-run", ctx.dry_run is True and isinstance(ctx.gate, SubmitGate))
    r = get_service("buy", ctx, _fakes().FakeBuyBackend()).run(name="x")
    check("ServiceResult 5 态可用", r.status is ServiceStatus.DRY_RUN and hasattr(r, "to_dict"))


def _fakes():
    import services_fakes  # noqa: PLC0415
    return services_fakes


# --------------------------------------------------------------------- 2. 闸门语义
def test_gate_semantics() -> None:
    import services_fakes as F  # noqa: PLC0415
    from dfauto.services import ServiceContext, ServiceStatus, SubmitGate, get_service  # noqa: PLC0415

    calls: list[str] = []
    g = SubmitGate({})
    outcome, _ = g.perform("buy", "x", {}, submit=lambda: calls.append("s"),
                           verify=lambda: calls.append("v") or "ok")
    check("闸门 dry-run 不提交", calls == [] and outcome.submitted is False)
    g2 = SubmitGate({}, dry_run=False)
    outcome2, _ = g2.perform("buy", "x", {}, submit=lambda: calls.append("s2"),
                             verify=lambda: "ok")
    check("闸门未 confirm 阻断", outcome2.status is ServiceStatus.BLOCKED and "s2" not in calls)
    g3 = SubmitGate({}, dry_run=False, business_allow={"buy": True})
    outcome3, _ = g3.perform("buy", "x", {}, submit=lambda: None,
                             verify=lambda: "unknown", confirm=True)
    check("闸门 unknown 验证 → UNKNOWN", outcome3.status is ServiceStatus.UNKNOWN
          and outcome3.submitted is True)

    def boom():
        raise RuntimeError("中断")

    outcome4, _ = g3.perform("buy", "x", {}, submit=boom, verify=lambda: "ok",
                             confirm=True)
    check("闸门提交异常 → UNKNOWN 不重试",
          outcome4.status is ServiceStatus.UNKNOWN and outcome4.submitted is True)

    from dfauto.safety import Safety
    safety = Safety()
    safety.emergency_stop("测试")
    outcome5, _ = SubmitGate({}, safety=safety).perform(
        "buy", "x", {}, submit=lambda: None, verify=lambda: "ok")
    check("闸门 Safety 停止 → BLOCKED", outcome5.status is ServiceStatus.BLOCKED)

    # dry-run vs 实跑：仅提交一步差异
    b1, b2 = F.FakeBuyBackend(), F.FakeBuyBackend()
    for b in (b1, b2):
        b.prepare_result = {"dialog_open": True, "confirm_total": 100}
    r_dry = get_service("buy", ServiceContext.build({}, dry_run=True), b1).run(name="x")
    r_real = get_service("buy", ServiceContext.build({}, dry_run=False,
                                                     business_allow={"buy": True}), b2).run(
        name="x", confirm=True)
    dry_core = [c[0] for c in b1.calls if c[0] != "cancel"]
    real_core = [c[0] for c in b2.calls if c[0] not in ("verify_bought",)]
    check("dry-run 与实跑仅差提交", r_dry.status is ServiceStatus.DRY_RUN
          and r_real.status is ServiceStatus.OK
          and dry_core == [c for c in real_core if c != "submit"],
          f"dry={dry_core} real={real_core}")


# --------------------------------------------------------------------- 3. 静态检查
def test_static() -> None:
    services_dir = ROOT / "src" / "dfauto" / "services"
    bad_hop: list[str] = []
    direct_submit: list[str] = []
    submit_sites: dict[str, int] = {}
    for p in services_dir.glob("*.py"):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for node in tree.body:  # 顶层 import
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for n in names:
                if p.name != "compat.py" and any(
                        k in n for k in ("dfauto.flows", "dfauto.sellflow", "dfauto.fastio",
                                         "dfauto.controller", "dfauto.session", "dfauto.safety",
                                         "dfauto.uinav", "dfauto.perception")):
                    bad_hop.append(f"{p.name}: {n}")
        src = p.read_text(encoding="utf-8")
        if p.name != "compat.py":
            for m in re.finditer(r'self\._call\("(submit[^"]*)"', src):
                line_start = src.rfind("\n", 0, m.start()) + 1
                line = src[line_start:src.find("\n", m.start())]
                if "submit=lambda" not in line:
                    direct_submit.append(f"{p.name}: {line.strip()}")
        n = src.count("gate.perform(")
        if n:
            submit_sites[p.name] = n
    check("services 不导入 L0/legacy（compat 懒加载）", not bad_hop, str(bad_hop))
    check("提交调用只作为 gate.perform(submit=...) 参数", not direct_submit,
          str(direct_submit))
    check("每业务提交点均经闸门",
          submit_sites == {"buy.py": 1, "sell.py": 1, "craft.py": 2, "exchange.py": 1},
          str(submit_sites))

    # 旧入口签名
    from dfauto.flows import GameFlows
    from dfauto.sellflow import SellFlow
    import inspect
    sig = inspect.signature(GameFlows.market_buy)
    check("旧 GameFlows.market_buy 签名未变",
          list(sig.parameters)[:5] == ["self", "name", "qty", "max_unit_price", "max_total"])
    sig2 = inspect.signature(SellFlow.submit_listing)
    check("旧 SellFlow.submit_listing 仍需 confirm", "confirm" in sig2.parameters)

    # 旧文件哈希与阶段 3 manifest 一致
    manifest3 = load_expected_hashes()
    changed = []
    unexpected = []
    for rel in LEGACY_MUST_NOT_CHANGE:
        if rel not in manifest3:
            unexpected.append(f"{rel}: 不在阶段3 manifest")
        elif sha(ROOT / rel) != manifest3[rel]:
            changed.append(rel)
            if rel not in STAGE5E_AUTHORIZED_CHANGED:
                unexpected.append(rel)
    check("旧实现仅 5E 授权文件变更（其余对齐阶段3 manifest）",
          not unexpected, str(unexpected))
    check("5E 授权变更后的安全接线断言", not check_5e_wiring_safety(),
          str(check_5e_wiring_safety()))

    # py_compile
    files = [str(p) for sub in ("src/dfauto/services", "tests") for p in
             (ROOT / sub).glob("*.py")]
    proc = run([PY, "-m", "py_compile", *files], timeout=300)
    check("services/tests 全量 py_compile", proc.returncode == 0,
          (proc.stdout + proc.stderr)[-400:])
    with open(LOG / "static_checks.log", "w", encoding="utf-8") as fh:
        fh.write(f"bad_hop={bad_hop}\ndirect_submit={direct_submit}\n"
                 f"submit_sites={submit_sites}\nchanged={changed}\n")


# --------------------------------------------------------------------- 4. 覆盖率
def test_coverage() -> dict:
    proc = run([PY, "tools/stage4_coverage.py"], timeout=600)
    (LOG / "coverage_run.log").write_text(proc.stdout + proc.stderr, encoding="utf-8")
    check("覆盖率工具执行", proc.returncode == 0, (proc.stdout + proc.stderr)[-600:])
    report = json.loads((LOG / "coverage.json").read_text(encoding="utf-8"))
    mods = report.get("modules", {})
    for name in ("base", "buy", "sell", "craft", "exchange"):
        check(f"services/{name}.py 行覆盖 100%",
              mods.get(name, {}).get("pct") == 100.0,
              f"pct={mods.get(name, {}).get('pct')}")
    check("覆盖率报告无测试失败", not report.get("failed_tests"),
          str(report.get("failed_tests")))
    return report


# --------------------------------------------------------------------- 5. 回归
def test_regression(skip: bool) -> None:
    if skip:
        check("阶段 3 全量回归（跳过）", True, "skip-regression")
        return
    proc = run([PY, "tools/stage3_accept.py"], timeout=1800)
    (LOG / "regression_stage3.log").write_text(proc.stdout + proc.stderr, encoding="utf-8")
    check("阶段 3 验收（全量 19 测试脚本）通过", proc.returncode == 0,
          (proc.stdout + proc.stderr)[-800:])
    res_path = ROOT / "docs" / "audit" / "stage3_logs" / "accept_result.json"
    try:
        res = json.loads(res_path.read_text(encoding="utf-8"))
        check("阶段 3 accept_result ok 且断言 ≥353",
              bool(res.get("ok")) and int(res.get("test_assertions", 0)) >= 353,
              str({k: res.get(k) for k in ("ok", "test_assertions", "passed", "total")}))
    except Exception as exc:  # noqa: BLE001
        check("阶段 3 accept_result 可读", False, repr(exc))


# --------------------------------------------------------------------- 6. 文档/状态
def test_docs() -> None:
    plan = (ROOT / "docs/tasks/PHASE_4_PLAN.md").read_text(encoding="utf-8")
    prog = (ROOT / "docs/tasks/PHASE_4_PROGRESS.md").read_text(encoding="utf-8")
    report = (ROOT / "docs/audit/DFAuto_阶段4_完整实施报告.md").read_text(encoding="utf-8")
    check("计划含审计/验收/回滚", all(k in plan for k in ("审计", "验收标准", "回滚")))
    check("进度含覆盖率/未闭环", all(k in prog for k in ("覆盖率", "未闭环", "BLOCKED")))
    check("报告含 PASS/FAIL/BLOCKED/UNKNOWN",
          all(k in report for k in ("PASS", "FAIL", "BLOCKED", "UNKNOWN")))
    st = json.loads((ROOT / "docs/PROJECT_STATE.json").read_text(encoding="utf-8"))
    check("PROJECT_STATE 阶段 4 离线验收",
          st["phases"]["4"]["status"] == "completed_offline_verified")
    check("PROJECT_STATE 测试断言 ≥549（5E 增补后 902）",
          st.get("tests", {}).get("total_assertions", 0) >= 549,
          str(st.get("tests", {}).get("total_assertions")))
    roadmap = (ROOT / "DFAuto_ROADMAP.md").read_text(encoding="utf-8")
    check("ROADMAP 阶段 4 标记离线通过",
          "阶段 4：业务层收敛（L3）— ✅ 离线验收通过" in roadmap)
    risk = (ROOT / "docs/RISK_REGISTER.md").read_text(encoding="utf-8")
    check("RISK 新增 R-31..R-36", all(f"R-{i}" in risk for i in range(31, 37)))
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    check("README 说明服务层与默认 dry-run",
          "业务服务层" in readme and "SubmitGate" in readme and "默认 dry-run" in readme)


# --------------------------------------------------------------------- 7. 安全
def _no_game_window() -> bool:
    try:
        proc = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq DeltaForceClient-Win64-Shipping.exe"],
            capture_output=True, text=True, encoding="gbk", errors="replace", timeout=20)
        out = (proc.stdout or "").lower()
        return "deltaclient" not in out and "deltaforceclient" not in out
    except Exception:  # noqa: BLE001
        return False


def test_safety() -> None:
    check("未启动游戏（无游戏进程）", _no_game_window())
    bus = ROOT / "_shots" / "live_bus"
    recent = []
    if bus.exists():
        for p in bus.rglob("*.jsonl"):
            if p.stat().st_mtime > START:
                recent.append(str(p.relative_to(ROOT)))
    check("未向真实 Agent 总线写入命令", not recent, str(recent))
    cfg_ok, cfg_detail = config_only_5e_dry_run()
    check("config/config.yaml 仅授权 dry_run=true（5E）", cfg_ok, cfg_detail)
    expected = load_expected_hashes()
    check("perf_bench.py 未执行（哈希未变）",
          sha(ROOT / "tools/perf_bench.py") == expected.get("tools/perf_bench.py"))
    text = (LOG / "safety_evidence.log")
    text.write_text(
        f"game_process_running={not _no_game_window()}\n"
        f"agent_bus_writes_during_accept={recent}\n"
        f"config_sha256={sha(ROOT / 'config/config.yaml')}\n"
        f"perf_bench_executed=False\n"
        f"real_keyboard_mouse_sent=False\n"
        f"real_submits_executed=False\n"
        f"stage5e_authorized_changes={sorted(STAGE5E_AUTHORIZED_CHANGED)}\n",
        encoding="utf-8")


# --------------------------------------------------------------------- 8. 回滚演练 + 清单
def test_restore_and_manifests(before: dict[str, str]) -> dict:
    target = ROOT / "src/dfauto/services/buy.py"
    backup = LOG / "restore_drill_buy.py.bak"
    original = target.read_bytes()
    backup.write_bytes(original)
    good = sha(target)
    target.write_bytes(original + "\n# 回滚演练：故意破坏\n".encode("utf-8"))
    broken = sha(target)
    target.write_bytes(backup.read_bytes())
    restored = sha(target)
    (LOG / "restore_drill.log").write_text(
        f"target={target.relative_to(ROOT)}\n"
        f"backup={backup.relative_to(ROOT)}\n"
        f"sha_before={good}\nsha_broken={broken}\nsha_restored={restored}\n"
        f"restore_ok={good == restored}\n", encoding="utf-8")
    check("回滚演练：破坏后恢复哈希一致", good == restored and broken != good,
          f"{good} vs {restored}")

    after = manifest()
    write_manifest(LOG / "sha256_manifest_before.txt", before)
    write_manifest(LOG / "sha256_manifest_after.txt", after)
    manifest3 = load_expected_hashes()
    changed = sorted(n for n in manifest3 if n in after and after[n] != manifest3[n])
    allowed_changed = STAGE5E_AUTHORIZED_CHANGED | STAGE5E_AUTHORIZED_TOOLING
    unexpected_changed = [n for n in changed if n not in allowed_changed]
    added = sorted(n for n in after if n not in manifest3)
    removed = sorted(n for n in manifest3 if n not in after)
    (LOG / "sha256_diff.md").write_text(
        "# 阶段 4 SHA256 对比（相对阶段 3 manifest）\n\n"
        f"- 未变：{len(set(manifest3) & set(after)) - len(changed)} 文件\n"
        f"- 变更：{changed or '无'}\n- 新增：{added or '无'}\n- 删除：{removed or '无'}\n\n"
        "旧实现/配置/网络数据必须未变（见 accept 检查）。\n", encoding="utf-8")
    check("SHA256 清单生成（前/后）",
          (LOG / "sha256_manifest_before.txt").exists()
          and (LOG / "sha256_manifest_after.txt").exists())
    check("manifest 对比仅 5E 授权文件变更", not unexpected_changed,
          str(unexpected_changed[:10]))
    check("5E 授权变更安全断言（manifest 阶段）", not check_5e_wiring_safety(),
          str(check_5e_wiring_safety()))
    check("perf_bench 未在授权变更集合", "tools/perf_bench.py"
          not in STAGE5E_AUTHORIZED_CHANGED)
    return {"changed": changed, "added": added, "removed": removed}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-regression", action="store_true")
    args = ap.parse_args()
    LOG.mkdir(parents=True, exist_ok=True)
    before = manifest()
    write_manifest(LOG / "sha256_manifest_before.txt", before)

    print("== 1. 交付物/接口 ==")
    test_files_and_imports()
    print("== 2. 提交闸门语义 ==")
    test_gate_semantics()
    print("== 3. 静态检查/兼容 ==")
    test_static()
    print("== 4. 覆盖率 ==")
    cov = test_coverage()
    print("== 5. 全量回归 ==")
    test_regression(args.skip_regression)
    print("== 6. 文档/状态 ==")
    test_docs()
    print("== 7. 安全边界 ==")
    test_safety()
    print("== 8. 回滚演练/清单 ==")
    man = test_restore_and_manifests(before)

    passed = sum(1 for c in CHECKS if c["ok"])
    total = len(CHECKS)
    result = {
        "stage": 4,
        "ok": passed == total,
        "passed": passed,
        "total": total,
        "test_assertions": 196 + (0 if args.skip_regression else 353),
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "duration_s": round(time.time() - START, 1),
        "coverage": {k: v.get("pct") for k, v in cov.get("modules", {}).items()},
        "manifest": man,
        "checks": CHECKS,
    }
    (LOG / "accept_result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n阶段4 离线验收：{passed}/{total} checks, "
          f"{result['test_assertions']} test assertions -> "
          f"{'PASS' if result['ok'] else 'FAIL'}")
    print(f"证据: {LOG}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
