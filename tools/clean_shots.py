"""截图目录清理：``_shots/`` 按「有用性」分级保留，默认只打印不删.

用户口径（2026-11-25）：
「保留关键出错问题的截图和用于制作坐标定位的地图，相当于地图实况级别的那些留下」。

分三档（判定顺序从上到下，先命中先生效）：

1. **坐标/校准/探针类 —— 永久保留**
   ``calib_*``、``probe_*``、``*_grid*``、``*_slots*``、``*_diag_*``、``*_anchor*``、
   ``*_locate*``、``*_map*``、``boot_*``。
   这些是「这个分辨率下按钮/格子在哪」的唯一证据，删了下次改布局要重新录。
2. **出错现场 —— 保留最近 N 天（默认 30）**
   文件名含 ``fail / miss / not_found / failure / timeout / unknown / blocked /
   mismatch / wrong / price_ / collapsed / 失败``。
3. **其余（``*_ok_*``、日常导航截图）—— 只保留最近 M 天（默认 3 天）**

同名伴生文件（``.txt`` / ``.json`` / ``.log``）跟着主图一起判定。

用法::

    python tools/clean_shots.py                 # 只统计，不删（默认）
    python tools/clean_shots.py --apply         # 真删（仍需 --yes 二次确认）
    python tools/clean_shots.py --apply --yes
    python tools/clean_shots.py --error-days 14 --ok-days 1
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHOTS = ROOT / "_shots"

# 1) 永久保留：坐标/校准/探针
KEEP_FOREVER = re.compile(
    r"(?:^|[/\\_])(?:calib|probe|boot)_|"
    r"(?:_grid|_slots|_diag_|_anchor|_locate|_map|map_)",
    re.IGNORECASE)
# 2) 出错现场
KEEP_ERRORS = re.compile(
    r"fail|miss|not_found|timeout|unknown|blocked|mismatch|wrong|"
    r"price_|collapsed|失败|notfound",
    re.IGNORECASE)

COMPANION = {".png": (".txt", ".json", ".log"),
             ".jpg": (".txt", ".json")}


def classify(path: Path) -> str:
    name = path.name
    if KEEP_FOREVER.search(name):
        return "coord"
    if KEEP_ERRORS.search(name):
        return "error"
    return "normal"


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}GB"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="清理 _shots 截图（默认只统计）")
    ap.add_argument("--apply", action="store_true", help="真的删除（默认只打印）")
    ap.add_argument("--yes", action="store_true", help="与 --apply 同用，跳过二次确认")
    ap.add_argument("--error-days", type=float, default=30.0, help="出错截图保留天数")
    ap.add_argument("--ok-days", type=float, default=3.0, help="普通截图保留天数")
    ap.add_argument("--show", type=int, default=15, help="每档打印前几个文件名")
    ap.add_argument("--dump", default="", help="把完整待删清单写到这个文件（留档用）")
    args = ap.parse_args(argv)

    if not SHOTS.is_dir():
        print(f"没有目录：{SHOTS}")
        return 1
    now = time.time()
    buckets: dict[str, list[tuple[Path, float]]] = {"coord": [], "error": [], "normal": []}
    for p in SHOTS.iterdir():
        if not p.is_file():
            continue
        try:
            mt = p.stat().st_mtime
        except OSError:
            continue
        buckets[classify(p)].append((p, mt))

    err_cut = now - args.error_days * 86400
    ok_cut = now - args.ok_days * 86400

    def doomed(kind: str) -> list[tuple[Path, float]]:
        if kind == "normal":
            return [(p, m) for p, m in buckets["normal"] if m < ok_cut]
        if kind == "error":
            return [(p, m) for p, m in buckets["error"] if m < err_cut]
        return []

    plan: list[Path] = []
    # 伴生文件：主图要删 → 同名 .txt/.json/.log 一起删；主图永久保留 → 伴生也保留
    gone_stems = {p.with_suffix("") for p, _ in doomed("normal") + doomed("error")}
    for kind in ("normal", "error"):
        for p, _ in doomed(kind):
            plan.append(p)
    for p in SHOTS.iterdir():
        if p.is_file() and p.stem in gone_stems and p.suffix.lower() in (".txt", ".json", ".log"):
            plan.append(p)
    plan = sorted(set(plan))

    total = 0
    for p in plan:
        try:
            total += p.stat().st_size
        except OSError:
            pass

    print(f"目录：{SHOTS}")
    print(f"坐标/校准类（永久保留）：{len(buckets['coord'])} 个")
    print(f"出错现场（保留 {args.error_days:.0f} 天）：{len(buckets['error'])} 个，"
          f"其中过期 {len(doomed('error'))} 个")
    print(f"普通截图（保留 {args.ok_days:.0f} 天）：{len(buckets['normal'])} 个，"
          f"其中过期 {len(doomed('normal'))} 个")
    print(f"拟删除合计：{len(plan)} 个文件 / {human(total)}")
    for kind in ("normal", "error"):
        rows = doomed(kind)[:args.show]
        if rows:
            print(f"\n[{kind}] 示例：")
            for p, mt in rows:
                print(f"  {time.strftime('%m-%d %H:%M', time.localtime(mt))}  "
                      f"{human(p.stat().st_size):>8}  {p.name}")

    if args.dump and plan:
        try:
            lines = [f"# 待删清单 {time.strftime('%Y-%m-%d %H:%M:%S')}  "
                     f"{len(plan)} 个 / {human(total)}",
                     f"# 规则：普通截图留 {args.ok_days:.0f} 天、出错留 {args.error_days:.0f} 天、"
                     f"坐标/校准类永久保留"]
            for p in plan:
                try:
                    st = p.stat()
                    lines.append(f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(st.st_mtime))}"
                                 f"\t{st.st_size}\t{p.name}")
                except OSError:
                    lines.append(f"?\t0\t{p.name}")
            Path(args.dump).write_text("\n".join(lines) + "\n", encoding="utf-8")
            print(f"\n完整清单已写入：{args.dump}")
        except OSError as exc:
            print(f"清单写不进 {args.dump}：{exc}")

    if not args.apply:
        print("\n（只是统计。要真删加 --apply --yes）")
        return 0
    if not plan:
        print("没有要删的。")
        return 0
    if not args.yes:
        print(f"\n即将删除 {len(plan)} 个文件、释放 {human(total)}。")
        print("确认无误后重新执行：--apply --yes")
        return 2

    removed = 0
    freed = 0
    for p in plan:
        try:
            size = p.stat().st_size
            os.remove(p)
            removed += 1
            freed += size
        except OSError as exc:
            print(f"  删不掉 {p.name}：{exc}")
    print(f"已删除 {removed} 个，释放 {human(freed)}。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
