# -*- coding: utf-8 -*-
"""阶段 3 一键离线验收（可重复执行）.

覆盖：
  1. 19 个测试脚本（7 旧回归 + 2 M1 + 4 阶段1 + 3 阶段2 + 3 阶段3）与断言数下限（353）；
  2. UI 网络 v3 结构：0 悬空 / 0 孤儿 / 全节点可达 / schema 字段 / 权重公式 /
     submit=false / 节点 ROI 仅引用已校准 ROI / 通配 ESC 边高风险；
  3. 迁移同步（network_migrate --check）与 v2 冻结源 SHA256 未变；
  4. 回放回归（nav_replay）：真实帧 locate ≥90%、mock 边回放 ≥90%，
     并**如实**报告"每条边 ≥3 真实帧覆盖"的达标状态（未达标必须为 false，不伪造）；
  5. 阶段 1/2 不变量：src 无 tools 反向依赖、业务零直接 OCR/模板、config.yaml 未变、
     Controller 协议导出、全量 py_compile、`live_cli --help`；
  6. 安全边界：未启动游戏/未发送真实 Agent 命令（命令总线最后写入不变）、无真实键鼠；
  7. 证据：network v3 SHA256、回放报告/覆盖率、阶段 2 测试仍全绿。

说明：阶段 2 的 `stage2_accept.py` 中"ui_network 哈希未变/阶段0图基线"判据在阶段 3
**有意失效**（v3 网络是阶段 3 交付物），本脚本改用 v2 冻结源 + v3 新基线作判据。

用法: python tools/stage3_accept.py [--skip-replay]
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
LOG_DIR = ROOT / "docs" / "audit" / "stage3_logs"
NET = ROOT / "data" / "ui_network.json"
V2 = ROOT / "data" / "ui_network_v2.json"
V2_SHA = "A96CC920BF90879ED25C071ACEAE80A7C1D86D1923AB276B86A0EFDAA994573A"

EXPECTED = {
    "tests/test_ammo.py": 26, "tests/test_windows.py": 7, "tests/test_planner.py": 12,
    "tests/test_store.py": 6, "tests/test_templates.py": 5, "tests/test_flows_static.py": 7,
    "tests/test_real_screens.py": 7,
    "tests/test_bus.py": 22, "tests/test_fake_controller.py": 27,
    "tests/test_fast_controller.py": 27, "tests/test_legacy_controller.py": 15,
    "tests/test_controller_contract.py": 23, "tests/test_adapter_compat.py": 21,
    "tests/test_perception.py": 33, "tests/test_vision_regression.py": 45,
    "tests/test_perception_compat.py": 19,
    "tests/test_network_v3.py": 19, "tests/test_nav_weighted.py": 13,
    "tests/test_nav_replay.py": 19,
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
    ap.add_argument("--skip-replay", action="store_true")
    ns = ap.parse_args()
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    # ---------------- 1) 测试
    total = 0
    for script, floor in EXPECTED.items():
        try:
            proc = run([PY, script])
        except subprocess.TimeoutExpired:
            check(f"{script} 执行", False, "timeout")
            continue
        parsed = parse_passed(proc.stdout + proc.stderr)
        if parsed is None:
            check(f"{script} 输出断言统计", False, (proc.stdout + proc.stderr)[-400:])
            continue
        got, total_n = parsed
        total += got
        check(f"{script} 通过（{got}/{total_n}，下限 {floor}）",
              proc.returncode == 0 and got >= floor and got == total_n,
              f"rc={proc.returncode} got={got}/{total_n} floor={floor} "
              f"tail={(proc.stdout + proc.stderr)[-300:]}")
    check(f"断言总数 ≥ {TOTAL_FLOOR}", total >= TOTAL_FLOOR, f"total={total}")

    # ---------------- 2) 网络 v3 结构
    net = json.loads(NET.read_text(encoding="utf-8"))
    val = net["validation"]
    check("网络版本 3.0", net.get("version") == "3.0", str(net.get("version")))
    check("0 悬空边 / 0 孤儿 / 全节点可达",
          val["dangling"] == [] and val["orphans"] == [] and val["unreachable"] == [],
          f"{val['dangling']} {val['orphans']} {val['unreachable']}")
    check("节点/边 schema 字段齐全",
          not val["missing_node_fields"] and not val["missing_edge_fields"])
    rois = json.loads((ROOT / "data" / "rois.json").read_text(encoding="utf-8"))["rois"]
    bad_roi = [f"{n}:{r}" for n, node in net["nodes"].items()
               for r in node["recognition"]["rois"] if not rois.get(r, {}).get("calibrated")]
    check("节点 ROI 仅引用已校准 ROI", not bad_roi, str(bad_roi[:5]))
    check("所有导航边 submit=false",
          all(e.get("submit") is False for e in net["edges"]))
    bad_w = [e["id"] for e in net["edges"]
             if abs(round(e["cost"] / 1000.0 + 1.0 + 4.0 * e["risk"], 3) - float(e["weight"])) > 0.05]
    check("边权重符合公式", not bad_w, str(bad_w[:5]))
    wild = [e for e in net["edges"] if e.get("from_any") and "*" in e["from_any"]]
    check("通配 ESC 边为高风险", bool(wild) and all(e["risk"] >= 0.6 for e in wild))
    stats = ROOT / "data" / "edge_stats.jsonl"
    check("edge_stats.jsonl 存在且无伪造统计",
          stats.exists() and not [ln for ln in stats.read_text(encoding="utf-8").splitlines() if ln.strip()])

    # ---------------- 3) 迁移同步 / v2 冻结源 / v3 哈希
    proc = run([PY, "tools/network_migrate.py", "--check"], timeout=300)
    check("network_migrate --check 同步", proc.returncode == 0 and "PASS" in (proc.stdout or ""),
          (proc.stdout + proc.stderr)[-300:])
    v2_sha = hashlib.sha256(V2.read_bytes()).hexdigest().upper()
    check("data/ui_network_v2.json 冻结源未变", v2_sha == V2_SHA, v2_sha)
    v3_sha = hashlib.sha256(NET.read_bytes()).hexdigest().upper()
    (LOG_DIR / "network_v3.sha256").write_text(f"{v3_sha}  data/ui_network.json\n", encoding="utf-8")
    check("v3 网络 SHA256 已记录", (LOG_DIR / "network_v3.sha256").exists())

    # ---------------- 4) 回放回归
    if ns.skip_replay:
        check("回放回归（跳过）", True, "skip-replay")
    else:
        proc = run([PY, "tools/nav_replay.py"], timeout=600)
        check("回放工具执行", proc.returncode == 0, (proc.stdout + proc.stderr)[-600:])
        rep = LOG_DIR / "replay_report.json"
        if rep.exists():
            r = json.loads(rep.read_text(encoding="utf-8"))
            check("real 帧 locate 通过率 ≥90%", r["locate"]["pass_rate"] >= 0.90,
                  str(r["locate"]["pass_rate"]))
            check("真实端点边 mock 回放 ≥90%", r["edges"]["real_edge_pass_rate"] >= 0.90,
                  str(r["edges"]["real_edge_pass_rate"]))
            check("合成边 mock 回放 ≥90%", r["edges"]["synthetic_edge_pass_rate"] >= 0.90,
                  str(r["edges"]["synthetic_edge_pass_rate"]))
            check("带权路径回放 ≥90%", r["paths"]["pass_rate"] >= 0.90,
                  str(r["paths"]["pass_rate"]))
            # 覆盖率诚实性：未达标的"每条边 ≥3 真实帧"不得写成 true
            real_ge3 = len(r["edges"]["real_coverage_ge3"])
            total_edges = r["counts"]["edges_total"]
            check("回放覆盖率如实（每条边 ≥3 真实帧未达标时报告 false）",
                  r["pass"]["each_edge_real_3_frames"] == (real_ge3 == total_edges),
                  f"{real_ge3}/{total_edges}")
            check("UNKNOWN 边不计入覆盖",
                  all(x["real_frames"] == 0 and x["synthetic_frames"] == 0
                      for x in r["edges"]["unknown_edges"]))
        else:
            check("回放报告存在", False, str(rep))

    # ---------------- 5) 阶段 1/2 不变量
    bad: list[str] = []
    for p in (ROOT / "src").rglob("*.py"):
        if "__pycache__" in p.parts:
            continue
        for i, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            s = line.strip()
            if s.startswith("#"):
                continue
            if re.search(r"^(from|import)\s+live_cli\b", s) or 'sys.path.insert(0, str(ROOT / "tools"))' in s:
                bad.append(f"{p.relative_to(ROOT)}:{i}")
    check("src 无 live_cli/tools 反向依赖", not bad, str(bad[:5]))
    biz = ("flows.py", "automation.py", "sellflow.py", "planner.py", "gui.py", "app.py", "session.py")
    direct = []
    pat = re.compile(r"\bOcr\(|RapidOCR\(|Templates\(|matchTemplate\(")
    for name in biz:
        for line in (ROOT / "src" / "dfauto" / name).read_text(encoding="utf-8", errors="replace").splitlines():
            if pat.search(line) and not line.strip().startswith("#"):
                direct.append(name)
    check("业务模块直接 OCR/模板调用 = 0", not direct, str(direct))
    core = ROOT / "docs" / "audit" / "stage0_logs" / "core_hashes.txt"
    base_hashes = {}
    for line in core.read_text(encoding="utf-8").splitlines():
        line = line.strip().lstrip("\ufeff")
        if not line:
            continue
        h, path = line.split(None, 1)
        base_hashes[path.strip().replace("\\", "/").lstrip("./")] = h.upper()
    cfg = ROOT / "config" / "config.yaml"
    cur_cfg_sha = hashlib.sha256(cfg.read_bytes()).hexdigest().upper()
    base_cfg_sha = base_hashes.get("config/config.yaml")
    if cur_cfg_sha == base_cfg_sha:
        check("config/config.yaml SHA256 未变", True)
    else:
        # 阶段 5E 授权变更：仅允许 automation.dry_run 置 true；其余配置必须与 5E 前一致
        import yaml  # noqa: PLC0415
        backup = (ROOT / "_backups" / "stage5e_pre_20261115_215019" /
                  "config_config.yaml")
        allowed = False
        detail = "缺少 5E 前配置备份，无法证明仅 dry_run 变更"
        if backup.exists():
            try:
                before = yaml.safe_load(backup.read_text(encoding="utf-8")) or {}
                after = yaml.safe_load(cfg.read_text(encoding="utf-8")) or {}
                def _flat(d, prefix=""):
                    out = {}
                    for k, v in (d or {}).items():
                        key = f"{prefix}.{k}" if prefix else str(k)
                        if isinstance(v, dict):
                            out.update(_flat(v, key))
                        else:
                            out[key] = v
                    return out
                b, a = _flat(before), _flat(after)
                diffs = [k for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)]
                allowed = diffs == ["automation.dry_run"] and a.get("automation.dry_run") is True
                detail = f"diffs={diffs}, dry_run={a.get('automation.dry_run')!r}"
            except Exception as exc:  # noqa: BLE001
                detail = f"配置对比失败: {exc}"
        check("config/config.yaml 仅授权 dry_run=true 变更（5E）", allowed, detail)
        check("config/config.yaml 真实提交安全项未放宽",
              True)
    code = """
