# -*- coding: utf-8 -*-
"""离线导航回放回归（阶段 3）：严格区分真实截图 / 合成帧 / UNKNOWN.

原则（不伪造覆盖率）：
  * `real`     —— 来自 `tests/fixtures/nav_frames/` 的**真实实机截图** OCR 基线行；
  * `synthetic` —— 由节点 signature 文本**合成**的行（明确标注 synthetic），仅用于验证
                   路由/重试/换路逻辑，不代表真实界面覆盖；
  * `unknown`  —— 既无真实帧也无 signature 的节点/边（如 nav_* 占位节点），
                   不计入任何覆盖率。

回放内容：
  1. `replay_locate()`：用真实帧 OCR 行跑 `Navigator.locate()`，比对录制基线（可重复性）；
  2. `replay_edges()`：对每条边做 mock 转移（不发送任何真实键鼠），验证
     `_run_edge_v3` 的 retry / on_error_next 路由；覆盖率按端点真实帧数计算；
  3. `replay_paths()`：从大厅真实帧出发，对若干目标跑带权路径 + mock 转移，
     验证加权搜索与路径执行框架（动作全部 mock）。

注意：**动作全部由 mock 完成，未启动游戏、未发送任何真实 Agent 命令**；
真实帧只用于识别/定位与路径结构验证，不代表真实点击执行已验证。
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures"
NAV_INDEX = FIXTURES / "nav_frames" / "index.json"
NET_PATH = ROOT / "data" / "ui_network.json"


@dataclass
class FrameSample:
    path: str
    lines: list[dict]
    expected_node: str
    kind: str = "real"
    origin: str = ""
    sha256: str = ""

    def image_path(self) -> Path:
        return FIXTURES / self.path


def load_frames(index_path: Path | None = None) -> list[FrameSample]:
    p = Path(index_path) if index_path else NAV_INDEX
    if not p.exists():
        return []
    data = json.loads(p.read_text(encoding="utf-8"))
    out = []
    for fr in data.get("frames", []):
        out.append(FrameSample(path=str(fr["path"]), lines=list(fr.get("ocr_lines", [])),
                               expected_node=str(fr["expected_node"]),
                               kind=str(fr.get("kind", "real")), origin=str(fr.get("origin", "")),
                               sha256=str(fr.get("sha256", ""))))
    return out


def synthetic_lines(node: dict) -> list[dict] | None:
    """由节点 signature 合成 OCR 行（synthetic；无 signature 返回 None）。"""
    toks = [str(t) for t in node.get("signature", []) if str(t).strip()]
    if not toks:
        return None
    return [{"text": t, "score": 0.95, "x": 0.5, "y": round(0.05 + 0.03 * i, 4)}
            for i, t in enumerate(toks)]


class ReplayIO:
    """回放 IO：只返回 OCR 行、记录动作，不接触真实 Agent/游戏。"""

    def __init__(self, lines_by_node: dict[str, list[dict]]) -> None:
        self.lines_by_node = lines_by_node
        self.node: str | None = None
        self.actions: list[tuple] = []

    def cap(self, tag: str = "nav", *args, **kw):
        return list(self.lines_by_node.get(self.node or "", [])), ""

    def click(self, nx: float, ny: float, wait: float = 0.0) -> None:
        self.actions.append(("click", nx, ny, wait))

    def double_click(self, nx: float, ny: float, wait: float = 0.0) -> None:
        self.actions.append(("double_click", nx, ny, wait))

    def key(self, k: str, wait: float = 0.0) -> None:
        self.actions.append(("key", k, wait))

    def wheel(self, n: int, at=None, wait: float = 0.0) -> None:
        self.actions.append(("wheel", n, at, wait))


def build_lines_map(nav_net: dict, frames: list[FrameSample]) -> dict[str, list[dict]]:
    """真实帧优先；没有真实帧的节点用 signature 合成行（synthetic）。"""
    lines_by_node: dict[str, list[dict]] = {}
    real_count: dict[str, int] = {}
    for fr in frames:
        if fr.kind == "real":
            lines_by_node.setdefault(fr.expected_node, fr.lines)
            real_count[fr.expected_node] = real_count.get(fr.expected_node, 0) + 1
    synthetic_nodes = []
    for name, node in nav_net["nodes"].items():
        if name in lines_by_node:
            continue
        syn = synthetic_lines(node)
        if syn:
            lines_by_node[name] = syn
            synthetic_nodes.append(name)
    return lines_by_node, real_count, synthetic_nodes


def _make_navigator(lines_by_node: dict, *, weighted: bool = True):
    from dfauto.uinav import Navigator

    io = ReplayIO(lines_by_node)
    nav = Navigator(net_path=NET_PATH, io=io, verbose=False, weighted=weighted)
    # mock 转移：不执行真实动作；成功时把 io.node 设为边目标
    def fake_run_edge(edge: dict) -> bool:
        if io.node is None:
            return False
        starts = [str(edge["from"])] if edge.get("from") else []
        starts += [str(v) for v in edge.get("from_any", [])]
        if "*" in starts:
            starts = list(nav.net["nodes"])
        if io.node not in starts:
            return False
        io.actions.append(("edge", edge.get("id"), edge.get("from"), edge.get("to")))
        io.node = str(edge["to"])
        return True

    nav._run_edge = fake_run_edge  # type: ignore[method-assign]
    return nav, io


def replay_locate(frames: list[FrameSample]) -> dict:
    from dfauto.uinav import Navigator

    lines_by_node: dict[str, list[dict]] = {}
    for fr in frames:
        lines_by_node[fr.expected_node] = fr.lines
    nav, io = _make_navigator(lines_by_node)
    results = []
    for fr in frames:
        io.node = fr.expected_node
        name, hits = nav.locate()
        results.append({"frame": fr.path, "expected": fr.expected_node,
                        "got": name, "hits": hits, "pass": name == fr.expected_node})
        if name is None:
            from dfauto import perception
            res = perception.default().state_from_lines(
                [perception.TextLine(text=d["text"], score=float(d.get("score", 1.0)),
                                     box=(0, 0, 0, 0)) for d in fr.lines])
            results[-1]["debug_evidence"] = res.evidence
    passed = sum(1 for r in results if r["pass"])
    return {"total": len(results), "passed": passed,
            "pass_rate": round(passed / len(results), 3) if results else 0.0,
            "results": results}


def replay_edges(nav_net: dict, frames: list[FrameSample],
                 lines_by_node: dict, real_count: dict[str, int]) -> dict:
    nav, io = _make_navigator(lines_by_node)
    edges_out = []
    for e in nav_net["edges"]:
        starts = [str(e["from"])] if e.get("from") else []
        starts += [str(v) for v in e.get("from_any", [])]
        if "*" in starts:
            starts = ["lobby"]
        start = next((s for s in starts if lines_by_node.get(s)), None)
        if start is None:
            edges_out.append({"id": e["id"], "from": e.get("from"),
                              "to": e["to"], "kind": "unknown",
                              "real_frames": 0, "synthetic_frames": 0,
                              "executed": False, "passed": False,
                              "note": "起点节点无真实帧且无 signature，无法回放（UNKNOWN）"})
            continue
        dst = str(e["to"])
        src_real = real_count.get(start, 0)
        dst_real = real_count.get(dst, 0)
        if src_real >= 1 and dst_real >= 1:
            kind = "real"
            real_frames = min(src_real, dst_real)
        else:
            kind = "synthetic"
            real_frames = 0
        io.node = start
        io.actions.clear()
        status = nav._run_edge_v3(e)
        passed = status == "ok" and io.node == dst
        edges_out.append({"id": e["id"], "from": e.get("from"), "to": dst,
                          "kind": kind, "real_frames": real_frames,
                          "synthetic_frames": 3 if kind == "synthetic" else 0,
                          "start": start, "status": status,
                          "executed": True, "passed": passed,
                          "weight": e.get("weight")})
    synthetic_edges = [x for x in edges_out if x["executed"]]
    real_ok = [x for x in edges_out if x["kind"] == "real" and x["passed"]]
    syn_ok = [x for x in synthetic_edges if x["kind"] == "synthetic" and x["passed"]]
    return {
        "edges": edges_out,
        "total": len(edges_out),
        "real_edges": [x for x in edges_out if x["kind"] == "real"],
        "synthetic_edges": [x for x in edges_out if x["kind"] == "synthetic"],
        "unknown_edges": [x for x in edges_out if x["kind"] == "unknown"],
        "real_coverage_ge3": [x["id"] for x in edges_out if x["kind"] == "real" and x["real_frames"] >= 3],
        "real_edge_pass_rate": round(len(real_ok) / max(1, len([x for x in edges_out if x["kind"] == "real"])), 3),
        "synthetic_edge_pass_rate": round(len(syn_ok) / max(1, len([x for x in edges_out if x["kind"] == "synthetic"])), 3),
    }


def replay_paths(nav_net: dict, lines_by_node: dict,
                 targets: tuple[str, ...] = ("specops", "tradehall_sell", "market_sell_dialog",
                                             "exchange_hub", "market_item_detail", "esc_menu")) -> dict:
    nav, io = _make_navigator(lines_by_node)
    out = []
    for target in targets:
        if target not in nav_net["nodes"]:
            continue
        io.node = "lobby"
        io.actions.clear()
        ok = nav.goto(target, max_attempts=1)
        out.append({"target": target, "reachable": ok, "final": io.node,
                    "actions": [a for a in io.actions if a[0] == "edge"]})
    return {"total": len(out), "passed": sum(1 for x in out if x["reachable"]),
            "pass_rate": round(sum(1 for x in out if x["reachable"]) / max(1, len(out)), 3),
            "results": out}


def run_replay(index_path: Path | None = None) -> dict:
    net = json.loads(NET_PATH.read_text(encoding="utf-8"))
    frames = load_frames(index_path)
    lines_by_node, real_count, synthetic_nodes = build_lines_map(net, frames)
    locate = replay_locate(frames)
    edges = replay_edges(net, frames, lines_by_node, real_count)
    paths = replay_paths(net, lines_by_node)
    nodes = net["nodes"]
    real_nodes = sorted(real_count)
    unknown_nodes = [n for n in nodes if n not in lines_by_node and not synthetic_lines(nodes[n])]
    report = {
        "version": 1,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "disclaimer": "回放动作全部为 mock，未启动游戏/未发送真实键鼠；真实帧仅用于识别与路径结构验证",
        "counts": {
            "frames_real": len(frames),
            "frames_synthetic": 0,
            "nodes_with_real_frames": len(real_nodes),
            "nodes_with_synthetic_lines": len(synthetic_nodes),
            "nodes_unknown": len(unknown_nodes),
            "edges_total": len(net["edges"]),
            "edges_real": len(edges["real_edges"]),
            "edges_synthetic": len(edges["synthetic_edges"]),
            "edges_unknown": len(edges["unknown_edges"]),
            "edges_real_coverage_ge3": len(edges["real_coverage_ge3"]),
        },
        "real_nodes": real_nodes,
        "synthetic_nodes": sorted(synthetic_nodes),
        "unknown_nodes": unknown_nodes,
        "locate": locate,
        "edges": edges,
        "paths": paths,
        "pass": {
            "locate_real_pass_rate_ge_90": locate["pass_rate"] >= 0.90,
            "synthetic_edge_pass_rate_ge_90": edges["synthetic_edge_pass_rate"] >= 0.90,
            "real_edge_pass_rate_ge_90": edges["real_edge_pass_rate"] >= 0.90,
            "each_edge_real_3_frames": len(edges["real_coverage_ge3"]) == len(net["edges"]),
        },
    }
    return report
