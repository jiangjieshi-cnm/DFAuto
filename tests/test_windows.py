"""每日窗口分析离线单测（不联网：用假 client 造 72h 序列）.

用法: python tests/test_windows.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import windows  # noqa: E402


class FakeClient:
    """按 item_id 返回合成的 72 小时序列：每小时 3 个点."""

    def __init__(self, series: dict[int, dict[int, float]]):
        self.series = series

    def fetch_price_history(self, item_id: int, kind: str = "72h"):
        prof = self.series.get(int(item_id))
        if not prof:
            return {"labels": [], "values": [], "available": False}
        labels, values = [], []
        for day in range(3):
            for h in range(24):
                labels.append(f"2026-11-{11 + day:02d} {h}时")
                values.append(prof[h])
        return {"labels": labels, "values": values, "available": True}

    def find_item(self, name: str):  # pragma: no cover
        return {"id": 1, "name": name}


def main() -> int:
    passed = failed = 0

    # 成品：10 点最贵（1000），其余 900；材料：4 点最便宜（100），其余 200
    out = {h: (1000 if h == 10 else 900) for h in range(24)}
    mat = {h: (100 if h == 4 else 200) for h in range(24)}
    client = FakeClient({1: out, 2: mat})

    prof, n = windows.hourly_profile(client, 1)
    ok = n == 72 and prof[10] == 1000 and prof[0] == 900
    print(f"{'PASS' if ok else 'FAIL'} hourly_profile 聚合（n={n}, p10={prof[10]}, p0={prof[0]}）")
    passed += ok
    failed += not ok

    mats = [{"name": "材料A", "qty": 1, "item_id": 2, "fixed_unit_price": 200}]
    wa = windows.analyze_target(client, "测试产物", 1, mats, craft_hours=8, fee_rate=0.0)
    ok = wa.available and wa.hours and wa.hours[10]["output_price"] == 1000
    print(f"{'PASS' if ok else 'FAIL'} analyze_target 基本输出（available={wa.available}）")
    passed += ok
    failed += not ok

    # 材料最便宜时段应包含 4 点
    ok = 4 in wa.best_craft_hours
    print(f"{'PASS' if ok else 'FAIL'} 材料最便宜时段包含 04:00（got={wa.best_craft_hours}）")
    passed += ok
    failed += not ok

    # 上架最贵时段应包含 10 点
    ok = 10 in wa.best_sell_hours
    print(f"{'PASS' if ok else 'FAIL'} 成品最贵时段包含 10:00（got={wa.best_sell_hours}）")
    passed += ok
    failed += not ok

    # 考虑 8h 制造时长：04 点开工 -> 12 点上架（900），利润应为 900-100=800
    by_craft = {s["craft_hour"]: s for s in wa.best_schedule}
    ok = 4 in by_craft and by_craft[4]["sell_hour"] == 12 and by_craft[4]["profit"] == 800
    print(f"{'PASS' if ok else 'FAIL'} 制造时长排程 04:00 开工 -> {by_craft.get(4, {}).get('sell_hour')} 点上架"
          f"（利润 {by_craft.get(4, {}).get('profit')}）")
    passed += ok
    failed += not ok

    # 不可交易材料用固定价兜底：item_id=None 也能算
    mats2 = [{"name": "不可交易材料", "qty": 2, "item_id": None, "fixed_unit_price": 300, "fixed": True}]
    wa2 = windows.analyze_target(client, "测试产物", 1, mats2, craft_hours=8, fee_rate=0.0)
    ok = wa2.available and wa2.hours[4]["material_cost"] == 600
    print(f"{'PASS' if ok else 'FAIL'} 不可交易材料固定价兜底（cost={wa2.hours[4]['material_cost'] if wa2.hours else None}）")
    passed += ok
    failed += not ok

    # 无成品数据 -> available False 且报告可渲染
    wa3 = windows.analyze_target(client, "无数据产物", 999, mats, craft_hours=8)
    ok = (not wa3.available) and "无法分析" in wa3.to_markdown()
    print(f"{'PASS' if ok else 'FAIL'} 无数据降级（available={wa3.available}）")
    passed += ok
    failed += not ok

    print(f"\n{passed}/{passed + failed} passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
