# -*- coding: utf-8 -*-
"""阶段 3 导航回放回归 CLI（离线；只 mock 动作，不发送真实键鼠/不启动游戏）.

产出：
  docs/audit/stage3_logs/replay_report.json    完整回放报告（真实/合成/UNKNOWN 分明）
  docs/audit/stage3_logs/replay_coverage.md    覆盖率摘要（含未达标项，不伪造）

用法: python tools/nav_replay.py
退出码: 0 = 回放框架与可执行项通过（locate/edge pass ≥90%）；
        1 = 回放失败。注意："每条边 ≥3 真实帧"若未满足会在输出中明确标记 NOT MET，
        不计为通过；需要更多实机截图样本。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import nav_replay  # noqa: E402

OUT = ROOT / "docs" / "audit" / "stage3_logs"


def main() -> int:
    report = nav_replay.run_replay()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "replay_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                            encoding="utf-8")
    c = report["counts"]
    p = report["pass"]
    lines = [
        "# 阶段 3 导航回放覆盖率（真实 / 合成 / UNKNOWN 分明）",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 声明：{report['disclaimer']}",
        "",
        "## 帧与节点",
        f"- 真实回放帧：{c['frames_real']}（来自 tests/fixtures/nav_frames 与 stage2 fixtures）",
        f"- 有真实帧的节点（{c['nodes_with_real_frames']}）：{', '.join(report['real_nodes']) or '无'}",
        f"- 仅有合成行的节点（{c['nodes_with_synthetic_lines']}）：{', '.join(report['synthetic_nodes']) or '无'}",
        f"- UNKNOWN 节点（{c['nodes_unknown']}）：{', '.join(report['unknown_nodes']) or '无'}",
        "",
        "## 边覆盖（真实帧 ≥3 才算真实达标）",
        f"- 总边数：{c['edges_total']}",
        f"- 真实帧覆盖 ≥3 的边：{c['edges_real_coverage_ge3']} 条：{', '.join(report['edges']['real_coverage_ge3']) or '无'}",
        f"- 真实端点边总数：{c['edges_real']} 条（其中真实帧 ≥3：{c['edges_real_coverage_ge3']} 条，"
        f"<3 帧：{c['edges_real'] - c['edges_real_coverage_ge3']} 条）",
        f"- 仅合成行可回放的边：{c['edges_synthetic']} 条",
        f"- UNKNOWN 边：{c['edges_unknown']} 条"
        f"（{', '.join(x['id'] for x in report['edges']['unknown_edges']) or '无'}）",
        "",
        "## 回放通过率",
        f"- 真实帧 locate 通过率：{report['locate']['pass_rate']:.1%}"
        f"（{report['locate']['passed']}/{report['locate']['total']}）",
        f"- 真实端点边 mock 回放通过率：{report['edges']['real_edge_pass_rate']:.1%}",
        f"- 合成行边 mock 回放通过率：{report['edges']['synthetic_edge_pass_rate']:.1%}",
        f"- 大厅起点的带权路径回放：{report['paths']['passed']}/{report['paths']['total']}"
        f"（{report['paths']['pass_rate']:.1%}）",
        "",
        "## 验收判据",
        f"- locate 真实帧通过率 ≥90%：{'PASS' if p['locate_real_pass_rate_ge_90'] else 'FAIL'}",
        f"- 合成边回放通过率 ≥90%：{'PASS' if p['synthetic_edge_pass_rate_ge_90'] else 'FAIL'}",
        f"- 真实端点边回放通过率 ≥90%：{'PASS' if p['real_edge_pass_rate_ge_90'] else 'FAIL'}",
        f"- **每条边 ≥3 真实帧覆盖：{'PASS' if p['each_edge_real_3_frames'] else 'NOT MET'}"
        f"**（需更多实机截图；UNKNOWN 边/端点不得计入覆盖）",
    ]
    (OUT / "replay_coverage.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    ok = (p["locate_real_pass_rate_ge_90"] and p["synthetic_edge_pass_rate_ge_90"]
          and p["real_edge_pass_rate_ge_90"])
    print("\nREPLAY:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
