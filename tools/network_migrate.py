# -*- coding: utf-8 -*-
"""阶段 3：UI 网络 v2 → v3 迁移 + 结构修复 + 校验（可重复、可 --check）.

源：`data/ui_network_v2.json`（阶段 0/2 的 v2.0 冻结快照，SHA256=A96CC9…）
证据：
  * `data/rois.json`（校准 ROI；节点识别算法 `ocr_roi` 的 ROI 候选）
  * `tests/fixtures/nav_frames/index.json`（回放帧，节点 verify/ROI 证据用）
输出：`data/ui_network.json`（v3.0）+ `data/node_recognition_evidence.json`（ROI 证据缓存）

v3 相对 v2 新增：
  节点：`recognition`（algorithm / rois / threshold / max_times / on_error_next / verify /
        frames_real / frames_synthetic / evidence）
  边：  `id` / `type` / `timeout` / `retry` / `cost` / `weight` / `risk` / `verify` /
        `on_error_next` / `subroutine` / `submit`(恒 false) / `enabled`
  修复：3 条悬空边目标节点（nav_仓库/nav_特战干员/nav_改枪台）补齐；
        esc_menu（任意页 ESC）与 market_sell_dialog（出售页↔上架表单）交互边补齐；
  校验：dangling / orphans / unreachable / verify 统计 / UNKNOWN 覆盖清单。

节点 `ocr_roi` 证据规则（不伪造）：
  * 只允许与节点语义匹配的校准 ROI 前缀（如 specops→specops_home.*、sell→sell.*）；
  * 候选 ROI 必须在该节点**实机回放帧**上真实 OCR 出签名 token（缓存于
    `data/node_recognition_evidence.json`，以 nav_frames 索引哈希为指纹）；
  * 找不到满足 min_hits 的 ROI → 退回 `signature` 文本规则并标注证据，不虚报 ROI。

用法:
  python tools/network_migrate.py            # 写入 v3（首次会做 ROI OCR 证据，~1min）
  python tools/network_migrate.py --check    # 校验 v3 与源/证据同步（不写）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
V2_PATH = ROOT / "data" / "ui_network_v2.json"
OUT = ROOT / "data" / "ui_network.json"
ROIS = ROOT / "data" / "rois.json"
NAV_FRAMES = ROOT / "tests" / "fixtures" / "nav_frames" / "index.json"
EVIDENCE_CACHE = ROOT / "data" / "node_recognition_evidence.json"
FIXTURES = ROOT / "tests" / "fixtures"

SCHEMA_VERSION = "3.0"
REQUIRED_NODE_FIELDS = ["layer", "signature", "min_hits", "recognition"]
REQUIRED_EDGE_FIELDS = ["id", "from", "to", "steps", "type", "timeout", "retry",
                        "cost", "weight", "risk", "verify", "submit", "enabled"]

# 节点语义 -> 允许的校准 ROI 前缀（避免拿别的页面的 ROI 冒充证据）
NODE_ROI_PREFIX = {
    "lobby": [], "mode_select": [], "specops_3d": ["specops_home"],
    "specops": ["specops_home"],
    "facility_bullets": ["facility_detail"], "facility_tech": ["facility_detail"],
    "facility_pharma": ["facility_detail"], "facility_armor": ["facility_detail"],
    "craft_bullets": ["production", "facility_detail"],
    "craft_pharma": ["production", "facility_detail"],
    "craft_armor": ["production", "facility_detail"],
    "dept_hub": ["department"], "exchange_hub": ["department"], "exchange_collect": ["department"],
    "tradehall_buy": ["market"], "tradehall_ammo": ["market"], "tradehall_history": ["market"],
    "market_item_detail": ["market"],
    "tradehall_sell": ["sell"], "market_sell_dialog": ["sell"],
    "esc_menu": [], "autofill_dialog": [], "reward_popup": [],
}


def norm(s: str) -> str:
    return "".join(str(s or "").split()).lower()


def load_json(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


def load_frames() -> tuple[dict, str]:
    if NAV_FRAMES.exists():
        raw = NAV_FRAMES.read_bytes()
        return json.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest()
    return {"frames": []}, ""


def load_rois() -> dict:
    return load_json(ROIS).get("rois", {}) if ROIS.exists() else {}


def edge_type(steps: list[dict]) -> str:
    kinds = {str(s.get("type", "")) for s in steps}
    if kinds <= {"click"}:
        return "click"
    if kinds <= {"key"}:
        return "key"
    if kinds <= {"click_text"}:
        return "click_text"
    if kinds <= {"wheel"}:
        return "wheel"
    return "sequence"


def edge_cost(steps: list[dict]) -> float:
    total = 0.0
    for s in steps:
        wait = float(s.get("wait", 0.0))
        base = 900.0 if s.get("type") == "click_text" else 500.0
        total += wait * 1000.0 + base
    return round(total + 400.0, 1)


def edge_risk(verify: str) -> float:
    return {"fixture": 0.05, "synthetic": 0.20, "unknown": 0.50}.get(verify, 0.50)


def compute_weight(cost_ms: float, risk: float) -> float:
    return round(cost_ms / 1000.0 + 1.0 + 4.0 * risk, 3)


# ---------------------------------------------------------------- 节点识别证据（ROI 选择）
def _load_roi_evidence(fingerprint: str) -> dict:
    if EVIDENCE_CACHE.exists():
        try:
            d = load_json(EVIDENCE_CACHE)
            if d.get("frames_fingerprint") == fingerprint and isinstance(d.get("nodes"), dict):
                return d["nodes"]
        except Exception:  # noqa: BLE001
            pass
    return {}


def _roi_hits(p, img, roi_name: str, sig: list[str]) -> list[str]:
    lines = p.ocr(img, roi=roi_name, scale=1.5, use_cache=False)
    blob = "".join(norm(ln.text) for ln in lines)
    return [t for t in sig if t in blob]


def build_node_recognition(nodes: dict, frames: list[dict], rois: dict, fingerprint: str) -> None:
    import cv2

    from dfauto import perception as perception_mod

    calibrated = {k: v for k, v in rois.items() if v.get("calibrated") and k != "full"}
    per_node_frames: dict[str, list[dict]] = {}
    for fr in frames:
        if fr.get("kind") == "real" and fr.get("expected_node"):
            per_node_frames.setdefault(fr["expected_node"], []).append(fr)

    cached = _load_roi_evidence(fingerprint)
    p = perception_mod.default()
    fresh: dict[str, dict] = {}
    for name, node in nodes.items():
        mh = int(node.get("min_hits", 1))
        sig = [norm(t) for t in node.get("signature", []) if t]
        frs = per_node_frames.get(name, [])
        if name in cached:
            algo = cached[name]["algorithm"]
            chosen = list(cached[name]["rois"])
            evidence = cached[name]["evidence"]
        elif frs and sig:
            prefixes = NODE_ROI_PREFIX.get(name, [])
            cands: list[tuple[str, int]] = []
            first = frs[0]
            img = cv2.imread(str(FIXTURES / first["path"]))
            lines = first.get("ocr_lines", [])
            for rname in calibrated:
                if not any(rname.startswith(px + ".") or rname == px for px in prefixes):
                    continue
                x0, y0, x1, y1 = calibrated[rname]["roi"]
                covered = 0
                for tok in sig:
                    hit = next((d for d in lines if tok in norm(d.get("text", ""))), None)
                    if hit and x0 <= float(hit["nx"]) <= x1 and y0 <= float(hit["ny"]) <= y1:
                        covered += 1
                if covered:
                    area = (x1 - x0) * (y1 - y0)
                    cands.append((rname, covered, area))
            cands.sort(key=lambda t: (-t[1], t[2]))
            cands = [(r, c) for r, c, _a in cands][:3]
            algo, chosen, evidence = "signature", [], ""
            if img is not None:
                for rname, _cov in cands:
                    toks = _roi_hits(p, img, rname, sig)
                    if len(toks) >= mh:
                        algo, chosen = "ocr_roi", [rname]
                        evidence = f"{rname} 在回放帧真实 OCR 出 {len(toks)} 个 token={toks}（≥min_hits={mh}）"
                        break
                if not chosen and mh > 1 and len(cands) >= 2:
                    for i in range(len(cands)):
                        for j in range(i + 1, len(cands)):
                            a, b = cands[i][0], cands[j][0]
                            toks = set(_roi_hits(p, img, a, sig)) | set(_roi_hits(p, img, b, sig))
                            if len(toks) >= mh:
                                algo, chosen = "ocr_roi", [a, b]
                                evidence = f"{a}+{b} 组合在回放帧 OCR 出 {len(toks)} 个 token（≥min_hits={mh}）"
                                break
                        if chosen:
                            break
            if not chosen:
                evidence = f"无匹配的校准 ROI 能稳定命中签名（{len(frs)} 帧样本）；采用整帧 signature 文本规则"
        elif frs:
            algo, chosen, evidence = "unknown", [], "节点无 signature 文本（UNKNOWN）"
        else:
            algo, chosen, evidence = "signature", [], "无实机回放帧样本（UNKNOWN），仅 signature 文本规则"
        fresh[name] = {"algorithm": algo, "rois": chosen, "evidence": evidence}
        node["recognition"] = {
            "algorithm": algo,
            "rois": chosen,
            "threshold": mh,
            "max_times": 2,
            "on_error_next": None if name == "lobby" else "lobby",
            "verify": "fixture" if frs else "unknown",
            "frames_real": len(frs),
            "frames_synthetic": 0,
            "evidence": evidence,
        }
    EVIDENCE_CACHE.write_text(json.dumps(
        {"frames_fingerprint": fingerprint, "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
         "nodes": fresh}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- 主构建
def build() -> dict:
    v2 = load_json(V2_PATH)
    rois = load_rois()
    frames_index, fingerprint = load_frames()
    frames = frames_index.get("frames", [])

    nodes = json.loads(json.dumps(v2["nodes"], ensure_ascii=False))
    edges = json.loads(json.dumps(v2["edges"], ensure_ascii=False))

    placeholders = {
        "nav_仓库": ("大厅顶栏「仓库」入口页；阶段3 补占位节点以消除悬空边，无样本 UNKNOWN", 1),
        "nav_特战干员": ("大厅顶栏「特战干员」入口页；无样本 UNKNOWN", 1),
        "nav_改枪台": ("大厅顶栏「改枪台」入口页；无样本 UNKNOWN", 1),
    }
    for name, (note, layer) in placeholders.items():
        nodes[name] = {
            "layer": layer, "domain": "game", "signature": [], "min_hits": 1,
            "priority": 0, "note": note,
        }

    # 6H：技术中心详情页（真实 6G 标题 ROI 确认）
    nodes["facility_tech"] = {
        "layer": 2, "domain": "game",
        "signature": ["技术中心", "制造"], "min_hits": 2, "priority": 15,
        "negative": ["参考价格"],
        "note": "技术中心详情浮层（6G 真实进入；标题 ROI=技术中心）",
    }
    # 6H：工作台节点收窄；旧“满级”签名会与所有设施详情冲突。
    nodes["facility_bullets"].update({
        "signature": ["工作台", "制造"], "min_hits": 2,
        "negative": ["技术中心", "参考价格"],
        "note": "工作台设施详情浮层（旧 facility_bullets 语义收窄）",
    })
    # 6I：制药台/防具台真实进入并采集标题 ROI 后收窄。
    nodes["facility_pharma"].update({
        "signature": ["制药台", "制造"], "min_hits": 2, "priority": 15,
        "negative": ["防具台", "技术中心", "工作台", "升级制造", "参考价格"],
        "note": "制药台详情浮层（6I 真实进入；标题 ROI=制药台）",
    })
    nodes["facility_armor"].update({
        "signature": ["防具台", "制造"], "min_hits": 2, "priority": 15,
        "negative": ["制药台", "技术中心", "工作台", "升级制造", "参考价格"],
        "note": "防具台详情浮层（6I 真实进入；标题 ROI=防具台）",
    })

    edges += [
        {"from": "tradehall_buy", "to": "market_item_detail",
         "steps": [{"type": "click", "nx": 0.12, "ny": 0.25, "wait": 2.0}],
         "note": "购买列表点第一张物品卡（示例坐标；无回放样本 UNKNOWN，需实机校准）",
         "nav_only": True},
        {"from": "tradehall_sell", "to": "market_sell_dialog",
         "steps": [{"type": "click", "nx": 0.66, "ny": 0.22, "wait": 2.0}],
         "note": "点仓库第一格打开「上架物品」表单（2026-11-15 13:08 实机验证过流程）",
         "nav_only": True},
        {"from": "market_sell_dialog", "to": "tradehall_sell",
         "steps": [{"type": "key", "key": "esc", "wait": 1.6}],
         "note": "仅确认表单存在后 ESC 返回出售页（审计 §4.5：无表单 ESC 会退出交易行）",
         "nav_only": True},
        {"from_any": ["*"], "to": "esc_menu",
         "steps": [{"type": "key", "key": "esc", "wait": 1.0}],
         "note": "任意页 ESC 打开退出侧边栏（高风险路径，默认权重高；不得用于提交场景）",
         "nav_only": True},
        {"from": "esc_menu", "to": "lobby",
         "steps": [{"type": "key", "key": "esc", "wait": 1.2}],
         "note": "退出侧边栏返回大厅", "nav_only": True},
        # 6G 真实导航：大厅→specops→技术中心→ESC→specops→ESC→lobby。
        {"from": "specops", "to": "facility_tech",
         "steps": [{"type": "click_text", "text": "技术中心", "wait": 2.2}],
         "note": "6G 真实：specops 精确 OCR 技术中心进入详情", "nav_only": True,
         "_verify_override": "fixture"},
        {"from": "facility_tech", "to": "specops",
         "steps": [{"type": "key", "key": "esc", "wait": 1.8}],
         "note": "6G 真实：技术中心 ESC 返回 specops", "nav_only": True,
         "_verify_override": "fixture"},
        {"from": "specops", "to": "lobby",
         "steps": [{"type": "key", "key": "esc", "wait": 1.8}],
         "note": "6G 真实：specops ESC 返回 lobby", "nav_only": True,
         "_verify_override": "fixture"},
    ]
    # 6H：工作台入口改为文本定位；技术中心入口不得复用 E016 坐标。
    for e in edges:
        if e.get("from") == "specops" and e.get("to") == "facility_bullets":
            e["steps"] = [{"type": "click_text", "text": "工作台", "wait": 2.2}]
            e["note"] = "工作台入口：specops 精确 OCR 工作台（6G 未进入，synthetic）"
        if e.get("from") == "specops" and e.get("to") == "facility_pharma":
            e["steps"] = [{"type": "click_text", "text": "制药台", "wait": 2.2}]
            e["note"] = "6I 真实：specops 精确 OCR 制药台进入详情"
            e["_verify_override"] = "fixture"
        if e.get("from") == "facility_pharma" and e.get("to") == "specops":
            e["note"] = "6I 真实：制药台 ESC 返回 specops"
            e["_verify_override"] = "fixture"
        if e.get("from") == "specops" and e.get("to") == "facility_armor":
            e["steps"] = [{"type": "click_text", "text": "防具台", "wait": 2.2}]
            e["note"] = "6I 真实：specops 精确 OCR 防具台进入详情"
            e["_verify_override"] = "fixture"
        if e.get("from") == "facility_armor" and e.get("to") == "specops":
            e["note"] = "6I 真实：防具台 ESC 返回 specops"
            e["_verify_override"] = "fixture"

    build_node_recognition(nodes, frames, rois, fingerprint)

    for i, e in enumerate(edges):
        e["id"] = f"E{i:03d}"
        e.setdefault("from", None)
        verify_override = e.pop("_verify_override", None)
        e["type"] = edge_type(e.get("steps", []))
        cost = edge_cost(e.get("steps", []))
        e["cost"] = cost
        e["timeout"] = round(max(10.0, cost / 1000.0 + 5.0), 1)
        e["retry"] = 1
        src = str(e.get("from") or "")
        dst = str(e.get("to"))
        src_ok = nodes.get(src, {}).get("recognition", {}).get("verify") == "fixture"
        dst_ok = nodes.get(dst, {}).get("recognition", {}).get("verify") == "fixture"
        if verify_override:
            e["verify"] = verify_override
            e["verify_note"] = "6G 真实导航验证（非回放 mock）"
        elif src_ok or dst_ok:
            e["verify"] = "synthetic"  # 端点有实机帧，但转移仅回放 mock 验证
            if not (src_ok and dst_ok):
                e["verify_note"] = "仅一端有实机帧样本"
        else:
            e["verify"] = "unknown"
        e["risk"] = edge_risk(e["verify"])
        if e.get("from_any") and "*" in e.get("from_any", []):
            e["risk"] = 0.90
        if e["to"] == "market_sell_dialog" and e.get("type") == "key":
            e["risk"] = max(e["risk"], 0.60)
        e["weight"] = compute_weight(cost, e["risk"])
        e["on_error_next"] = None if e.get("from_any") and "*" in e.get("from_any", []) else "lobby"
        e["subroutine"] = None
        e["submit"] = False
        e["enabled"] = True
        e.setdefault("expect_any", [])
        e.setdefault("require_text", None)

    # 6H 安全：设施详情入口/返回边一次性执行，禁止自动 retry / 自动 home。
    facility_states = {"facility_tech", "facility_bullets", "facility_pharma", "facility_armor"}
    one_shot_pairs = {("specops", "facility_tech"), ("facility_tech", "specops"),
                      ("specops", "facility_bullets"), ("facility_bullets", "specops"),
                      ("specops", "facility_pharma"), ("facility_pharma", "specops"),
                      ("specops", "facility_armor"), ("facility_armor", "specops"),
                      ("specops", "lobby")}
    for e in edges:
        pair = (str(e.get("from") or ""), str(e.get("to") or ""))
        if pair in one_shot_pairs:
            e["retry"] = 0
            e["on_error_next"] = None
    for name in facility_states:
        if name in nodes and nodes[name].get("recognition"):
            nodes[name]["recognition"]["on_error_next"] = None

    # ---------------- 校验
    dangling, orphans = [], []
    for e in edges:
        for key in ("from", "to"):
            v = e.get(key)
            if v and v not in nodes:
                dangling.append({"edge": e["id"], "missing": v, "field": key})
        for v in e.get("from_any", []):
            if v != "*" and v not in nodes:
                dangling.append({"edge": e["id"], "missing": v, "field": "from_any"})
        if e.get("on_error_next") and e["on_error_next"] not in nodes:
            dangling.append({"edge": e["id"], "missing": e["on_error_next"], "field": "on_error_next"})
    in_deg = {n: 0 for n in nodes}
    out_deg = {n: 0 for n in nodes}
    for e in edges:
        if e.get("from"):
            out_deg[e["from"]] = out_deg.get(e["from"], 0) + 1
        in_deg[e["to"]] = in_deg.get(e["to"], 0) + 1
        for v in e.get("from_any", []):
            if v == "*":
                for n in nodes:
                    out_deg[n] = out_deg.get(n, 0) + 1
    for n in nodes:
        if in_deg[n] == 0 and out_deg[n] == 0:
            orphans.append(n)

    adj: dict[str, list[str]] = {n: [] for n in nodes}
    for e in edges:
        if not e.get("enabled", True):
            continue
        starts = list(e.get("from_any", []))
        if e.get("from"):
            starts.append(e["from"])
        if "*" in starts:
            starts = list(nodes)
        for s in starts:
            if s in nodes:
                adj.setdefault(s, []).append(e["to"])
    seen, stack = {"lobby"}, ["lobby"]
    while stack:
        cur = stack.pop()
        for nxt in adj.get(cur, []):
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    unreachable = sorted(set(nodes) - seen)

    missing_node_fields = {n: [f for f in REQUIRED_NODE_FIELDS if f not in node]
                           for n, node in nodes.items() if any(f not in node for f in REQUIRED_NODE_FIELDS)}
    missing_edge_fields = {e["id"]: [f for f in REQUIRED_EDGE_FIELDS if f not in e]
                           for e in edges if any(f not in e for f in REQUIRED_EDGE_FIELDS)}
    edge_verify_counts: dict[str, int] = {}
    for e in edges:
        edge_verify_counts[e["verify"]] = edge_verify_counts.get(e["verify"], 0) + 1
    node_verify_counts: dict[str, int] = {}
    for n in nodes.values():
        v = n.get("recognition", {}).get("verify", "unknown")
        node_verify_counts[v] = node_verify_counts.get(v, 0) + 1
    unknown_nodes = sorted(n for n, v in nodes.items()
                           if v.get("recognition", {}).get("verify") == "unknown")
    unknown_edges = sorted(e["id"] for e in edges if e["verify"] == "unknown")

    return {
        "version": SCHEMA_VERSION,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "generated_from": ["data/ui_network_v2.json", "data/rois.json",
                           "tests/fixtures/nav_frames/index.json"],
        "schema": {
            "node_required": REQUIRED_NODE_FIELDS,
            "edge_required": REQUIRED_EDGE_FIELDS,
            "verify_vocab": ["fixture", "synthetic", "unknown"],
            "submit_rule": "所有导航边 submit=false；提交类动作不属于导航网络",
            "weight_rule": "weight = cost_ms/1000 + 1.0 + 4*risk（risk: fixture .05/synthetic .20/unknown .50；高危 ESC 边额外加权）",
        },
        "coords": v2.get("coords"),
        "anchor": v2.get("anchor"),
        "lobby_plus": v2.get("lobby_plus"),
        "recovery": v2.get("recovery"),
        "domains": v2.get("domains"),
        "bullet_catalog": v2.get("bullet_catalog"),
        "nodes": nodes,
        "edges": edges,
        "validation": {
            "node_count": len(nodes), "edge_count": len(edges),
            "dangling": dangling, "orphans": orphans, "unreachable": unreachable,
            "missing_node_fields": missing_node_fields,
            "missing_edge_fields": missing_edge_fields,
            "node_verify_counts": node_verify_counts,
            "edge_verify_counts": edge_verify_counts,
            "unknown_nodes": unknown_nodes, "unknown_edges": unknown_edges,
            "edge_stats_file": "data/edge_stats.jsonl（监督层写；阶段3 为空文件，无伪造统计）",
        },
    }


def structure_view(d: dict) -> dict:
    x = json.loads(json.dumps(d, ensure_ascii=False))
    x.pop("generated_at", None)
    return x


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ns = ap.parse_args()
    built = build()
    if ns.check:
        if not OUT.exists():
            print("FAIL: data/ui_network.json 不存在（先运行本脚本）")
            return 1
        cur = json.loads(OUT.read_text(encoding="utf-8"))
        if structure_view(cur) != structure_view(built):
            print("FAIL: data/ui_network.json 与源/证据不同步（请重跑 network_migrate.py）")
            return 1
        print("PASS: data/ui_network.json v3 与 v2 源/帧证据同步")
        return 0
    OUT.write_text(json.dumps(built, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    stats = built["validation"]
    print(f"wrote {OUT}  nodes={stats['node_count']} edges={stats['edge_count']} "
          f"dangling={len(stats['dangling'])} orphans={len(stats['orphans'])} "
          f"unreachable={stats['unreachable']}")
    print("edge verify:", stats["edge_verify_counts"], "node verify:", stats["node_verify_counts"])
    print("unknown edges:", stats["unknown_edges"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
