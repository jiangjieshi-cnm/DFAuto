"""阶段 3：UI 网络 v3 结构/schema/一致性测试（离线，无游戏/Agent）.

覆盖：v3 schema 必需字段与类型、0 悬空/0 孤儿/全节点可达、权重公式、
所有导航边 submit=false、节点 ROI 仅引用**已校准** ROI、回放帧证据与节点 verify 一致、
v2 冻结源未变、network_migrate --check 同步、_audit_graph.py 可运行。

用法: python tests/test_network_v3.py
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

NET = ROOT / "data" / "ui_network.json"
V2 = ROOT / "data" / "ui_network_v2.json"
ROIS = ROOT / "data" / "rois.json"
NAV_FRAMES = ROOT / "tests" / "fixtures" / "nav_frames" / "index.json"
V2_SHA = "A96CC920BF90879ED25C071ACEAE80A7C1D86D1923AB276B86A0EFDAA994573A"

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if (detail and not ok) else ""))


def main() -> int:
    net = json.loads(NET.read_text(encoding="utf-8"))
    rois = json.loads(ROIS.read_text(encoding="utf-8"))["rois"]
    frames = json.loads(NAV_FRAMES.read_text(encoding="utf-8"))["frames"] if NAV_FRAMES.exists() else []
    nodes, edges = net["nodes"], net["edges"]
    val = net["validation"]

    # ---------------- 版本/结构
    check("网络版本为 3.0", net.get("version") == "3.0", str(net.get("version")))
    check("v3 含 schema 说明", {"node_required", "edge_required", "weight_rule"} <= set(net["schema"]))
    check("0 悬空边", val["dangling"] == [], str(val["dangling"]))
    check("0 孤儿节点", val["orphans"] == [], str(val["orphans"]))
    check("0 不可达节点（从 lobby，含 from_any 展开）", val["unreachable"] == [], str(val["unreachable"]))
    check("节点/边数量与校验一致",
          val["node_count"] == len(nodes) and val["edge_count"] == len(edges),
          f"{len(nodes)}/{len(edges)}")
    check("无缺失必需字段",
          not val["missing_node_fields"] and not val["missing_edge_fields"],
          f"{val['missing_node_fields']} {val['missing_edge_fields']}")

    # ---------------- 节点 schema
    node_errs = []
    for name, node in nodes.items():
        r = node.get("recognition")
        if not isinstance(r, dict):
            node_errs.append(f"{name}: recognition 缺失")
            continue
        if r.get("algorithm") not in ("ocr_roi", "signature", "unknown"):
            node_errs.append(f"{name}: algorithm={r.get('algorithm')}")
        if not isinstance(r.get("rois"), list) or not isinstance(r.get("threshold"), int):
            node_errs.append(f"{name}: rois/threshold 类型错误")
        if r.get("verify") not in ("fixture", "synthetic", "unknown"):
            node_errs.append(f"{name}: verify={r.get('verify')}")
        if r.get("on_error_next") is not None and r["on_error_next"] not in nodes:
            node_errs.append(f"{name}: on_error_next 无效")
        if r.get("algorithm") == "ocr_roi":
            if not r["rois"]:
                node_errs.append(f"{name}: ocr_roi 但 rois 为空")
            for rn in r["rois"]:
                meta = rois.get(rn)
                if not meta or not meta.get("calibrated"):
                    node_errs.append(f"{name}: 引用未校准/不存在 ROI {rn}")
    check("节点 recognition schema 合法（ROI 均校准）", not node_errs, "; ".join(node_errs[:5]))

    # ---------------- 边 schema
    edge_errs = []
    ids = set()
    for e in edges:
        eid = e.get("id")
        if not eid or eid in ids:
            edge_errs.append(f"重复/缺失 id {eid}")
        ids.add(eid)
        if e.get("to") not in nodes:
            edge_errs.append(f"{eid}: to 非法")
        if e.get("from") is not None and e["from"] not in nodes:
            edge_errs.append(f"{eid}: from 非法")
        for v in e.get("from_any", []):
            if v != "*" and v not in nodes:
                edge_errs.append(f"{eid}: from_any 非法 {v}")
        if e.get("submit") is not False:
            edge_errs.append(f"{eid}: submit 必须 false")
        if e.get("type") not in ("click", "key", "click_text", "wheel", "sequence"):
            edge_errs.append(f"{eid}: type={e.get('type')}")
        if not isinstance(e.get("steps"), list) or not e["steps"]:
            edge_errs.append(f"{eid}: steps 为空")
        if float(e.get("timeout", 0)) < 10:
            edge_errs.append(f"{eid}: timeout<10")
        if int(e.get("retry", -1)) < 0:
            edge_errs.append(f"{eid}: retry 非法")
        if float(e.get("cost", 0)) <= 0 or float(e.get("weight", 0)) <= 0:
            edge_errs.append(f"{eid}: cost/weight 非正")
        if not (0.0 <= float(e.get("risk", -1)) <= 1.0):
            edge_errs.append(f"{eid}: risk 越界")
        if e.get("verify") not in ("fixture", "synthetic", "unknown"):
            edge_errs.append(f"{eid}: verify={e.get('verify')}")
        if e.get("on_error_next") is not None and e["on_error_next"] not in nodes:
            edge_errs.append(f"{eid}: on_error_next 非法")
        for st in e.get("steps", []):
            if st.get("type") == "submit":
                edge_errs.append(f"{eid}: 导航边不允许 submit 步骤")
    check("边 schema 合法（含 submit=false/steps 非空）", not edge_errs, "; ".join(edge_errs[:6]))

    # ---------------- 权重公式
    bad_w = []
    for e in edges:
        expect = round(e["cost"] / 1000.0 + 1.0 + 4.0 * e["risk"], 3)
        if abs(expect - float(e["weight"])) > 0.05:
            bad_w.append(f"{e['id']}: {e['weight']} != {expect}")
    check("边权重符合 weight 公式", not bad_w, "; ".join(bad_w[:5]))
    wild = [e for e in edges if e.get("from_any") and "*" in e["from_any"]]
    check("通配 ESC 边为高风险（risk≥0.6/权重高）",
          bool(wild) and all(e["risk"] >= 0.6 for e in wild), str([e.get("id") for e in wild]))

    # ---------------- 证据一致性
    fixture_nodes = {f["expected_node"] for f in frames if f.get("kind") == "real"}
    mismatch = []
    for name, node in nodes.items():
        r = node["recognition"]
        if r["verify"] == "fixture":
            if r["frames_real"] < 1 or name not in fixture_nodes:
                mismatch.append(name)
        if r["verify"] == "unknown" and r["frames_real"] != 0:
            mismatch.append(f"{name}:unknown 但有帧")
    check("节点 verify 与真实回放帧证据一致", not mismatch, str(mismatch[:6]))
    real_frames_expected = len(frames)
    check("回放帧索引与文件 SHA256 一致",
          all((ROOT / "tests" / "fixtures" / f["path"]).exists()
              and hashlib.sha256((ROOT / "tests" / "fixtures" / f["path"]).read_bytes()).hexdigest().upper()
              == f.get("sha256", "").upper() for f in frames), f"frames={real_frames_expected}")

    # ---------------- UNKNOWN 明示
    check("UNKNOWN 节点清单与统计一致",
          len(val["unknown_nodes"]) == val["node_verify_counts"].get("unknown", 0),
          str(val["unknown_nodes"]))
    check("UNKNOWN 边清单与统计一致",
          len(val["unknown_edges"]) == val["edge_verify_counts"].get("unknown", 0),
          str(val["unknown_edges"]))
    stats_file = ROOT / "data" / "edge_stats.jsonl"
    check("edge_stats.jsonl 存在（空文件=无伪造统计）",
          stats_file.exists() and not [ln for ln in stats_file.read_text(encoding="utf-8").splitlines() if ln.strip()])

    # ---------------- v2 冻结源未变
    v2_sha = hashlib.sha256(V2.read_bytes()).hexdigest().upper()
    check("data/ui_network_v2.json 冻结源未变", v2_sha == V2_SHA, v2_sha)

    # ---------------- 迁移同步 / 审计工具可运行
    proc = subprocess.run([sys.executable, str(ROOT / "tools" / "network_migrate.py"), "--check"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    check("network_migrate --check 同步", proc.returncode == 0 and "PASS" in proc.stdout,
          (proc.stdout + proc.stderr)[-300:])
    proc = subprocess.run([sys.executable, str(ROOT / "tools" / "_audit_graph.py")],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    check("_audit_graph.py 可在 v3 网络上运行", proc.returncode == 0 and bool(proc.stdout.strip()),
          proc.stderr[-300:])

    failed = [c for c in CHECKS if not c[1]]
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    if failed:
        print("FAILED:", [c[0] for c in failed])
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
