"""阶段 3：带权搜索 / 重试 / 失败出口 / 回滚开关 单测（离线 mock）.

覆盖：
  * Dijkstra 带权搜索与暴力枚举最短路一致；
  * 权重偏好（低成本路径优先）、from_any、通配 "*"、max_risk、allowed_verify；
  * v3 `_run_edge_v3`：retry 预算内重试、on_error_next 换路、无出口→failed；
  * 回滚开关：`weighted=False` 走旧 BFS，旧 `_run_edge` 行为保持；
  * 旧 v2 网络可继续用 BFS 导航（兼容）。

全部使用临时网络文件 + FakeIO，不启动游戏、不发送真实键鼠。
用法: python tests/test_nav_weighted.py
"""
from __future__ import annotations

import itertools
import json
import random
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.uinav import Navigator  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if (detail and not ok) else ""))


class FakeIO:
    def __init__(self, node: str, lines_by_node: dict[str, list[dict]]) -> None:
        self.node = node
        self.lines_by_node = lines_by_node
        self.actions: list[tuple] = []

    def cap(self, tag: str = "nav", *a, **kw):
        return list(self.lines_by_node.get(self.node, [])), ""

    def click(self, nx, ny, wait=0.0):
        self.actions.append(("click", nx, ny, wait))

    def double_click(self, nx, ny, wait=0.0):
        self.actions.append(("double_click", nx, ny, wait))

    def key(self, k, wait=0.0):
        self.actions.append(("key", k, wait))

    def wheel(self, n, at=None, wait=0.0):
        self.actions.append(("wheel", n, at, wait))


def node_spec(name: str, tokens: list[str] | None = None) -> dict:
    toks = tokens or [f"{name}_sig"]
    return {"layer": 1, "signature": toks, "min_hits": 1, "evidence": "synthetic test node",
            "recognition": {"algorithm": "signature", "rois": [], "threshold": 1,
                            "max_times": 1, "on_error_next": None, "verify": "unknown",
                            "frames_real": 0, "frames_synthetic": 0, "evidence": "test"}}


def edge_spec(eid: str, src: str | None, dst: str, weight: float, *, retry: int = 1,
              risk: float = 0.2, on_error: str | None = None, from_any: list[str] | None = None,
              verify: str = "unknown", steps: list[dict] | None = None) -> dict:
    e = {"id": eid, "from": src, "to": dst,
         "steps": steps or [{"type": "click", "nx": 0.5, "ny": 0.5, "wait": 0.0}],
         "type": "click", "timeout": 20.0, "retry": retry, "cost": weight * 1000.0,
         "weight": weight, "risk": risk, "verify": verify, "submit": False, "enabled": True,
         "on_error_next": on_error, "subroutine": None, "expect_any": [], "require_text": None}
    if from_any:
        e["from_any"] = from_any
    return e


def make_net(nodes: dict[str, dict], edges: list[dict], version: str = "3.0") -> dict:
    return {
        "version": version, "generated_at": "test",
        "anchor": {"nx": 0.526, "ny": 0.894},
        "lobby_plus": {"nx": 0.845, "ny": 0.978},
        "recovery": {"lobby_tokens": ["行前备战"], "mode_page_tokens": ["烽火地带", "全面战场", "退出游戏"],
                     "mode_page_continue": {"nx": 0.5, "ny": 0.5}, "escape_times": 2,
                     "post_escape_wait": 0.0},
        "domains": {}, "bullet_catalog": [],
        "nodes": nodes, "edges": edges,
    }


def nav_for(tmp: Path, net: dict, node: str = "lobby", **kw) -> tuple[Navigator, FakeIO]:
    p = tmp / "net.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(net, ensure_ascii=False), encoding="utf-8")
    lines = {n: [{"text": t, "score": 1.0, "x": 0.5, "y": 0.2}
                 for t in n_spec.get("signature", [])] for n, n_spec in net["nodes"].items()}
    io = FakeIO(node, lines)
    return Navigator(net_path=p, io=io, verbose=False, **kw), io


