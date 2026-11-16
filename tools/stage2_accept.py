# -*- coding: utf-8 -*-
"""阶段 2 一键离线验收（可重复执行）.

覆盖：
  1. 16 个测试脚本（7 旧回归 + 2 M1 + 4 阶段1 + 3 阶段2）与断言数下限（共 302）；
  2. src 无 tools/live_cli 反向依赖；业务模块直接 OCR/模板调用 = 0；
  3. `cv2.matchTemplate` 仅存在于 perception.py（统一模板匹配入口）；
  4. 命名 ROI 识别不计入整帧识别（隐式整帧次数 = 0），显式 roi="full" 才计数；
  5. 感知数据与源同步（perception_migrate.py --check）；
  6. 视觉样本库完整性（fixtures SHA256 与索引一致）；
  7. 阶段 1 不变量：Controller 导出/health/metrics、`_audit_graph.py` 与阶段 0 一致、
     全量 py_compile、`live_cli --help`、config.yaml/ui_network.json SHA256 未变；
  8. 性能/准确性代理（tools/stage2_perf.py：ROI 耗时降幅≥30%、整帧次数=0、准确性不退化）；
  9. legacy=True 回退路径与旧 Ocr 完全一致（子进程验证）。

用法: python tools/stage2_accept.py [--skip-perf]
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
LOG_DIR = ROOT / "docs" / "audit" / "stage2_logs"

EXPECTED = {
    # 旧回归（70）
    "tests/test_ammo.py": 26,
    "tests/test_windows.py": 7,
    "tests/test_planner.py": 12,
    "tests/test_store.py": 6,
    "tests/test_templates.py": 5,
    "tests/test_flows_static.py": 7,
    "tests/test_real_screens.py": 7,
    # M1（49）
    "tests/test_bus.py": 22,
    "tests/test_fake_controller.py": 27,
    # 阶段 1（86）
    "tests/test_fast_controller.py": 27,
    "tests/test_legacy_controller.py": 15,
    "tests/test_controller_contract.py": 23,
    "tests/test_adapter_compat.py": 21,
    # 阶段 2（97）
    "tests/test_perception.py": 33,
    "tests/test_vision_regression.py": 45,
    "tests/test_perception_compat.py": 19,
}
TOTAL_FLOOR = sum(EXPECTED.values())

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
    return (int(ms[-1][0]), int(ms[-1][1])) if ms else None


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
    check(f"断言总数 ≥ {TOTAL_FLOOR}", total >= TOTAL_FLOOR, f"total={total}")

    # ---------------- 2) 依赖边界 / 业务直接调用
    bad: list[str] = []
    for p in list((ROOT / "src").rglob("*.py")):
        if "__pycache__" in p.parts:
            continue
        for i, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            s = line.strip()
            if s.startswith("#"):
                continue
            if re.search(r"^(from|import)\s+live_cli\b", s) or 'sys.path.insert(0, str(ROOT / "tools"))' in s:
                bad.append(f"{p.relative_to(ROOT)}:{i}: {s}")
    check("src 无 live_cli/tools 反向依赖", not bad, "; ".join(bad[:5]))

    biz = ("flows.py", "automation.py", "sellflow.py", "planner.py", "gui.py", "app.py", "session.py")
    direct: list[str] = []
    pattern = re.compile(r"\bOcr\(|RapidOCR\(|Templates\(|matchTemplate\(")
    for name in biz:
        f = ROOT / "src" / "dfauto" / name
        for i, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if pattern.search(line) and not line.strip().startswith("#"):
                direct.append(f"{name}:{i}: {line.strip()}")
    check("业务模块直接 OCR/模板调用 = 0", not direct, "; ".join(direct[:5]))

    raw_sites = []
    for p in list((ROOT / "src").rglob("*.py")):
        if "__pycache__" in p.parts:
            continue
        for i, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if "cv2.matchTemplate(" in line and not line.strip().startswith("#"):
                raw_sites.append(f"{p.relative_to(ROOT).as_posix()}:{i}")
    check("cv2.matchTemplate 仅 perception.py 一处",
          len(raw_sites) == 1 and raw_sites[0].startswith("src/dfauto/perception.py:"),
          str(raw_sites))

    # ---------------- 3) 隐式整帧识别 = 0（子进程验证）
    code = """
