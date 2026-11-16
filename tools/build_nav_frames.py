# -*- coding: utf-8 -*-
"""阶段 3 回放帧构建：从**已有截图**离线构建导航回放帧库（不启动游戏/不发命令）.

做法：
  * 从 `_shots/` 中挑选客户端尺寸（900~1000 × 500~560）的已有实机截图候选；
  * 用 Perception 统一 OCR 得到文本行（记录为回放帧的 lines 基线）；
  * 用 ui_network 状态图分类得到 `expected_node`（**录制基线**，不是人工标注准确率）；
  * 每个节点最多 3 帧；`hits<2` 且歧义的不收录（标记 UNKNOWN，不伪造）；
  * 把选中的图片**复制**到 `tests/fixtures/nav_frames/`（源文件不动），
    索引记录源路径、SHA256、OCR 基线行、分类证据。

用法: python tools/build_nav_frames.py [--max 18]
输出: tests/fixtures/nav_frames/*.png + index.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

OUT = ROOT / "tests" / "fixtures" / "nav_frames"
SCREENS = ROOT / "tests" / "fixtures" / "screens"

# 优先级候选（已有截图；按目录/文件名挑选不同页面）
CANDIDATE_GLOBS = [
    "_shots/craft_obs/*.png",
    "_shots/e2e/*.png",
    "_shots/sell_verify/*.png",
    "_shots/batch_drill/probe_*.png",
    "_shots/craft_cycle/*.png",
    "_shots/045558_session_test.png",
    "_shots/045814_ensure_specops_fail.png",
    "_shots/client.png",
    "_shots/121211_failure.png",
    "_shots/124851_action_unknown.png",
    "_shots/131845_select_recipe_fail.png",
    "_shots/131916_select_recipe_fail.png",
    "_shots/134621_select_recipe_fail.png",
]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest().upper()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=18)
    ns = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)

    import cv2
    from dfauto import perception as P

    # 已在 stage2 fixtures 中的画面（复用，不重复复制）
    frames: list[dict] = []
    known_sha: dict[str, str] = {}
    idx_path = SCREENS / "index.json"
    if idx_path.exists():
        idx = json.loads(idx_path.read_text(encoding="utf-8"))
        for scr in idx["screens"]:
            known_sha[scr["sha256"]] = f"screens/{scr['file']}"
            lines = [{"text": d["text"], "score": d["score"], "nx": d["nx"], "ny": d["ny"]}
                     for d in scr["ocr_baseline"]]
            frames.append({"path": f"screens/{scr['file']}", "source_path": scr["source_path"],
                           "sha256": scr["sha256"], "size": scr["size"],
                           "kind": "real", "origin": "stage2_fixture",
                           "expected_node": scr["perception_state"],
                           "evidence": "stage2 fixture baseline", "ocr_lines": lines})

    cands: list[Path] = []
    seen = set(known_sha)
    for pat in CANDIDATE_GLOBS:
        for p in sorted(ROOT.glob(pat)):
            try:
                h = sha(p)
            except Exception:  # noqa: BLE001
                continue
            if h in seen:
                continue
            try:
                with __import__("PIL.Image").Image.open(p) as im:
                    w, hh = im.size
            except Exception:  # noqa: BLE001
                continue
            if not (900 <= w <= 1000 and 500 <= hh <= 560):
                continue
            seen.add(h)
            cands.append(p)

    p = P.default()
    graph = p._state_graph
    per_node: dict[str, int] = {}
    for f in frames:
        node = f.get("expected_node")
        if node:
            per_node[node] = per_node.get(node, 0) + 1

    accepted = skipped_unknown = 0
    for src in cands:
        if accepted >= ns.max:
            break
        img = cv2.imread(str(src))
        if img is None:
            continue
        h, w = img.shape[:2]
        lines = p.ocr(img, roi="full", use_cache=False)
        res = p.state_from_lines(lines)
        if not res.key:
            skipped_unknown += 1
            continue
        if res.score < 2 and not (res.score >= 1 and len(res.evidence) >= 1):
            skipped_unknown += 1
            continue
        if per_node.get(res.key, 0) >= 3:
            continue
        name = f"{res.key}__{len(frames):02d}.png"
        dst = OUT / name
        if not dst.exists():
            shutil.copy2(src, dst)
        rel = f"nav_frames/{name}"
        frames.append({"path": rel, "source_path": src.relative_to(ROOT).as_posix(),
                       "sha256": sha(dst), "size": [w, h], "kind": "real",
                       "origin": "shots_scan", "expected_node": res.key,
                       "evidence": res.evidence, "hits": res.score,
                       "ocr_lines": [{"text": ln.text, "score": round(float(ln.score), 2),
                                      "nx": round((ln.box[0] + ln.box[2]) / 2 / w, 4),
                                      "ny": round((ln.box[1] + ln.box[3]) / 2 / h, 4)}
                                     for ln in lines]})
        per_node[res.key] = per_node.get(res.key, 0) + 1
        accepted += 1
        print(f"accept {rel} <- {src.relative_to(ROOT)} node={res.key} hits={res.score} "
              f"evidence={res.evidence}")

    stats = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "note": "expected_node 为录制时当前状态图分类结果（回放基线/可重复性用），不是人工标注准确率",
        "candidate_count": len(cands),
        "accepted": accepted,
        "skipped_unknown_or_dup": skipped_unknown,
        "per_node_counts": per_node,
        "kinds": {"real": len(frames), "synthetic": 0},
    }
    index = {"version": 1, "frames": frames, "stats": stats}
    (OUT / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1) + "\n",
                                    encoding="utf-8")
    print(f"wrote {OUT / 'index.json'} frames={len(frames)} per_node={per_node}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
