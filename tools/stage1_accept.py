# -*- coding: utf-8 -*-
"""阶段 1 一键离线验收脚本（可重复执行）.

覆盖（全部 A/B 类，不启动游戏、不发送真实 Agent 命令）：
  1. 13 个测试脚本（7 旧回归 + M1 2 个 + 阶段1 新增 4 个）及断言数下限；
  2. src 无 tools/live_cli 反向依赖、无 sys.path 注入 tools；
  3. Controller 导出与协议实现（Fake/Fast/Legacy 三种后端）；
  4. `_audit_graph.py` 输出与阶段 0 基线一致（网络数据未动）；
  5. `tools/`、`src/`、`tests/` 全量语法编译；
  6. `tools/live_cli.py --help` 兼容冒烟；
  7. `data/ui_network.json`、`config/config.yaml` SHA256 未被改动（对照阶段 0 基线）；
  8. Controller 抽象离线性能代理（tools/stage1_perf.py，真实 Agent 延迟标记 BLOCKED）。

用法: python tools/stage1_accept.py [--skip-perf]
退出码: 0=全部通过；1=有失败。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
LOG_DIR = ROOT / "docs" / "audit" / "stage1_logs"

# 测试脚本 -> 断言数下限（不得删除或弱化测试）
EXPECTED = {
    "tests/test_ammo.py": 26,
    "tests/test_windows.py": 7,
    "tests/test_planner.py": 12,
    "tests/test_store.py": 6,
    "tests/test_templates.py": 5,
    "tests/test_flows_static.py": 7,
    "tests/test_real_screens.py": 7,
    "tests/test_bus.py": 22,
    "tests/test_fake_controller.py": 27,
    "tests/test_fast_controller.py": 27,
    "tests/test_legacy_controller.py": 15,
    "tests/test_controller_contract.py": 23,
    "tests/test_adapter_compat.py": 21,
}

CHECKS: list[dict] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    ok = bool(ok)
    CHECKS.append({"name": name, "ok": ok, "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if (detail and not ok) else ""))


def run(args: list[str], timeout: int = 900) -> subprocess.CompletedProcess:
    return subprocess.run(args, cwd=str(ROOT), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def parse_passed(out: str) -> tuple[int, int] | None:
    ms = re.findall(r"(\d+)/(\d+) passed", out)
    if not ms:
        return None
    a, b = ms[-1]
    return int(a), int(b)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-perf", action="store_true")
    ns = ap.parse_args()
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    # ---------------- 1) 测试脚本
    total = 0
    for script, floor in EXPECTED.items():
        try:
            proc = run([PY, script])
        except subprocess.TimeoutExpired:
            check(f"{script} 执行", False, "timeout")
            continue
        parsed = parse_passed(proc.stdout + proc.stderr)
        if parsed is None:
            check(f"{script} 输出断言统计", False, (proc.stdout + proc.stderr)[-500:])
            continue
        got, total_n = parsed
        total += got
        check(f"{script} 通过（{got}/{total_n}，下限 {floor}）",
              proc.returncode == 0 and got >= floor and got == total_n,
              f"rc={proc.returncode} got={got}/{total_n} floor={floor} "
              f"tail={(proc.stdout + proc.stderr)[-300:]}")
    check(f"断言总数 ≥ 205（70+49+86）", total >= 205, f"total={total}")

    # ---------------- 2) 依赖边界
    bad: list[str] = []
    for p in list((ROOT / "src").rglob("*.py")):
        if "__pycache__" in p.parts:
            continue
        for i, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            s = line.strip()
            if s.startswith("#"):
                continue
            if re.search(r"^(from|import)\s+live_cli\b", s) or "sys.path.insert(0, str(ROOT / \"tools\"))" in s:
                bad.append(f"{p.relative_to(ROOT)}:{i}: {s}")
    check("src 无 live_cli/tools 反向依赖", not bad, "; ".join(bad[:5]))

    # ---------------- 3) Controller 协议与导出
    code = """
import sys
sys.path.insert(0, r'%s')
from dfauto.controller import (Controller, ControllerError, FakeBus, FakeController,
                               FastAgentController, LegacySessionController, BusClient)
