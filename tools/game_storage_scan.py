# -*- coding: utf-8 -*-
"""游戏本体「存储层」只读扫描：目录结构 / 文本文件 / 关键词命中.

只读：不写任何游戏目录文件。
输出：
  data/game_storage_inventory.json   目录与文件清单
  data/game_storage_hits.jsonl       关键词命中（含 snippet）
  data/game_storage_report.md        概要报告
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GAME = Path(r"D:\WeGameApps\rail_apps\DeltaForce(2001918)")
OUT = ROOT / "data"
OUT.mkdir(parents=True, exist_ok=True)

TEXT_EXT = {".ini", ".json", ".xml", ".txt", ".log", ".lua", ".cfg", ".conf",
            ".yaml", ".yml", ".html", ".htm", ".js", ".css", ".md", ".csv"}
KEYWORDS = [
    "300 BLK", "TTV", "航天冷却剂", "高级燃料", "盒装挂耳咖啡", "海盗弯刀",
    "交易行", "特勤处", "制造", "上架", "兑换", "仓库", "部门", "医疗部门",
    "recipe", "market", "item_id", "itemid", "price", "warehouse", "craft",
    "specops", "deliver", "trade", "auction", "order", "uistate", "defense",
]


def utf16_strings(data: bytes, min_len: int = 4, limit: int = 200000) -> list[str]:
    """从字节流中提取 UTF-16LE 可打印字符串."""
    out = []
    i, n = 0, len(data)
    buf = []
    while i + 1 < n:
        c = data[i] | (data[i + 1] << 8)
        if 32 <= c < 0x4E00 or 0x4E00 <= c <= 0x9FFF or c in (9, 10, 13):
            buf.append(chr(c))
            i += 2
        else:
            if len(buf) >= min_len:
                out.append("".join(buf))
                if len(out) >= limit:
                    return out
            buf.clear()
            i += 2
    if len(buf) >= min_len:
        out.append("".join(buf))
    return out


def ascii_strings(data: bytes, min_len: int = 4, limit: int = 200000) -> list[str]:
    out = []
    for m in re.finditer(rb"[\x20-\x7e]{4,}", data):
        out.append(m.group().decode("ascii", "ignore"))
        if len(out) >= limit:
            break
    return out


def scan_file(p: Path) -> dict:
    data = p.read_bytes()
    info = {"path": str(p), "size": len(data), "hits": []}
    if len(data) > 30 * 1024 * 1024 or len(data) < 8:
        return info
    texts = ascii_strings(data)
    if p.suffix.lower() not in TEXT_EXT:
        texts = texts + utf16_strings(data)
    blob = "\n".join(texts)
    if not blob:
        return info
    low = blob.lower()
    for kw in KEYWORDS:
        k = kw.lower()
        idx = low.find(k)
        if idx < 0:
            continue
        info["hits"].append({"kw": kw, "snippet": blob[max(0, idx - 120): idx + 200]})
        if len(info["hits"]) >= 8:
            break
    return info


def main() -> int:
    if not GAME.exists():
        print("游戏目录不存在:", GAME)
        return 1
    dirs: dict[str, int] = {}
    ext_count: Counter = Counter()
    ext_size: Counter = Counter()
    total_files = 0
    total_size = 0
    hits_files: list[dict] = []
    for p in GAME.rglob("*"):
        if not p.is_file():
            continue
        total_files += 1
        try:
            sz = p.stat().st_size
        except OSError:
            continue
        total_size += sz
        ext = p.suffix.lower() or "<none>"
        ext_count[ext] += 1
        ext_size[ext] += sz
        rel = str(p.relative_to(GAME))
        top = rel.split("\\")[0]
        dirs[top] = dirs.get(top, 0) + 1
        if len(hits_files) > 4000:
            continue
        # 只扫小体积、可能是文本/配置/日志的文件
        if sz > 30 * 1024 * 1024:
            continue
        if ext not in TEXT_EXT and not (sz < 4 * 1024 * 1024 and ext in {".dat", ".bin", ".nn", ".pkg", ".pak"}):
            continue
        try:
            info = scan_file(p)
        except OSError:
            continue
        if info["hits"]:
            hits_files.append(info)

    inv = {
        "game_root": str(GAME),
        "total_files": total_files,
        "total_size_mb": round(total_size / 1024 / 1024, 1),
        "top_level": dirs,
        "ext_count": dict(ext_count.most_common(30)),
        "ext_size_mb": {k: round(v / 1024 / 1024, 1) for k, v in ext_size.most_common(30)},
        "scanned_at": datetime.now().isoformat(timespec="seconds"),
    }
    (OUT / "game_storage_inventory.json").write_text(
        json.dumps(inv, ensure_ascii=False, indent=1), encoding="utf-8")

    with (OUT / "game_storage_hits.jsonl").open("w", encoding="utf-8") as f:
        for h in hits_files:
            f.write(json.dumps(h, ensure_ascii=False) + "\n")

    # 报告
    lines = ["# 游戏本体存储层只读扫描报告", "",
             f"- 游戏根目录：`{GAME}`",
             f"- 文件总数：{total_files}，总大小：{total_size/1024/1024/1024:.1f} GB",
             f"- 扫描时间：{inv['scanned_at']}", "",
             "## 顶层目录文件数", ""]
    for k, v in sorted(dirs.items(), key=lambda x: -x[1]):
        lines.append(f"- `{k}`：{v}")
    lines += ["", "## 扩展名分布（前 20）", ""]
    for k, v in ext_count.most_common(20):
        lines.append(f"- `{k}`：{v} 个 / {ext_size[k]/1024/1024:.1f} MB")
    lines += ["", "## 关键词命中文件（前 60）", ""]
    for h in hits_files[:60]:
        rel = Path(h["path"]).relative_to(GAME)
        lines.append(f"- `{rel}`（{h['size']} B）")
        for hit in h["hits"][:3]:
            snip = hit["snippet"].replace("\n", " ")[:160]
            lines.append(f"    - 【{hit['kw']}】{snip}")
    (OUT / "game_storage_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(json.dumps({k: inv[k] for k in ("total_files", "total_size_mb", "top_level")},
                     ensure_ascii=False, indent=1))
    print("命中文件数:", len(hits_files))
    print("报告:", OUT / "game_storage_report.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
