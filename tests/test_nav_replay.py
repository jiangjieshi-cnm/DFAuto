"""阶段 3：导航回放回归测试（离线；动作全部 mock，不启动游戏/不发真实键鼠）.

覆盖：
  * 真实帧 locate 通过率 ≥90%，且与录制基线一致；
  * 真实帧文件 SHA256 与索引一致（不可伪造帧）；
  * 回放报告严格区分 real / synthetic / unknown：UNKNOWN 边/节点不得计入覆盖；
  * 每条边 ≥3 真实帧覆盖是一项**独立达标判据**，本测试只验证报告如实反映
    （未达标时报告必须为 false，不得伪造覆盖率）；
  * 合成帧明确标注 synthetic；真实端点边/合成边 mock 回放通过率 ≥90%；
  * 大厅起点的带权路径 + mock 转移回放通过率 ≥90%。

用法: python tests/test_nav_replay.py
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import nav_replay  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if (detail and not ok) else ""))


def main() -> int:
    net = json.loads((ROOT / "data" / "ui_network.json").read_text(encoding="utf-8"))
    idx = json.loads((ROOT / "tests" / "fixtures" / "nav_frames" / "index.json")
                     .read_text(encoding="utf-8"))
    frames = nav_replay.load_frames()
    report = nav_replay.run_replay()

    # ---------------- 帧真实性
    check("回放帧数量与索引一致", len(frames) == len(idx["frames"]), f"{len(frames)} vs {len(idx['frames'])}")
    check("回放帧 SHA256 与文件一致",
          all(hashlib.sha256((ROOT / "tests" / "fixtures" / f.path).read_bytes()).hexdigest().upper()
              == f.sha256.upper() for f in frames))
    check("所有回放帧标记为 real", all(f.kind == "real" for f in frames))
    check("回放报告声明动作全部 mock",
          "mock" in report["disclaimer"] and "未启动游戏" in report["disclaimer"])

    # ---------------- locate
    loc = report["locate"]
    check("真实帧 locate 通过率 ≥90%", loc["pass_rate"] >= 0.90,
          f"{loc['passed']}/{loc['total']} = {loc['pass_rate']}")
    check("每帧 locate 结果与录制基线一致", all(r["pass"] for r in loc["results"]),
          str([r for r in loc["results"] if not r["pass"]][:3]))

    # ---------------- 边回放（mock）与覆盖诚实性
    e = report["edges"]
    total = len(e["edges"])
    check("回放覆盖所有边", total == len(net["edges"]), f"{total} vs {len(net['edges'])}")
    check("每条边 kind ∈ {real,synthetic,unknown}",
          all(x["kind"] in ("real", "synthetic", "unknown") for x in e["edges"]))
    check("UNKNOWN 边不计入覆盖（real/synthetic 帧数均 0）",
          all(x["real_frames"] == 0 and x["synthetic_frames"] == 0
              for x in e["unknown_edges"]))
    real_ge3 = [x["id"] for x in e["edges"] if x["kind"] == "real" and x["real_frames"] >= 3]
    check("real_coverage_ge3 与逐边统计一致", real_ge3 == e["real_coverage_ge3"],
          f"{real_ge3} vs {e['real_coverage_ge3']}")
    check("'每条边 ≥3 真实帧覆盖' 如实标记（未达标必须为 false，不得伪造）",
          report["pass"]["each_edge_real_3_frames"] == (len(real_ge3) == total),
          f"{len(real_ge3)}/{total}")
    check("真实端点边 mock 回放通过率 ≥90%", e["real_edge_pass_rate"] >= 0.90,
          f"{e['real_edge_pass_rate']}")
    check("合成边 mock 回放通过率 ≥90%", e["synthetic_edge_pass_rate"] >= 0.90,
          f"{e['synthetic_edge_pass_rate']}")
    check("已执行边全部通过（mock 转移）",
          all(x["passed"] for x in e["edges"] if x["executed"]),
          str([x for x in e["edges"] if x["executed"] and not x["passed"]][:3]))

    # ---------------- 路径回放
    paths = report["paths"]
    check("带权路径回放通过率 ≥90%", paths["pass_rate"] >= 0.90,
          f"{paths['passed']}/{paths['total']}")
    check("期望目标均可回放到达",
          {x["target"] for x in paths["results"] if x["reachable"]} >=
          {"specops", "tradehall_sell", "market_sell_dialog"}, str(paths["results"]))
    check("不在网络上执行真实动作（无 controller/agent 调用痕迹）",
          all(a[0] in ("edge", "click", "key", "wheel", "double_click")
              for r in paths["results"] for a in r["actions"]))

    # ---------------- 节点分类统计与网络 UNKNOWN 清单一致
    counts = report["counts"]
    check("真实帧节点数统计正确",
          counts["nodes_with_real_frames"] == len(report["real_nodes"]))
    check("UNKNOWN 节点清单与网络统计一致",
          set(report["unknown_nodes"]) <= set(net["validation"]["unknown_nodes"]),
          f"{report['unknown_nodes']}")

    failed = [c for c in CHECKS if not c[1]]
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    if failed:
        print("FAILED:", [c[0] for c in failed])
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
