"""极速生产计划（不依赖 planner 模块，直接吃 zxfps 制造利润接口）.

用法:
    python tools/quick_plan.py            # 打印并写 data/quick_plan.md
    python tools/quick_plan.py --json     # 只输出 JSON

口径说明:
  * zxfps /api/sjz/manufacture?t=1..4 的 price=单批总利润、price_hour=每小时利润、period=耗时(小时)
  * .300 BLK 系列另取 item_list/行情与 7/30 日涨跌做"潮汐"判断
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from dfauto import config as cfg_mod  # noqa: E402
from dfauto.market import zxfps_client as z  # noqa: E402

FACILITY = {1: "技术中心", 2: "工作台", 3: "制药台", 4: "防具台"}
PRIORITY = [".300 BLK TTV", ".300BLK TTV", ".300 BLK TAC-TX", ".300BLK"]


def main() -> None:
    cfg = cfg_mod.load()
    rows: list[dict] = []
    for t in (1, 2, 3, 4):
        try:
            data = z.fetch_craft_profit(t) or []
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] {FACILITY[t]} 拉取失败: {exc}", file=sys.stderr)
            continue
        for it in data:
            it["facility_name"] = FACILITY[t]
            rows.append(it)
    rows.sort(key=lambda r: -(r.get("price_hour") or 0))

    # 优先级物品的行情与潮汐
    detail = {}
    try:
        ammo = z.fetch_ammo_prices() or []
        for it in ammo:
            if str(it.get("name", "")).upper().replace(" ", "").startswith(".300BLK") or "300" in str(it.get("name")):
                detail[it.get("name")] = it
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] 弹药行情失败: {exc}", file=sys.stderr)

    if "--json" in sys.argv:
        print(json.dumps({"rows": rows, "ammo": detail}, ensure_ascii=False, indent=1))
        return

    now = time.strftime("%Y-%m-%d %H:%M:%S")
    lines = [f"# 特勤处制造速查（zxfps 实时口径）\n", f"- 生成时间：{now}", ""]
    lines.append("## 全设施小时利润 Top20\n")
    lines.append("| # | 设施 | 产物 | 单批利润 | 耗时(h) | 时利 | 等级 |")
    lines.append("|---|---|---|---|---|---|---|")
    for i, r in enumerate(rows[:20], 1):
        lines.append(f"| {i} | {r.get('facility_name')} | {r.get('name')} | "
                     f"{(r.get('price') or 0):,} | {r.get('period')} | "
                     f"{(r.get('price_hour') or 0):,} | {r.get('grade')} |")
    lines.append("")
    prio_hits = [r for r in rows if any(p.replace(" ", "").upper() in str(r.get("name", "")).upper().replace(" ", "")
                                        for p in PRIORITY)]
    lines.append("## .300 BLK 专节\n")
    if prio_hits:
        for r in prio_hits:
            lines.append(f"- **{r.get('name')}**（{r.get('facility_name')}，{r.get('period')}h/批）："
                         f"单批利润 {r.get('price'):,}，时利 {r.get('price_hour'):,}")
    else:
        lines.append("- 未在制造利润接口中找到 .300BLK 记录")
    if detail:
        lines.append("")
        lines.append("| 弹种 | 当前单价 | 24h | 7d | 30d |")
        lines.append("|---|---|---|---|---|")
        for name, it in detail.items():
            lines.append(f"| {name} | {(it.get('price') or 0):,} | "
                         f"{it.get('bl', '?')}% | {it.get('day_7_bl', '?')}% | {it.get('day_30_bl', '?')}% |")
    lines.append("")
    lines.append("## 说明\n")
    lines.append("- 数据来自 zxfps（tool.zxfps.com）实时口径，手续费/保证金按站点口径，游戏内实际成交可能有偏差。")
    lines.append("- 禁止交易材料（高级燃料/子弹生产零件/燃油）按兑换估值计入成本，详见 docs/game_economy.md。")
    lines.append("- 制造成本与配方明细见 data/recipes.json / data/exchanges.json。")

    report = "\n".join(lines)
    out = Path(cfg_mod.DATA) / "quick_plan.md"
    out.write_text(report, encoding="utf-8")
    print(report)
    print(f"\n已写入 {out}")


if __name__ == "__main__":
    main()