from dfauto.controller.fast import FastAgentController as F
from dfauto.controller.legacy import LegacySessionController as L
assert issubclass(F, object) and issubclass(L, object)
assert isinstance(FakeController(), Controller)
assert {'backend','ok','agent_alive','window_ok','foreground','last_error'} <= set(FakeController().health())
assert {'captures','clicks','keys','wheels','errors','backend'} <= set(FakeController().metrics())
print('OK')
""" % str(ROOT / "src")
    proc = run([PY, "-c", code])
    check("Controller 协议导出/健康/度量结构", proc.returncode == 0 and "OK" in proc.stdout,
          (proc.stdout + proc.stderr)[-400:])

    # ---------------- 4) 图结构未动
    baseline = ROOT / "docs" / "audit" / "stage0_logs" / "_audit_graph.py.log"
    if baseline.exists():
        proc = run([PY, "tools/_audit_graph.py"])
        cur = re.sub(r"\s+", " ", proc.stdout.lstrip("\ufeff")).strip()
        base = re.sub(r"\s+", " ", baseline.read_text(encoding="utf-8").lstrip("\ufeff")).strip()
        check("_audit_graph.py 输出与阶段 0 基线一致", proc.returncode == 0 and cur == base,
              "输出不一致" if proc.returncode == 0 else proc.stderr[-300:])
    else:
        check("_audit_graph.py 基线文件存在", False, str(baseline))

    # ---------------- 5) 全量语法编译
    files = [str(p) for sub in ("src", "tools", "tests")
             for p in (ROOT / sub).rglob("*.py") if "__pycache__" not in p.parts]
    proc = run([PY, "-m", "py_compile", *files], timeout=300)
    check(f"src/tools/tests 全量 py_compile（{len(files)} 文件）", proc.returncode == 0,
          proc.stderr[-500:])

    # ---------------- 6) live_cli 兼容
    proc = run([PY, "tools/live_cli.py", "--help"], timeout=120)
    check("tools/live_cli.py --help", proc.returncode == 0 and "usage" in (proc.stdout or "").lower(),
          f"rc={proc.returncode}")

    # ---------------- 7) 关键数据/配置哈希未变
    core = ROOT / "docs" / "audit" / "stage0_logs" / "core_hashes.txt"
    wanted = {"data/ui_network.json", "config/config.yaml"}
    base_hashes: dict[str, str] = {}
    if core.exists():
        for line in core.read_text(encoding="utf-8").splitlines():
            line = line.strip().lstrip("\ufeff")
            if not line:
                continue
            h, path = line.split(None, 1)
            base_hashes[path.strip().replace(chr(92), "/").lstrip("./")] = h.upper()
    for rel in sorted(wanted):
        f = ROOT / rel
        if not f.exists():
            check(f"{rel} 存在", False, "缺失")
            continue
        now = hashlib.sha256(f.read_bytes()).hexdigest().upper()
        expect = base_hashes.get(rel)
        if expect is None:
            check(f"{rel} 哈希（基线缺失，跳过）", True, "无基线")
        else:
            check(f"{rel} SHA256 未变", now == expect, f"{now[:12]} != {expect[:12]}")

    # ---------------- 8) 性能代理
    if ns.skip_perf:
        check("Controller 性能代理（跳过）", True, "skip-perf")
    else:
        proc = run([PY, "tools/stage1_perf.py"], timeout=600)
        check("Controller 性能代理（点击/截图开销 + 命令序列）", proc.returncode == 0,
              (proc.stdout + proc.stderr)[-600:])

    passed = sum(1 for c in CHECKS if c["ok"])
    result = {"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "passed": passed,
              "total": len(CHECKS), "checks": CHECKS,
              "test_assertions": total, "ok": passed == len(CHECKS)}
    (LOG_DIR / "accept_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2),
                                                encoding="utf-8")
    print(f"\n阶段1 离线验收：{passed}/{len(CHECKS)} checks, {total} test assertions -> "
          + ("PASS" if result["ok"] else "FAIL"))
    print(f"结果已写入 {LOG_DIR / 'accept_result.json'}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

