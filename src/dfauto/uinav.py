# -*- coding: utf-8 -*-
"""游戏 UI 逻辑路径网导航器 v2（执行层走提权代理 live_agent）.

设计（对应用户要求）：
  - 节点=逻辑界面，带 OCR 签名；边=记忆的点击/按键动作序列（含可选文本定位）；
  - 前往某处 = OCR 定位当前节点 → BFS 最短路 → 按记忆坐标连点 → 每步校验；
  - 卡死/走错 → 回退：ESC×6 + 点准星锚点(0.526,0.894) → OCR 确认；
    大厅识别锚点=右下角「+」/「行前备战」；第一人称特勤处识别锚点=「表情」；TAB 互切；
  - 所有点击/按键经提权代理（普通进程 SendInput 会被丢弃）。
数据：data/ui_network.json（网络） + data/ui_click_map.json（坐标原始库）。
"""
from __future__ import annotations

import json
import sys
import time
from collections import deque
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
NET_PATH = DATA / "ui_network.json"

sys.path.insert(0, str(ROOT / "src"))


def _norm(s: str) -> str:
    return "".join(str(s or "").split()).lower()


class AgentIO:
    """提权代理 IO：cap/click/key/wheel，返回本地高清 OCR 行."""

    def __init__(self, ocr_scale: float = 2.5) -> None:
        from .controller.bus import send  # noqa: WPS433  阶段1/M1：不再依赖 tools/live_cli
        self._send = send
        self.scale = ocr_scale
        self.last_shot: str | None = None
        self._ctl = None  # 阶段1：L0 协议方法按需委托 FastAgentController

    def cap(self, tag: str = "nav") -> tuple[list[dict], str]:
        from dfauto import perception as perception_mod

        r = self._send("cap", {"tag": tag}, timeout=180)
        shot = r.get("shot") or ""
        self.last_shot = shot
        img = cv2.imread(shot) if shot else None
        if img is None:
            return [], shot
        h, w = img.shape[:2]
        # 阶段 2：统一走 Perception（显式 roi="full" 是唯一合法整帧入口）
        got = perception_mod.default().ocr(img, roi="full", scale=self.scale)
        lines = [{"text": ln.text, "score": round(float(ln.score), 2),
                  "x": round((ln.box[0] + ln.box[2]) / 2 / w, 4),
                  "y": round((ln.box[1] + ln.box[3]) / 2 / h, 4)} for ln in got]
        lines.sort(key=lambda z: (z["y"], z["x"]))
        return lines, shot

    def click(self, nx: float, ny: float, wait: float = 1.5) -> None:
        self._send("click", {"nx": float(nx), "ny": float(ny), "tag": "nav_click",
                             "wait": float(wait)}, timeout=240)
        time.sleep(0.05)

    def double_click(self, nx: float, ny: float, wait: float = 1.8) -> None:
        self._send("click", {"nx": float(nx), "ny": float(ny), "tag": "nav_dbl1",
                             "wait": 0.2}, timeout=240)
        self._send("click", {"nx": float(nx), "ny": float(ny), "tag": "nav_dbl2",
                             "wait": float(wait)}, timeout=240)

    def key(self, k: str, wait: float = 1.2) -> None:
        self._send("key", {"key": str(k), "tag": f"nav_key_{k}", "wait": float(wait)},
                   timeout=180)
        time.sleep(0.05)

    def wheel(self, n: int, at: list[float], wait: float = 0.8) -> None:
        self._send("wheel", {"n": int(n), "at": at, "tag": "nav_wheel", "wait": float(wait)},
                   timeout=180)

    # ---------------------------------------------------------------- Controller 协议（阶段 1 适配）
    def _controller(self):
        """L0 协议方法按需委托 FastAgentController（与 FastAgentIO 共用同一实现）。"""
        if self._ctl is None:
            from dfauto.controller.fast import FastAgentController
            self._ctl = FastAgentController(tag="nav")
        return self._ctl

    def capture(self):
        return self._controller().capture()

    def foreground(self) -> bool:
        return self._controller().foreground()

    def health(self) -> dict:
        return self._controller().health()

    def metrics(self) -> dict:
        return self._controller().metrics()


