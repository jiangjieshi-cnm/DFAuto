# -*- coding: utf-8 -*-
"""交易行页面识别 + 「不许在购买页按出售坐标点」硬闸（2026-11-24 实跑事故）.

事故链（logs/custom_loop_20261124_170938.log）：
1. 17:12:00 进交易行，``_market_ensure('sell')`` 认为出售页上有残留浮层
   （新版出售页本身就常显「参考价格 / 预期收入 / 当前在售最低价」），
   于是先按 ESC → 把出售页退掉，落回交易行默认的「购买」页；
2. ``_market_tab_ready('sell')`` 又被购买页上的字样骗过，返回 True，
   一次「出售」tab 都没点（历史 11-19/11-21/11-22 每次都会点）；
3. 之后 6 分钟全在购买页上按出售的格子坐标点：容器键 (1304,242) → 商品卡，
   逐格探测 16 击 → 全部落在价格柱状图与「数量 1/10 / 平均单价 50,945」的购买卡上。

本测试锁三件事：
* ``_market_page_kind`` 能按互斥词把购买页 / 出售页分开；
* 购买页上 ``_market_ensure('sell')`` 不会因为"看起来像详情页"就按 ESC；
* 购买页上 ``market_find_item_by_form`` / ``locate_and_verify`` 直接拒绝，不点格子。
"""
from __future__ import annotations

import tempfile
import time
import types
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from dfauto import config as CFG
from dfauto import custom_sell as CS
from dfauto import flows as FL
from dfauto import resident as RS
from dfauto.duty import LoopStore

# 2026-11-24 17:13:55 失败现场 OCR（购买页，节选）
BUY_LINES = [
    "CN.UID:54725581213472978526_202611241713",
    "198M", "422+",
    "无菌敷料包", "在售最低价：50.945", "购买数挂单数", "医疗道具",
    "4,046,343", "0.5KG", "？用途", "Q来源",
    "数量：1/10", "平均单价：50.945", "50,945", "返回",
]
# 出售页（11:45 截图）节选
SELL_LINES = [
    "出售", "单格价值低于7,500出售给军需处（包含绑定物品）",
    "SG552突击步枪-运动员", "上架交易行", "轻语战术消音器", "放回仓库",
    "已占用上架栏位 1/13", "参考价格", "74,006", "预期收入", "62,116", "上架",
]


class _FakeS:
    def __init__(self, texts: list[str]) -> None:
        self._texts = texts
        self.clicks: list[tuple[float, float, str]] = []

    def read(self, force: bool = False, roi=None, scale: float = 1.0):
        return [types.SimpleNamespace(text=t, center=(0.0, 0.0)) for t in self._texts]

    def click_norm(self, nx: float, ny: float, tag: str = "") -> None:
        self.clicks.append((nx, ny, tag))

    def invalidate(self) -> None:
        pass


def _orders(texts: list[str], **extra):
    """构造一个够用的假 GameFlows：只有 _market_page_kind 走真实现."""
    obj = types.SimpleNamespace(s=_FakeS(texts), logs=[], dumps=[])
    obj.log = lambda msg, level="info": obj.logs.append((level, msg))
    obj.dump = lambda tag: obj.dumps.append(tag)
    for k, v in extra.items():
        setattr(obj, k, v)
    return obj


class PageKindTest(unittest.TestCase):
    def _kind(self, texts: list[str]) -> str:
        return FL.GameFlows._market_page_kind(_orders(texts))

    def test_buy_page_by_marks(self):
        self.assertEqual(self._kind(BUY_LINES), "buy")

    def test_sell_page_by_marks(self):
        self.assertEqual(self._kind(SELL_LINES), "sell")

    def test_sell_wins_when_both_present(self):
        """出售页也带「在售最低价」，但只要有出售页独有词就必须判成出售页."""
        both = SELL_LINES + ["当前在售最低价 71,398"]
        self.assertEqual(self._kind(both), "sell")

    def test_unknown_is_other(self):
        self.assertEqual(self._kind(["大厅", "开始游戏"]), "other")


class EnsureSellTest(unittest.TestCase):
    def test_no_esc_on_genuine_sell_page(self):
        """真在出售页时不许按 ESC（旧逻辑会把整页退掉，落到购买页）."""
        obj = _orders(SELL_LINES)
        esc_calls: list[int] = []
        obj.open_market = lambda: True
        obj._market_page_kind = lambda: FL.GameFlows._market_page_kind(obj)
        obj._market_sell_form_open = lambda: True      # 新版出售页恒为真
        obj._market_is_detail = lambda: True
        obj._market_close_sheet = lambda tries=2: esc_calls.append(1) or True
        self.assertTrue(FL.GameFlows._market_ensure(obj, "sell"))
        self.assertEqual(esc_calls, [])
        self.assertEqual(obj.s.clicks, [])

    def test_switches_tab_when_on_buy_page(self):
        """在购买页时先点「出售」tab，切过去之后才允许继续."""
        obj = _orders(BUY_LINES)
        obj.open_market = lambda: True
        obj._market_sell_form_open = lambda: False
        obj._market_is_detail = lambda: True
        obj._market_close_sheet = lambda tries=2: True
        obj._market_tab_ready = lambda want: False
        obj._market_click = lambda pattern, roi, tag="", timeout=0.0: (
            obj.s.clicks.append((0.0, 0.0, tag)) or True)
        obj._market_page_kind = lambda: "buy"
        self.assertFalse(FL.GameFlows._market_ensure(obj, "sell"))
        self.assertTrue(any("market_tab" in c[2] for c in obj.s.clicks))
        self.assertIn("market_tab_sell_fail", obj.dumps)


