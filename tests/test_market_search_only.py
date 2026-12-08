# -*- coding: utf-8 -*-
"""购买链路：**搜索唯一入口**（2026-12-02 定，撤掉「收藏优先」）.

为什么撤回：收藏优先等于把购买能力砍成「只买收藏里那 9~12 样」。搜索一坏
（当时是 Delete 键被当成小键盘句点，搜索框里恒带一个「.」），收藏外的物品
全部买不到，而每轮还在收藏栏里空滚 6~10 秒。

这里锁三件事：
1. 购买页只调搜索，**一次都不点「收藏」分类**；
2. 搜不到就返回 None，没有收藏兜底（宁可这轮不买，也不点错卡片）；
3. 左侧分类点击（拉起空列表用）仍在，且按文字精确匹配。
"""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from dfauto.flows import GameFlows


class _Frame:
    size = (1600, 900)

    def ncenter(self, ln) -> tuple[float, float]:
        return ln.center[0] / self.size[0], ln.center[1] / self.size[1]


class _FakeS:
    def __init__(self, sidebar=("收藏", "枪械", "装备")) -> None:
        self._frame = _Frame()
        self.sidebar = list(sidebar)
        self.clicks: list[str] = []
        self.scrolls: list[int] = []
        self.logs: list[tuple[str, str]] = []

    def _emit(self, msg: str, level: str = "info") -> None:
        self.logs.append((level, msg))

    def read(self, force: bool = True, roi=None, scale: float = 1.0):
        return [SimpleNamespace(text=t, center=(100.0, 200.0)) for t in self.sidebar]

    def click_norm(self, nx, ny, tag: str = "", **kw) -> None:
        self.clicks.append(tag)

    def scroll(self, notches: int, at=None) -> None:
        self.scrolls.append(int(notches))


def _flows(sess: _FakeS) -> GameFlows:
    f = GameFlows.__new__(GameFlows)
    f.s = sess
    f._market_ensure = lambda tab: True      # 不跑 __init__，导航用不上
    return f


class SearchOnlyTest(unittest.TestCase):
    def test_hit_comes_from_search_and_never_opens_favorites(self) -> None:
        s = _FakeS()
        f = _flows(s)
        hit = SimpleNamespace(text="可编程处理器", center=(400.0, 170.0))
        called: list[str] = []

        def _search(name):                       # noqa: ANN001
            called.append(name)
            return True

        f._market_search = _search
        f._market_grid_lines = lambda tab="buy": [hit]
        got = f.market_find_item("可编程处理器", tab="buy")
        self.assertIs(got, hit)
        self.assertEqual(called, ["可编程处理器"], "购买页必须先走搜索")
        self.assertFalse([c for c in s.clicks if "收藏" in c], "不该再点收藏分类")
        self.assertEqual(s.scrolls, [], "搜索命中后不该再滚网格")

    def test_miss_returns_none_without_favorites_fallback(self) -> None:
        s = _FakeS()
        f = _flows(s)
        f._market_search = lambda name: False
        self.assertIsNone(f.market_find_item("某个新品", tab="buy"))

    def test_open_category_clicks_sidebar_text(self) -> None:
        s = _FakeS()
        f = _flows(s)
        self.assertTrue(f._market_open_category("枪械"))
        self.assertEqual(s.clicks, ["market_cat=枪械"])
        self.assertFalse(f._market_open_category("不存在的分类"))

    def test_sell_tab_never_searches(self) -> None:
        """出售页没有搜索框：必须直接滚网格，不能去动搜索框."""
        s = _FakeS()
        f = _flows(s)
        f._market_search = lambda name: (_ for _ in ()).throw(AssertionError("出售页不该搜索"))
        f._market_grid_lines = lambda tab="sell": []
        f._market_sell_pending_visible = lambda: False
        self.assertIsNone(f.market_find_item("5.45x39mm BS", tab="sell"))


if __name__ == "__main__":
    unittest.main()