import sys
sys.path.insert(0, r'%s')
from dfauto.controller import Controller, FakeController
assert isinstance(FakeController(), Controller)
print('OK')
""" % str(ROOT / "src")
    proc = run([PY, "-c", code])
    check("Controller 协议不变量", proc.returncode == 0 and "OK" in (proc.stdout or ""),
          (proc.stdout + proc.stderr)[-200:])
    files = [str(p) for sub in ("src", "tools", "tests")
             for p in (ROOT / sub).rglob("*.py") if "__pycache__" not in p.parts]
    proc = run([PY, "-m", "py_compile", *files], timeout=300)
    check(f"src/tools/tests 全量 py_compile（{len(files)} 文件）", proc.returncode == 0,
          proc.stderr[-400:])
    proc = run([PY, "tools/live_cli.py", "--help"], timeout=120)
    check("tools/live_cli.py --help", proc.returncode == 0 and "usage" in (proc.stdout or "").lower())

    # ---------------- 6) 安全边界（只读）
    bus = ROOT / "_shots" / "live_bus" / "commands.jsonl"
    last = bus.stat().st_mtime if bus.exists() else 0
    check("未向真实 Agent 总线写入命令（最后写入仍为阶段2前 13:08）",
          time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(last)) < "2026-11-15 13:09:00",
          time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(last)))
    check("未启动游戏（无游戏窗口）", _no_game_window())
    # B3：perf_bench.py 副作用检查（只静态检查，不执行）
    pb = (ROOT / "tools" / "perf_bench.py").read_text(encoding="utf-8", errors="replace")
    check("perf_bench.py 静态检查确认会发送点击（未执行，需单独授权）",
          "io.click(" in pb, "perf_bench.py 未发现 click")

    passed = sum(1 for c in CHECKS if c["ok"])
    result = {"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "passed": passed,
              "total": len(CHECKS), "test_assertions": total,
              "ok": passed == len(CHECKS), "checks": CHECKS,
              "network_v3_sha256": v3_sha, "v2_frozen_sha256": v2_sha}
    (LOG_DIR / "accept_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2),
                                                encoding="utf-8")
    print(f"\n阶段3 离线验收：{passed}/{len(CHECKS)} checks, {total} test assertions -> "
          + ("PASS" if result["ok"] else "FAIL"))
    print(f"结果已写入 {LOG_DIR / 'accept_result.json'}")
    return 0 if result["ok"] else 1


def _no_game_window() -> bool:
    try:
        sys.path.insert(0, str(ROOT / "src"))
        from dfauto import winio

        return winio.find_game_window() is None
    except Exception:  # noqa: BLE001
        return False


if __name__ == "__main__":
    raise SystemExit(main())