class Navigator:
    def __init__(self, net_path: Path | str = NET_PATH, io: AgentIO | None = None,
                 verbose: bool = True, weighted: bool = True) -> None:
        self.net = json.loads(Path(net_path).read_text(encoding="utf-8"))
        self.io = io or AgentIO()
        self.verbose = verbose
        self.anchor = self.net["anchor"]
        self.plus = self.net.get("lobby_plus", {"nx": 0.845, "ny": 0.978})
        self.rec = self.net["recovery"]
        # 阶段3：v3 网络默认带权搜索 + 重试/失败出口；weighted=False 回退旧 BFS（回滚开关）
        self.weighted = bool(weighted) and str(self.net.get("version", "2")).startswith("3")
        self.edge_stats: dict[str, dict] = {}
        self._reroute_depth = 0

    # ---------------------------------------------------------------- 日志
    def log(self, msg: str) -> None:
        if self.verbose:
            print(f"[nav] {msg}", flush=True)

    # ---------------------------------------------------------------- 识别
    def _blob(self, lines: list[dict]) -> str:
        return "".join(_norm(z["text"]) for z in lines)

    def locate(self, lines: list[dict] | None = None) -> tuple[str | None, int]:
        from dfauto import perception as perception_mod

        if lines is None:
            lines, _ = self.io.cap("nav_locate")
        results = [perception_mod.TextLine(text=z["text"], score=float(z.get("score", 1.0)),
                                           box=(0.0, 0.0, 0.0, 0.0)) for z in lines]
        graph = perception_mod.StateGraph(nodes=self.net["nodes"])
        res = perception_mod.default().state_from_lines(results, graph=graph)
        return (res.key, int(res.score))

    def where(self) -> str | None:
        name, hits = self.locate()
        self.log(f"当前界面: {name} (hits={hits})")
        return name

    # ---------------------------------------------------------------- 动作执行
    def _exec(self, st: dict) -> None:
        typ = st.get("type")
        wait = float(st.get("wait", 1.5))
        if typ == "click":
            self.io.click(st["nx"], st["ny"], wait)
        elif typ == "double_click":
            self.io.double_click(st["nx"], st["ny"], wait)
        elif typ == "key":
            self.io.key(str(st.get("key", "esc")), wait)
        elif typ == "wheel":
            self.io.wheel(int(st.get("n", -3)), st.get("at", [0.5, 0.5]), wait)
        elif typ == "click_text":
            ok = self._click_text(st)
            if not ok and st.get("fallback"):
                self._exec(st["fallback"])
            time.sleep(float(st.get("wait", 1.5)))
        elif typ == "anchor_click":
            self.io.click(self.anchor["nx"], self.anchor["ny"], wait)
        else:
            raise ValueError(f"未知动作: {typ}")

    def _click_text(self, st: dict) -> bool:
        """在当前画面区域内按 OCR 文本查找并点击（自适应坐标）."""
        want = _norm(st["text"])
        region = st.get("region") or [0.0, 0.0, 1.0, 1.0]
        lines, _ = self.io.cap("nav_text")
        best = None
        for z in lines:
            if not (region[0] <= z["x"] <= region[2] and region[1] <= z["y"] <= region[3]):
                continue
            t = _norm(z["text"])
            if want and (want in t or t in want):
                best = z
                break
        if best is None:
            return False
        self.io.click(best["x"], best["y"], float(st.get("wait", 1.5)))
        return True

    # ---------------------------------------------------------------- 恢复
    def is_lobby(self, lines: list[dict]) -> bool:
        b = self._blob(lines)
        return any(t in b for t in self.rec["lobby_tokens"])

    def home(self, max_rounds: int = 4) -> bool:
        for _ in range(max_rounds):
            lines, _ = self.io.cap("nav_home_probe")
            if self.is_lobby(lines):
                self.log("已在大厅")
                return True
            b = self._blob(lines)
            if all(t in b for t in self.rec["mode_page_tokens"]):
                self.log("模式选择页 → 前往游玩")
                self.io.click(*self.rec["mode_page_continue"].values(), 3.0)
                self.io.click(*self.rec["mode_page_continue"].values(), 3.0)
                continue
            n = int(self.rec["escape_times"])
            self.log(f"回退 ESC×{n} + 锚点")
            for _ in range(n):
                self.io.key("esc", float(self.rec["post_escape_wait"]))
            self.io.click(self.anchor["nx"], self.anchor["ny"], 1.5)
            lines, _ = self.io.cap("nav_home_after_anchor")
            if self.is_lobby(lines):
                return True
            # 第一人称特勤处：TAB 回大厅
            self.io.key("tab", 1.6)
            lines, _ = self.io.cap("nav_home_after_tab")
            if self.is_lobby(lines):
                self.log("TAB 返回大厅")
                return True
        lines, _ = self.io.cap("nav_home_final")
        return self.is_lobby(lines)

    # ---------------------------------------------------------------- 路径
    def bfs(self, src: str, dst: str) -> list[dict] | None:
        """旧 BFS（回滚开关：weighted=False 时使用；不展开 from_any 通配边）。"""
        if src == dst:
            return []
        adj: dict[str, list[dict]] = {}
        for e in self.net["edges"]:
            if not e.get("enabled", True):
                continue
            if e.get("from"):
                adj.setdefault(str(e["from"]), []).append(e)
            for v in e.get("from_any", []):
                if v != "*":
                    adj.setdefault(str(v), []).append(e)
        q: deque[tuple[str, list[dict]]] = deque([(src, [])])
        seen = {src}
        while q:
            cur, path = q.popleft()
            for e in adj.get(cur, []):
                nxt = str(e["to"])
                if nxt in seen:
                    continue
                np = path + [e]
                if nxt == dst:
                    return np
                seen.add(nxt)
                q.append((nxt, np))
        return None

    def _require_ok(self, edge: dict) -> bool:
        need = edge.get("require_text")
        if not need:
            return True
        lines, _ = self.io.cap("nav_req")
        ok = _norm(need) in self._blob(lines)
        if not ok:
            self.log(f"前置条件缺失: {need}")
        return ok

    def _run_edge(self, edge: dict) -> bool:
        if not self._require_ok(edge):
            return False
        dst = str(edge["to"])
        acceptable = {dst, *[str(x) for x in edge.get("expect_any", [])]}
        src = edge.get("from") or "any"
        self.log(f"边 {src} → {dst}" + (f"（{edge['note']}）" if edge.get("note") else ""))
        for st in edge["steps"]:
            self._exec(st)
        time.sleep(0.6)
        name, _ = self.locate()
        if name in acceptable:
            self.log(f"  ✓ {name}")
            return True
        time.sleep(1.5)
        name, _ = self.locate()
        ok = name in acceptable
        self.log(f"  {'✓' if ok else '✗'} 期望 {dst} 实际 {name}")
        return ok

    # ---------------------------------------------------------------- 阶段3：带权搜索 + 失败出口
    @staticmethod
    def _edge_starts(edge: dict) -> list[str]:
        """边的合法起点：from + from_any（"*" 展开为全部节点在调用方处理）。"""
        starts = [str(edge["from"])] if edge.get("from") else []
        starts += [str(v) for v in edge.get("from_any", [])]
        return starts

    def _edges_from(self, node: str) -> list[dict]:
        out = []
        for e in self.net.get("edges", []):
            if not e.get("enabled", True):
                continue
            starts = self._edge_starts(e)
            if node in starts or "*" in starts:
                out.append(e)
        return out

    def find_path_weighted(self, src: str, dst: str, *,
                           max_risk: float | None = None,
                           allowed_verify: set[str] | None = None) -> list[dict] | None:
        """Dijkstra：按 edge.weight 求最低代价路径（v3 网络；含 from_any/* 处理）。"""
        if src == dst:
            return []
        if src not in self.net["nodes"] or dst not in self.net["nodes"]:
            return None
        import heapq

        dist: dict[str, float] = {src: 0.0}
        prev: dict[str, tuple[str, dict]] = {}
        pq: list[tuple[float, str]] = [(0.0, src)]
        done: set[str] = set()
        while pq:
            d, cur = heapq.heappop(pq)
            if cur in done:
                continue
            done.add(cur)
            if cur == dst:
                break
            for e in self._edges_from(cur):
                nxt = str(e["to"])
                if nxt == cur or nxt in done or nxt not in self.net["nodes"]:
                    continue
                if max_risk is not None and float(e.get("risk", 0.0)) > max_risk:
                    continue
                if allowed_verify is not None and str(e.get("verify", "unknown")) not in allowed_verify:
                    continue
                w = float(e.get("weight", 1.0))
                if d + w < dist.get(nxt, float("inf")):
                    dist[nxt] = d + w
                    prev[nxt] = (cur, e)
                    heapq.heappush(pq, (d + w, nxt))
        if dst not in dist:
            return None
        path: list[dict] = []
        cur = dst
        while cur != src:
            p, e = prev[cur]
            path.append(e)
            cur = p
        path.reverse()
        return path

    def load_edge_stats(self, path: str | Path | None = None) -> int:
        """读取 data/edge_stats.jsonl（监督层写）；无文件/空文件返回 0，不伪造统计。"""
        p = Path(path) if path else (Path(NET_PATH).resolve().parents[1] / "data" / "edge_stats.jsonl")
        self.edge_stats = {}
        if not p.exists():
            return 0
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            if rec.get("edge_id"):
                self.edge_stats[str(rec["edge_id"])] = rec
        if not self.edge_stats:
            return 0
        for e in self.net.get("edges", []):
            st = self.edge_stats.get(e.get("id", ""))
            if not st:
                continue
            attempts = max(1, int(st.get("attempts", 1)))
            successes = int(st.get("successes", 0))
            fail_rate = max(0.0, min(1.0, 1.0 - successes / attempts))
            base = float(e.get("cost", 1000.0)) / 1000.0
            e["weight"] = round(base * (1.0 + 2.0 * fail_rate) + 1.0 + 4.0 * float(e.get("risk", 0.5)), 3)
            e["stats"] = {"attempts": attempts, "successes": successes}
        return len(self.edge_stats)

    def _route_after_failure(self, edge: dict) -> str | None:
        """边失败后的出口：edge.on_error_next → node.on_error_next → None（回大厅兜底）。"""
        dst = edge.get("on_error_next")
        if not dst:
            src = edge.get("from") or "lobby"
            dst = self.net["nodes"].get(str(src), {}).get("recognition", {}).get("on_error_next")
        return str(dst) if dst else None

    def _run_edge_v3(self, edge: dict) -> str:
        """v3 边执行：retry 预算内重试；最终失败按 on_error_next 换路。

        返回 "ok" / "rerouted" / "failed"。
        """
        attempts = int(edge.get("retry", 1)) + 1
        for i in range(1, attempts + 1):
            if self._run_edge(edge):
                return "ok"
            if i < attempts:
                self.log(f"  边 {edge.get('id')} 失败（第{i}/{attempts}次），重试")
                time.sleep(float(edge.get("retry_wait", 0.4)))
        route = self._route_after_failure(edge)
        self.log(f"边 {edge.get('id')} 失败 {attempts} 次 → on_error_next={route}")
        if route is None:
            return "failed"
        if self._reroute_depth >= 2:
            self.log("换路深度超限 → failed")
            return "failed"
        if route == "lobby":
            self._reroute_depth += 1
            try:
                if self.home():
                    return "rerouted"
                return "failed"
            finally:
                self._reroute_depth -= 1
        cur, _ = self.locate()
        if cur == route:
            return "rerouted"
        self._reroute_depth += 1
        try:
            return "rerouted" if self.goto(route, max_attempts=1) else "failed"
        finally:
            self._reroute_depth -= 1

    def goto(self, target: str, max_attempts: int = 3) -> bool:
        if target not in self.net["nodes"]:
            self.log(f"节点不存在: {target}")
            return False
        for attempt in range(1, max_attempts + 1):
            cur, _ = self.locate()
            if cur == target:
                self.log(f"已到达 {target}")
                return True
            if cur is None:
                self.log(f"未能识别界面（第{attempt}次）→ 先回大厅")
                if not self.home():
                    continue
                cur = "lobby"
            if self.weighted:
                path = self.find_path_weighted(cur, target)
            else:
                path = self.bfs(cur, target)
            if path is None:
                self.log(f"无路径 {cur} → {target}")
                return False
            if self.weighted:
                self.log("带权路径: " + " → ".join(
                    [cur] + [f"{e['to']}({e.get('id', '?')},w={e.get('weight', 0):.1f})" for e in path]))
            else:
                self.log("路径: " + " → ".join([cur] + [e["to"] for e in path]))
            ok = True
            for e in path:
                now, _ = self.locate()
                if now == e["to"]:
                    self.log(f"已在 {now}，跳过边 {e.get('id', '?')}")
                    continue
                starts = self._edge_starts(e)
                if now in starts or "*" in starts:
                    if now != e.get("from") and now in starts:
                        self.log(f"当前 {now} 属于同族/任意起点，执行边 → {e['to']}")
                elif now != e.get("from"):
                    self.log(f"当前 {now} 与边起点 {e.get('from') or starts} 不符，回大厅重算")
                    if not self.home():
                        ok = False
                        break
                    ok = False
                    break
                status = self._run_edge_v3(e) if self.weighted else ("ok" if self._run_edge(e) else "failed")
                if status == "failed":
                    ok = False
                    break
                if status == "rerouted":
                    ok = False  # 已按失败出口换路，重新定位后重算路径
                    break
            if ok and (self.locate()[0] == target):
                return True
            if ok and self.locate()[0] != target:
                ok = False
            self.log(f"第{attempt}次导航失败 → 回大厅重试")
            self.home()
        return False

    # ---------------------------------------------------------------- 便捷入口
    def _match_catalog(self, caliber: str) -> dict | None:
        cat = self.net.get("bullet_catalog", [])
        want = _norm(caliber).replace("×", "x")
        for c in cat:
            n = _norm(c["name"]).replace("×", "x")
            if want == n or want in n or n in want:
                return c
        # 退化：按数字核心匹配
        digits = "".join(ch for ch in want if ch.isdigit())
        for c in cat:
            if digits and digits == "".join(ch for ch in _norm(c["name"]) if ch.isdigit()):
                return c
        return None

    def _sidebar_click_text(self, text: str) -> bool:
        lines, _ = self.io.cap("nav_sidebar")
        want = _norm(text)
        for z in lines:
            if z["x"] > 0.16 or not (0.16 <= z["y"] <= 0.96):
                continue
            t = _norm(z["text"])
            if want and (want in t or t in want or ("blk" in want and "blk" in t)):
                self.io.click(z["x"], z["y"], 2.0)
                return True
        return False

    def _grid_click_text(self, text: str) -> bool:
        lines, _ = self.io.cap("nav_grid")
        want = _norm(text)
        for z in lines:
            if z["x"] < 0.18 or z["y"] < 0.11 or z["y"] > 0.95:
                continue
            t = _norm(z["text"])
            if want and (want in t or t in want):
                self.io.click(z["x"], z["y"], 2.4)
                return True
        return False

    def open_bullet(self, caliber: str, item_name: str) -> bool:
        cal = self._match_catalog(caliber)
        if cal is None:
            self.log(f"口径不在目录: {caliber}")
            return False
        if not self.goto("tradehall_ammo"):
            return False
        # 确保弹药子菜单展开（若无口径可见则点一次弹药）
        lines, _ = self.io.cap("nav_ammo_probe")
        if not any(z["x"] < 0.16 and any(t in _norm(z["text"]) for t in
                                         ("mm", "blk", "magnum", "acp", "gauge"))
                   for z in lines):
            self.io.click(0.066, 0.454, 2.0)
        self.io.wheel(20, [0.09, 0.45], 0.8)
        for _ in range(int(cal.get("scroll_steps", 0))):
            self.io.wheel(-3, [0.09, 0.45], 0.9)
        if not self._sidebar_click_text(cal["name"]):
            fb = cal["click_norm"]
            self.io.click(fb[0], fb[1], 2.0)
        if item_name and not self._grid_click_text(item_name):
            # 退化为点击该口径记录的第一个弹种
            first = cal["items"][0] if cal.get("items") else None
            if first:
                self.io.click(first["click_norm"][0], first["click_norm"][1], 2.4)
        time.sleep(0.8)
        name, _ = self.locate()
        ok = name == "market_item_detail"
        self.log(f"open_bullet({caliber}, {item_name}) → {name} {'✓' if ok else '✗'}")
        return ok

    def goto_craft(self, facility: str = "bullets") -> bool:
        return self.goto(f"craft_{facility}")

    def click_recipe(self, name: str, region=(0.0, 0.1, 0.28, 0.96)) -> bool:
        lines, _ = self.io.cap("nav_recipe")
        want = _norm(name)
        for z in lines:
            if not (region[0] <= z["x"] <= region[2] and region[1] <= z["y"] <= region[3]):
                continue
            if want and want in _norm(z["text"]):
                self.io.click(z["x"], z["y"], 1.5)
                return True
        self.log(f"配方未找到: {name}")
        return False