class ProbeGuardTest(unittest.TestCase):
    def test_find_item_by_form_refuses_on_buy_page(self):
        obj = _orders(BUY_LINES)
        obj._market_page_kind = lambda: "buy"
        ok = FL.GameFlows.market_find_item_by_form(obj, ".300 BLK TTV", rows=3)
        self.assertFalse(ok)
        self.assertEqual(obj.s.clicks, [])          # 一个格子都没点
        self.assertIn("market_sell_on_buy_page", obj.dumps)

    def test_locate_and_verify_refuses_on_buy_page(self):
        flows = types.SimpleNamespace(
            s=_FakeS(BUY_LINES),
            _market_page_kind=lambda: "buy",
        )
        entry = types.SimpleNamespace(node=1, row=0, col=1, container="拓展箱1",
                                      name=".300 BLK TTV")
        out = CS.locate_and_verify(flows, entry)
        self.assertFalse(out["ok"])
        self.assertIn("wrong_page", out["reason"])
        self.assertEqual(flows.s.clicks, [])


@contextmanager
def _noop_guard(*_a, **_k):
    yield None


class SellManyNoEscTest(unittest.TestCase):
    """位置核对失败**不许按 ESC**：在出售页上按 ESC 会把整页退到购买页."""

    def test_no_esc_when_position_check_fails(self):
        esc_calls: list[int] = []
        flows = types.SimpleNamespace(
            _market_ensure=lambda tab: True,
            _market_page_kind=lambda: "sell",
            esc=lambda times=1, wait=0.0: esc_calls.append(1),
            market_sell=lambda *a, **k: "listed",
            _last_sell={},
        )
        entry = CS.SellEntry(name=".300 BLK TTV", category="弹药",
                             container="主仓库", node=0, row=0, col=0,
                             qty=0, unit_price=0, note="")
        with patch.object(CS, "locate_and_verify",
                          lambda *a, **k: {"ok": False,
                                           "reason": "该格子没有物品或表单未打开"}), \
                patch("dfauto.submit_guard.authorized_action", _noop_guard):
            recs = CS.execute_list(flows, [entry], allow=True, rehearse=False,
                                   cfg=CFG.load(), emit=lambda *a, **k: None)
        self.assertEqual(esc_calls, [])
        self.assertEqual(recs[0]["result"], "listed")


class WrongPageStopsRoundTest(unittest.TestCase):
    """判到页面错位 → 整轮停下，剩余卖单/造/核对一起推迟 10 分钟."""

    def test_stops_whole_round_and_postpones_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = LoopStore(Path(tmp))
            sched = store.load_schedule()
            now = time.time() - 1
            s1 = sched.add(now, "sell", {"name": "TTV", "qty": 0}, note="")
            s2 = sched.add(now, "sell", {"name": "背心", "qty": 0}, note="")
            c1 = sched.add(now, "craft", {"output": "医疗箱", "facility": "pharmacy",
                                          "buy": [{"name": "听诊器", "qty": 1}]},
                           note="")
            store.save_schedule(sched)
            ctx = types.SimpleNamespace(
                cfg={"custom_sell": {"respect_windows": "advise"}},
                store=store, rehearse=True,
                window_fn=lambda n, h: {"available": False},
                ensure_flows=lambda: None)
            called: list[str] = []

            def _sell(_c, p):
                called.append(p["name"])
                return False, "wrong_page 当前在交易行购买页，不是出售页"

            with patch.object(RS, "_sell_one", _sell), \
                    patch.object(RS, "_run_crafts",
                                 lambda c, items: called.append("craft")), \
                    patch.object(RS, "log", lambda *a, **k: None):
                RS.execute_due(ctx, [dict(s1), dict(s2), dict(c1)])

            self.assertEqual(called, ["TTV"])          # 第二件卖单和造都没跑
            recs = {r["id"]: r for r in store.load_schedule().items}
            self.assertEqual(recs[s2["id"]]["state"], "pending")
            self.assertGreater(recs[s2["id"]]["at"], time.time() + 500)
            self.assertEqual(recs[c1["id"]]["state"], "pending")
            self.assertGreater(recs[c1["id"]]["at"], time.time() + 500)


if __name__ == "__main__":
    unittest.main()