# ---------------------------------------------------------------- 最短路枚举（小图）
def brute_min_cost(nodes: list[str], edges: list[dict], src: str, dst: str) -> float | None:
    best = None
    for r in range(1, len(nodes) + 1):
        for path in itertools.permutations([n for n in nodes if n not in (src, dst)], r - 1):
            seq = [src, *path, dst]
            total = 0.0
            ok = True
            for a, b in zip(seq, seq[1:]):
                cand = [e for e in edges if e["to"] == b and
                        (e.get("from") == a or a in e.get("from_any", [])
                         or "*" in e.get("from_any", []))]
                if not cand:
                    ok = False
                    break
                total += min(float(e["weight"]) for e in cand)
            if ok and (best is None or total < best):
                best = total
    return best


def path_cost(path: list[dict] | None) -> float | None:
    if path is None:
        return None
    return sum(float(e["weight"]) for e in path)


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)

        # ---------------- 1) Dijkstra vs 暴力枚举
        rng = random.Random(42)
        mismatches = []
        for case in range(12):
            names = ["lobby", "a", "b", "c", "d"]
            nodes = {n: node_spec(n) for n in names}
            edges = []
            k = 0
            for i in range(len(names)):
                for j in range(len(names)):
                    if i == j or rng.random() > 0.45:
                        continue
                    edges.append(edge_spec(f"E{k:03d}", names[i], names[j], round(rng.uniform(0.5, 6.0), 2)))
                    k += 1
            # 保证连通
            for i in range(len(names) - 1):
                edges.append(edge_spec(f"E{k:03d}", names[i], names[i + 1], 1.0))
                k += 1
            nav, _io = nav_for(tmp / f"g{case}", make_net(nodes, edges))
            path = nav.find_path_weighted("lobby", "d")
            got = path_cost(path)
            want = brute_min_cost(names, edges, "lobby", "d")
            if got is None or want is None or abs(got - want) > 1e-6:
                mismatches.append(f"case{case}: got={got} want={want}")
        check("带权搜索与暴力枚举最短路一致（12 组随机图）", not mismatches, str(mismatches[:3]))

        # ---------------- 2) 权重偏好 / from_any / 通配
        nodes = {n: node_spec(n) for n in ("lobby", "A", "B", "C")}
        edges = [
            edge_spec("E00", "lobby", "A", 2.0),
            edge_spec("E01", "A", "C", 2.0),
            edge_spec("E02", "lobby", "B", 10.0),
            edge_spec("E03", "B", "C", 10.0),
            edge_spec("E04", "lobby", "C", 99.0),
        ]
        nav, _ = nav_for(tmp / "pref", make_net(nodes, edges))
        path = nav.find_path_weighted("lobby", "C")
        check("权重偏好：选低成本路径 lobby→A→C",
              path is not None and [e["id"] for e in path] == ["E00", "E01"], str(path))
        nodes = {n: node_spec(n) for n in ("lobby", "A", "B", "C")}
        edges = [edge_spec("E00", "A", "C", 1.0, from_any=["A", "B"]),
                 edge_spec("E01", "lobby", "B", 1.0)]
        nav, _ = nav_for(tmp / "fromany", make_net(nodes, edges))
        check("from_any 起点可用", nav.find_path_weighted("lobby", "C")[-1]["id"] == "E00")
        edges = [edge_spec("E00", None, "C", 1.0, from_any=["*"])]
        nav, _ = nav_for(tmp / "wild", make_net(nodes, edges))
        path = nav.find_path_weighted("lobby", "C")
        check("通配 '*' 起点可用", path is not None and path[-1]["id"] == "E00", str(path))
        edges = [edge_spec("E00", "lobby", "A", 1.0, risk=0.9),
                 edge_spec("E01", "lobby", "C", 5.0, risk=0.1)]
        nav, _ = nav_for(tmp / "risk", make_net(nodes, edges))
        check("max_risk 过滤高风险边",
              [e["id"] for e in nav.find_path_weighted("lobby", "C", max_risk=0.5)] == ["E01"])
        check("allowed_verify 过滤",
              nav.find_path_weighted("lobby", "A", allowed_verify={"fixture"}) is None)

        # ---------------- 3) retry / on_error_next
        nodes = {n: node_spec(n) for n in ("lobby", "A", "C")}
        edges = [edge_spec("E00", "lobby", "A", 1.0, retry=1, on_error="lobby"),
                 edge_spec("E01", "A", "C", 1.0)]
        nav, io = nav_for(tmp / "retry", make_net(nodes, edges))
        calls = {"n": 0}

        def flaky(edge):
            calls["n"] += 1
            return calls["n"] >= 2  # 第一次失败，第二次成功

        nav._run_edge = flaky  # type: ignore[method-assign]
        io.node = "lobby"
        status = nav._run_edge_v3(nav.net["edges"][0])
        check("retry 预算内重试成功", status == "ok" and calls["n"] == 2, f"{status} n={calls['n']}")

        # 持续失败 + on_error_next=lobby → rerouted（home mock 成功）
        nav, io = nav_for(tmp / "reroute", make_net(nodes, edges))
        nav._run_edge = lambda e: False  # type: ignore[method-assign]
        nav.home = lambda *a, **k: True  # type: ignore[method-assign]
        io.node = "lobby"
        status = nav._run_edge_v3(nav.net["edges"][0])
        check("持续失败按 on_error_next 换路", status == "rerouted", status)

        # 持续失败且无出口 → failed
        nodes2 = {n: node_spec(n) for n in ("lobby", "A", "C")}
        edges2 = [edge_spec("E00", "lobby", "A", 1.0, retry=0, on_error=None),
                  edge_spec("E01", "A", "C", 1.0)]
        net2 = make_net(nodes2, edges2)
        net2["nodes"]["lobby"]["recognition"]["on_error_next"] = None
        nav, _ = nav_for(tmp / "fail", net2)
        nav._run_edge = lambda e: False  # type: ignore[method-assign]
        status = nav._run_edge_v3(nav.net["edges"][0])
        check("持续失败无出口 → failed", status == "failed", status)

        # ---------------- 4) 回滚开关：weighted=False 旧 BFS
        nodes = {n: node_spec(n) for n in ("lobby", "A", "C")}
        edges = [edge_spec("E00", None, "C", 1.0, from_any=["*"]),
                 edge_spec("E01", "lobby", "A", 1.0),
                 edge_spec("E02", "A", "C", 1.0)]
        nav, io = nav_for(tmp / "legacy", make_net(nodes, edges), weighted=False)
        check("weighted=False 使用旧 BFS（不展开通配边）",
              [e["id"] for e in nav.bfs("lobby", "C")] == ["E01", "E02"])
        nav._run_edge = lambda e: (setattr(io, "node", e["to"]) or True)  # type: ignore[method-assign]
        io.node = "lobby"
        ok = nav.goto("C", max_attempts=1)
        check("weighted=False 时 goto 走旧路径成功", ok and io.node == "C", f"{ok} {io.node}")

        # ---------------- 5) 旧 _run_edge 行为保持
        nodes = {n: node_spec(n) for n in ("lobby", "A")}
        edges = [edge_spec("E00", "lobby", "A", 1.0)]
        nav, io = nav_for(tmp / "oldrun", make_net(nodes, edges))
        io.node = "lobby"
        # 模拟动作后界面到达 A
        nav._exec = lambda st: setattr(io, "node", "A")  # type: ignore[method-assign]
        nav.locate = lambda lines=None: (io.node, 1)  # type: ignore[method-assign]
        check("旧 _run_edge 行为保持（动作→校验）", nav._run_edge(nav.net["edges"][0]) is True)

        # ---------------- 6) 旧 v2 网络 BFS 兼容
        v2 = make_net({n: node_spec(n) for n in ("lobby", "A")},
                      [edge_spec("E00", "lobby", "A", 1.0)], version="2.0")
        nav, _ = nav_for(tmp / "v2", v2, weighted=False)
        check("v2 网络 BFS 兼容", [e["id"] for e in nav.bfs("lobby", "A")] == ["E00"])

    failed = [c for c in CHECKS if not c[1]]
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    if failed:
        print("FAILED:", [c[0] for c in failed])
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
