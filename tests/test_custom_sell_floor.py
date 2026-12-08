# -*- coding: utf-8 -*-
"""自定义售卖「价格底线」回归（2026-11-22 医疗箱整批低价挂出事故）.

事故链：``custom_sell.execute_list`` 把 ``min_unit_price`` 写死 0，等于自定义售卖
链没有业务底价；``SellEntry.qty=0`` 又是"全部"。两者叠加 → 58 个战地医疗箱按
表单默认价 181,341（用户底线 200,000）整批挂出并成交。
本测试锁住：底线必须被解析出来并真的传进 market_sell。
"""
from __future__ import annotations

import unittest

from dfauto import config as C
from dfauto import custom_sell as CS


class _FakeFlows:
    """只实现 execute_list 用到的三个接口，记录 market_sell 收到的参数."""

    def __init__(self, result: str = "listed") -> None:
        self.calls: list[dict] = []
        self._last_sell = {"qty": 58, "price": 181341}
        self._result = result

    def _market_ensure(self, tab: str) -> bool:      # noqa: D401
        return True

    def esc(self, times: int = 1, wait: float = 0.0) -> None:   # noqa: D401
        self.esc_calls = getattr(self, "esc_calls", 0) + 1

    def market_sell(self, name, qty, unit_price, *, min_unit_price=0,
                    allow=True, rehearse=False):     # noqa: D401
        self.calls.append({"name": name, "qty": qty, "unit_price": unit_price,
                           "min_unit_price": min_unit_price,
                           "rehearse": rehearse})
        return self._result


class PriceFloorTest(unittest.TestCase):
    def setUp(self):
        self.cfg = C.load()

    def test_floors_from_config_and_sell_plan(self):
        floors = CS.price_floors(self.cfg)
        # 显式配置（custom_sell.min_unit_price）
        # 2026-11-25：医疗箱底线按用户口径从 200,000 下调到 175,000
        # （原值高于在售价 187,011，等于永远不卖）
        self.assertEqual(CS.floor_for("战地医疗箱", floors), 175000)
        # 名字带「（全新）」后缀也要命中
        self.assertEqual(CS.floor_for("战地医疗箱（全新）", floors), 175000)
        # 没有底线的物品不能乱套别人的底线
        self.assertEqual(CS.floor_for(".300 BLK TTV", floors), 0)

    def test_floors_fall_back_to_sell_plan_targets(self):
        """sell_plan.enabled=false 时，它的 min_unit_price 仍然表达"低于此价不卖"。"""
        cfg = {"sell_plan": {"enabled": False,
                             "targets": [{"name": "某物品", "min_unit_price": 12345}]},
               "custom_sell": {"enabled": True}}
        floors = CS.price_floors(cfg)
        self.assertEqual(CS.floor_for("某物品", floors), 12345)

    def test_explicit_config_wins_over_sell_plan(self):
        cfg = {"sell_plan": {"targets": [{"name": "某物品", "min_unit_price": 100}]},
               "custom_sell": {"min_unit_price": {"某物品": 999}}}
        floors = CS.price_floors(cfg)
        self.assertEqual(CS.floor_for("某物品", floors), 999)

    def test_execute_list_passes_floor_to_market_sell(self):
        flows = _FakeFlows()
        entries = [CS.SellEntry(name="战地医疗箱", category="药材",
                                container="高级医药箱", node=2, row=0, col=5,
                                qty=0, unit_price=0)]
        orig = CS.locate_and_verify
        CS.locate_and_verify = lambda *a, **kw: {
            "ok": True, "reason": "", "view_top_row": 0, "form_title": "战地医疗箱"}
        try:
            CS.execute_list(flows, entries, allow=True, rehearse=False, cfg=self.cfg)
        finally:
            CS.locate_and_verify = orig
        self.assertEqual(len(flows.calls), 1)
        # 底线必须真的传下去（写死 0 就是事故根因）
        self.assertEqual(flows.calls[0]["min_unit_price"], 175000)
        # qty=0 语义：全部（按表单可售上限），不是 1
        self.assertEqual(flows.calls[0]["qty"], 0)

    def test_below_min_is_reported_not_retried(self):
        flows = _FakeFlows(result="price_below_min")
        entries = [CS.SellEntry(name="战地医疗箱", category="药材", qty=0)]
        orig = CS.locate_and_verify
        CS.locate_and_verify = lambda *a, **kw: {
            "ok": True, "reason": "", "view_top_row": 0, "form_title": "战地医疗箱"}
        try:
            rs = CS.execute_list(flows, entries, allow=True, rehearse=False, cfg=self.cfg)
        finally:
            CS.locate_and_verify = orig
        self.assertEqual(rs[0]["result"], "price_below_min")
        self.assertEqual(len(flows.calls), 1)   # 不重试、不改价重挂

    def test_position_mismatch_falls_back_to_name_lookup(self):
        """坐标过期（领取后物品挪格）时必须改走按品名找，而不是整夜卖不出去。"""
        flows = _FakeFlows()
        entries = [CS.SellEntry(name="战地医疗箱", category="药材",
                                container="高级医药箱", node=2, row=0, col=5,
                                qty=0, unit_price=0)]
        orig = CS.locate_and_verify
        CS.locate_and_verify = lambda *a, **kw: {
            "ok": False, "reason": "品名不符：位置上是「绷带」",
            "view_top_row": 0, "form_title": "绷带"}
        try:
            rs = CS.execute_list(flows, entries, allow=True, rehearse=False,
                                 cfg=self.cfg)
        finally:
            CS.locate_and_verify = orig
        self.assertEqual(len(flows.calls), 1)          # 兜底真的要卖
        self.assertTrue(rs[0]["fallback"])
        self.assertTrue(rs[0]["position_ok"])          # 兜底命中算找对了
        self.assertEqual(flows.calls[0]["min_unit_price"], 175000)   # 底线不因兜底失效
        self.assertEqual(flows.calls[0]["name"], "战地医疗箱")

    def test_fallback_can_be_disabled(self):
        flows = _FakeFlows()
        entries = [CS.SellEntry(name="战地医疗箱", category="药材", qty=0)]
        orig = CS.locate_and_verify
        CS.locate_and_verify = lambda *a, **kw: {
            "ok": False, "reason": "未打开上架表单",
            "view_top_row": 0, "form_title": ""}
        try:
            rs = CS.execute_list(flows, entries, allow=True, rehearse=False,
                                 cfg=self.cfg, fallback=False)
        finally:
            CS.locate_and_verify = orig
        self.assertEqual(flows.calls, [])
        self.assertEqual(rs[0]["result"], "position_mismatch")

    def test_fallback_not_found_is_reported(self):
        """兜底也找不到时如实返回 not_found，不伪造 position_ok。"""
        flows = _FakeFlows(result="not_found")
        entries = [CS.SellEntry(name="战地医疗箱", category="药材", qty=0)]
        orig = CS.locate_and_verify
        CS.locate_and_verify = lambda *a, **kw: {
            "ok": False, "reason": "未打开上架表单",
            "view_top_row": 0, "form_title": ""}
        try:
            rs = CS.execute_list(flows, entries, allow=True, rehearse=False,
                                 cfg=self.cfg)
        finally:
            CS.locate_and_verify = orig
        self.assertEqual(rs[0]["result"], "not_found")
        self.assertFalse(rs[0]["position_ok"])


if __name__ == "__main__":
    unittest.main()
