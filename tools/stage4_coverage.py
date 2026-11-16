"""阶段 4：服务层离线测试覆盖率测量（dry-run 全流程 + 提交闸门路径）.

用标准库 ``trace`` 统计 ``tests/test_services_*.py`` 执行时各服务模块的
行覆盖；可执行行集合用 ``dis`` 的字节码行表计算（与 trace 的行事件一致）。

用法:
    python tools/stage4_coverage.py [--threshold 100] [--json PATH] [--md PATH]

指标含义（写进验收证据）：
* buy/sell：dry-run 全流程 + fake 授权的提交闸门分支，目标行覆盖 100%；
* craft/exchange/base：报告实际值，不设 100% 硬门槛（阶段 4 验收只要求
  buy/sell dry-run 路径 100%）。
"""
from __future__ import annotations

import argparse
import json
import runpy
import sys
import trace
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

TESTS = [
    ROOT / "tests" / "test_services_gate.py",
    ROOT / "tests" / "test_services_buy_sell.py",
    ROOT / "tests" / "test_services_craft_exchange.py",
    ROOT / "tests" / "test_services_compat.py",
]

TARGETS = {
    "base": ROOT / "src" / "dfauto" / "services" / "base.py",
    "buy": ROOT / "src" / "dfauto" / "services" / "buy.py",
    "sell": ROOT / "src" / "dfauto" / "services" / "sell.py",
    "craft": ROOT / "src" / "dfauto" / "services" / "craft.py",
    "exchange": ROOT / "src" / "dfauto" / "services" / "exchange.py",
}


def executable_lines(path: Path) -> set[int]:
    """源文件所有带字节码的行号（trace 行事件可能出现的行）。"""
    source = path.read_text(encoding="utf-8")
    code = compile(source, str(path), "exec")
    lines: set[int] = set()

    def walk(co) -> None:
        for start, end, lineno in co.co_lines():
            if lineno is not None and lineno > 0:
                lines.add(lineno)
        for const in co.co_consts:
            if hasattr(const, "co_lines"):
                walk(const)

    walk(code)
    return lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--threshold", type=float, default=100.0,
                    help="buy/sell 行覆盖率硬门槛（默认 100）")
    ap.add_argument("--json", default=str(ROOT / "docs" / "audit" / "stage4_logs"
                                          / "coverage.json"))
    ap.add_argument("--md", default=str(ROOT / "docs" / "audit" / "stage4_logs"
                                        / "coverage.md"))
    args = ap.parse_args(argv)

    tracer = trace.Trace(count=1, trace=0)
    failed_tests: list[str] = []
    for test in TESTS:
        buf = StringIO()
        try:
            with redirect_stdout(buf):
                tracer.runfunc(runpy.run_path, str(test), run_name="__main__")
        except SystemExit as exc:
            if exc.code not in (0, None):
                failed_tests.append(f"{test.name} exit={exc.code}")
        except Exception as exc:  # noqa: BLE001
            failed_tests.append(f"{test.name} raised {exc!r}")
        sys.stdout.write(buf.getvalue())

    counts = tracer.counts
    # 归一化 trace 记录的路径
    executed: dict[str, set[int]] = {}
    for (filename, lineno), _cnt in counts.items():
        p = Path(filename)
        try:
            key = str(p.resolve())
        except OSError:
            key = str(p)
        executed.setdefault(key, set()).add(int(lineno))

    report: dict = {"tests": [t.name for t in TESTS],
                    "failed_tests": failed_tests, "modules": {}}
    for name, path in TARGETS.items():
        abs_path = str(path.resolve())
        exec_lines = executable_lines(path)
        covered = exec_lines & executed.get(abs_path, set())
        uncovered = sorted(exec_lines - covered)
        pct = (len(covered) / len(exec_lines) * 100.0) if exec_lines else 100.0
        src = path.read_text(encoding="utf-8").splitlines()
        report["modules"][name] = {
            "path": str(path.relative_to(ROOT)),
            "executable_lines": len(exec_lines),
            "covered_lines": len(covered),
            "pct": round(pct, 2),
            "uncovered": uncovered,
            "uncovered_source": [src[i - 1] for i in uncovered if i <= len(src)],
        }
    report["ok"] = (not failed_tests
                    and all(report["modules"][m]["pct"] >= args.threshold
                            for m in ("buy", "sell")))

    jp = Path(args.json)
    jp.parent.mkdir(parents=True, exist_ok=True)
    jp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    md = ["# 阶段 4 服务层测试覆盖率（trace 实测）", "",
          f"- 测试脚本：{', '.join(t.name for t in TESTS)}",
          f"- 测试失败：{failed_tests or '无'}",
          f"- buy/sell 门槛：{args.threshold:.0f}%", "",
          "| 模块 | 可执行行 | 已覆盖 | 覆盖率 | 未覆盖行 |",
          "|---|---|---|---|---|"]
    for name, m in report["modules"].items():
        md.append(f"| services/{name}.py | {m['executable_lines']} | "
                  f"{m['covered_lines']} | {m['pct']:.2f}% | {m['uncovered'] or '无'} |")
    md.append("")
    if report["modules"]["buy"]["uncovered_source"] or \
            report["modules"]["sell"]["uncovered_source"]:
        md.append("## 未覆盖行源码（buy/sell）")
        md.append("```")
        for line in (report["modules"]["buy"]["uncovered_source"]
                     + report["modules"]["sell"]["uncovered_source"]):
            md.append(line)
        md.append("```")
    mp = Path(args.md)
    mp.parent.mkdir(parents=True, exist_ok=True)
    mp.write_text("\n".join(md) + "\n", encoding="utf-8")

    for name, m in report["modules"].items():
        print(f"{name}: {m['covered_lines']}/{m['executable_lines']} "
              f"({m['pct']}%) uncovered={m['uncovered']}")
    if failed_tests:
        print("TEST FAILURES:", failed_tests)
        return 1
    if not report["ok"]:
        print(f"覆盖率未达门槛: buy/sell 需要 {args.threshold:.0f}%")
        return 1
    print("coverage-ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