import sys
sys.path.insert(0, r'%s')
import cv2
from dfauto import perception as P
img = cv2.imread(r'%s')
p = P.Perception()
p.ocr(img, roi='sell.form', scale=1.5, use_cache=False)
p.ocr(img, roi='sell.form', scale=1.5, use_cache=False)
m = p.metrics()
assert m['full_frame_calls'] == 0, m
assert m['roi_ocr_calls'] == 2, m
print('OK', m['full_frame_calls'], m['roi_ocr_calls'])
""" % (str(ROOT / "src"), str(ROOT / "tests/fixtures/screens/sell_page_0515.png"))
    proc = run([PY, "-c", code])
    check("命名 ROI 识别：隐式整帧次数=0", proc.returncode == 0 and "OK" in proc.stdout,
          (proc.stdout + proc.stderr)[-300:])

    # ---------------- 4) 数据迁移同步 / 样本库完整性
    proc = run([PY, "tools/perception_migrate.py", "--check"], timeout=120)
    check("感知数据与源同步", proc.returncode == 0 and "PASS" in (proc.stdout or ""),
          (proc.stdout + proc.stderr)[-300:])
    idx_path = ROOT / "tests" / "fixtures" / "screens" / "index.json"
    if idx_path.exists():
        idx = json.loads(idx_path.read_text(encoding="utf-8"))
        bad_sha = []
        for scr in idx["screens"]:
            f = idx_path.parent / scr["file"]
            if not f.exists() or hashlib.sha256(f.read_bytes()).hexdigest().upper() != scr["sha256"]:
                bad_sha.append(scr["file"])
        check(f"视觉样本库完整（{len(idx['screens'])} 张，SHA256 一致）", not bad_sha, str(bad_sha))
        check("缺失样本页面标记 UNKNOWN",
              bool(idx["unknown_pages"]["ui_map_screens_without_fixture"]))
    else:
        check("视觉样本库索引存在", False, str(idx_path))

    # ---------------- 5) 阶段 1 不变量
    core = ROOT / "docs" / "audit" / "stage0_logs" / "core_hashes.txt"
    base_hashes: dict[str, str] = {}
    if core.exists():
        for line in core.read_text(encoding="utf-8").splitlines():
            line = line.strip().lstrip("\ufeff")
            if not line:
                continue
            h, path = line.split(None, 1)
            base_hashes[path.strip().replace(chr(92), "/").lstrip("./")] = h.upper()
    for rel in ("config/config.yaml", "data/ui_network.json"):
        f = ROOT / rel
        now = hashlib.sha256(f.read_bytes()).hexdigest().upper() if f.exists() else ""
        expect = base_hashes.get(rel)
        check(f"{rel} SHA256 未变", bool(expect) and now == expect,
              f"{now[:12]} vs {expect[:12] if expect else None}")

    baseline = ROOT / "docs" / "audit" / "stage0_logs" / "_audit_graph.py.log"
    if baseline.exists():
        proc = run([PY, "tools/_audit_graph.py"])
        cur = re.sub(r"\s+", " ", proc.stdout.lstrip("\ufeff")).strip()
        base = re.sub(r"\s+", " ", baseline.read_text(encoding="utf-8").lstrip("\ufeff")).strip()
        check("_audit_graph.py 输出与阶段 0 基线一致", proc.returncode == 0 and cur == base,
              "输出不一致" if proc.returncode == 0 else proc.stderr[-300:])
    else:
        check("_audit_graph.py 基线存在", False, str(baseline))

    files = [str(p) for sub in ("src", "tools", "tests")
             for p in (ROOT / sub).rglob("*.py") if "__pycache__" not in p.parts]
    proc = run([PY, "-m", "py_compile", *files], timeout=300)
    check(f"src/tools/tests 全量 py_compile（{len(files)} 文件）", proc.returncode == 0,
          proc.stderr[-500:])

    proc = run([PY, "tools/live_cli.py", "--help"], timeout=120)
    check("tools/live_cli.py --help", proc.returncode == 0 and "usage" in (proc.stdout or "").lower(),
          f"rc={proc.returncode}")

    code = """
import sys
sys.path.insert(0, r'%s')
from dfauto.controller import Controller, FakeController, FastAgentController, LegacySessionController
assert isinstance(FakeController(), Controller)
assert {'backend','ok','agent_alive','window_ok','foreground','last_error'} <= set(FakeController().health())
assert {'captures','clicks','keys','wheels','errors','backend'} <= set(FakeController().metrics())
print('OK')
""" % str(ROOT / "src")
    proc = run([PY, "-c", code])
    check("Controller 协议/health/metrics 不变量", proc.returncode == 0 and "OK" in proc.stdout,
          (proc.stdout + proc.stderr)[-300:])

    # ---------------- 6) legacy=True 回退一致性
    code = """
import sys
sys.path.insert(0, r'%s')
import cv2
from dfauto import perception as P
img = cv2.imread(r'%s')
roi = (0.53, 0.26, 0.80, 0.69)
a = P.legacy_ocr().read(img, roi=roi, scale=1.5)
b = P.Perception(legacy=True).ocr(img, roi=roi, scale=1.5)
assert [x.text for x in a] == [x.text for x in b], (len(a), len(b))
print('OK', len(a))
""" % (str(ROOT / "src"), str(ROOT / "tests/fixtures/screens/sell_page_0515.png"))
    proc = run([PY, "-c", code])
    check("legacy=True 回退与旧 Ocr 一致", proc.returncode == 0 and "OK" in proc.stdout,
          (proc.stdout + proc.stderr)[-300:])

    # ---------------- 7) 性能/准确性
    perf = None
    if ns.skip_perf:
        check("性能/准确性代理（跳过）", True, "skip-perf")
    else:
        proc = run([PY, "tools/stage2_perf.py"], timeout=600)
        check("性能/准确性代理（ROI 降幅≥30%、整帧=0、准确性不退化）", proc.returncode == 0,
              (proc.stdout + proc.stderr)[-800:])
        perf_path = LOG_DIR / "perf_stage2.json"
        if perf_path.exists():
            perf = json.loads(perf_path.read_text(encoding="utf-8"))
            check("性能结果：整帧识别次数=0", perf["counts"]["full_frame_calls"] == 0,
                  str(perf["counts"]))

    passed = sum(1 for c in CHECKS if c["ok"])
    result = {"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "passed": passed,
              "total": len(CHECKS), "test_assertions": total, "ok": passed == len(CHECKS),
              "checks": CHECKS, "perf": perf}
    (LOG_DIR / "accept_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2),
                                                encoding="utf-8")
    print(f"\n阶段2 离线验收：{passed}/{len(CHECKS)} checks, {total} test assertions -> "
          + ("PASS" if result["ok"] else "FAIL"))
    print(f"结果已写入 {LOG_DIR / 'accept_result.json'}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
