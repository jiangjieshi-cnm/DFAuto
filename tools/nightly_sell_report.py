# -*- coding: utf-8 -*-
"""夜间出售调度「日报」生成器（供 Windows 计划任务 07:05 调用）.

不依赖 WorkBuddy 会话：只读写本地文件。逻辑与 07:00 WorkBuddy automation 的
prompt 一致——优先读当天 summary_*.json/md；若没有（脚本被外部终止等），
退而读取 logs/ 下日志与 data/sell_state.json 做诊断，产出 daily_report_YYYYMMDD.md。

用法（任意 cwd 均可，路径全部基于 __file__）：
    python tools/nightly_sell_report.py [YYYYMMDD]
不带参数则用当天日期。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUMMARY_DIR = ROOT / "docs" / "audit" / "nightly_auto_runs"
LOG_DIR = ROOT / "logs"
STATE_FILE = ROOT / "data" / "sell_state.json"

TARGETS = [".300 BLK TTV", "精英防弹背心", "战地医疗箱"]


def _today_stamp() -> str:
    return datetime.now().strftime("%Y%m%d")


def _read(path: Path, limit: int | None = None) -> str:
    try:
        txt = path.read_text(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return ""
    return "\n".join(txt.splitlines()[:limit]) if limit else txt


def _load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _find_summaries(stamp: str) -> tuple[list[Path], list[Path]]:
    if not SUMMARY_DIR.exists():
        return [], []
    md = sorted(SUMMARY_DIR.glob(f"summary_{stamp}_*.md"))
    js = sorted(SUMMARY_DIR.glob(f"summary_{stamp}_*.json"))
    return md, js


def _find_run_logs(stamp: str) -> list[Path]:
    if not LOG_DIR.exists():
        return []
    return sorted(LOG_DIR.glob(f"nightly_sell_{stamp}_*.log"))


def _fmt_ts(ts) -> str:
    if not ts:
        return "-"
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:  # noqa: BLE001
        return str(ts)


def build_report(stamp: str) -> tuple[str, bool]:
    """返回 (markdown, has_summary)."""
    md_files, js_files = _find_summaries(stamp)
    has_summary = bool(md_files or js_files)
    state = _load_state()
    items = (state or {}).get("items", {})
    run_logs = _find_run_logs(stamp)
    launch_log = LOG_DIR / f"nightly_launch_{stamp}.log"

    out: list[str] = []
    out.append(f"# DFAuto 夜间出售调度日报（{stamp[:4]}-{stamp[4:6]}-{stamp[6:]}）")
    out.append("")
    out.append(f"> 生成时间：{datetime.now():%Y-%m-%d %H:%M:%S}（Windows 计划任务自动产出）")
    out.append("")

    if has_summary:
        out.append("## 一、结论摘要")
        out.append("")
        out.append("- 本轮**已找到汇总文件**，以下以脚本产出的 summary 为准。")
        out.append("")
        out.append("## 二、各标的出售情况")
        out.append("")
        out.append("| 标的 | 本轮卖出增量 | 累计卖出 | 最近售出日期 | 最近数量@单价 | 结果 |")
        out.append("|---|---|---|---|---|---|")
        summary_data = None
        if js_files:
            try:
                summary_data = json.loads(js_files[-1].read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                pass
        if summary_data and summary_data.get("per_item"):
            for name in TARGETS:
                d = summary_data["per_item"].get(name, {})
                out.append(f"| {name} | {d.get('sold_delta', 0)} | {d.get('sold_total', 0)} | "
                           f"{d.get('last_sold_date') or '-'} | {d.get('last_qty') or '-'}@{d.get('last_price') or '-'} "
                           f"| {d.get('last_note') or '-'} |")
        else:
            for name in TARGETS:
                it = items.get(name, {})
                out.append(f"| {name} | - | {it.get('sold_total', 0)} | "
                           f"{it.get('last_sold_date') or '-'} | {it.get('last_qty') or '-'}@{it.get('last_price') or '-'} "
                           f"| {it.get('last_note') or '-'} |")
        out.append("")
        out.append("## 三、汇总文件")
        out.append("")
        out += [f"- `{p.name}`" for p in (md_files + js_files)]
        out.append("")
        if summary_data and summary_data.get("key_log_lines"):
            out.append("## 四、关键日志（出售检查/执行/核验）")
            out.append("")
            out.append("```")
            out += summary_data["key_log_lines"]
            out.append("```")
            out.append("")
    else:
        # 无汇总：走诊断分支
        out.append("## 一、结论摘要")
        out.append("")
        out.append("- **当天没有汇总文件**：脚本未正常收尾（可能被外部终止/进程被杀）。")
        out.append("- 以下结论基于 logs/ 与状态文件的有限证据，未修改任何配置或游戏窗口。")
        out.append("")
        out.append("## 二、汇总文件检查")
        out.append("")
        out.append("| 检查项 | 结果 |")
        out.append("|---|---|")
        out.append("| `summary_*.md` | 无 |")
        out.append("| `summary_*.json` | 无 |")
        out.append("| 目录状态 | 存在但无当天汇总 |")
        out.append("")
        out.append("## 三、脚本运行核查")
        out.append("")
        if launch_log.exists():
            out.append("### nightly_launch 日志")
            out.append("")
            out.append("```")
            out.append(_read(launch_log, limit=30))
            out.append("```")
            out.append("")
        for lp in run_logs:
            out.append(f"### {lp.name}")
            out.append("")
            out.append("```")
            out.append(_read(lp, limit=30))
            out.append("```")
            out.append("")
        out.append("> 判定：若主日志只有启动 2 行、无收尾行与汇总，属启动成功但未正常结束，最可能是进程被外部终止。")
        out.append("")
        out.append("## 四、各标的出售情况（状态文件证据）")
        out.append("")
        out.append("| 标的 | 状态文件 sold_total | 最近售出日期 | 最近数量@单价 | 备注 |")
        out.append("|---|---|---|---|---|")
        for name in TARGETS:
            it = items.get(name, {})
            note = it.get("last_note") or ("无条目" if name not in items else "-")
            out.append(f"| {name} | {it.get('sold_total', 0)} | {it.get('last_sold_date') or '-'} | "
                       f"{it.get('last_qty') or '-'}@{it.get('last_price') or '-'} | {note} |")
        out.append("")
        last_ts = None
        for it in items.values():
            t = it.get("last_sold_ts")
            if t and (last_ts is None or t > last_ts):
                last_ts = t
        out.append(f"> 状态文件最近更新（last_sold_ts）：{_fmt_ts(last_ts)}；若非本轮则本轮无成交增量。")
        out.append("")

    SUMMARY_DIR.mkdir(parents=True, exist_ok=True)
    return "\n".join(out), has_summary


def main() -> int:
    stamp = sys.argv[1] if len(sys.argv) > 1 else _today_stamp()
    md, has_summary = build_report(stamp)
    path = SUMMARY_DIR / f"daily_report_{stamp}.md"
    SUMMARY_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(md, encoding="utf-8")
    print(f"report written: {path} (has_summary={has_summary})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
