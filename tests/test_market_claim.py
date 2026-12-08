# -*- coding: utf-8 -*-
"""交易行收益领取（2026-12-01 用户口径）.

背景：出售成交后钱不会自动进余额，要回交易行点顶部那枚图标领。不领的话
对账余额永远比实际少，看板上的收入全是错的。

实测版面：
* 有货：「当前有 2 笔交易可领取」，点右侧图标 → 弹「领取完成」（列金额）→ 空格关；
* 无货：「当前无交易收益」，**不能点、更不能按空格**。

这里锁三件事：
1. 无货时一个字都不点；
2. 有货时点一次 → 空格 → 金额解析成整数；
3. 点了没弹窗就收手，绝不盲按空格。
"""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from dfauto.flows import GameFlows


def _lines(*texts: str):
    return [SimpleNamespace(text=t, center=(500.0, 130.0)) for t in texts]


class _FakeS:
    """read() 按脚本顺序吐内容：第一次是顶部提示条，第二次是全屏弹窗。"""

    def __init__(self, script) -> None:
        self.script = list(script)
        self.clicks: list[str] = []
        self.presses: list[str] = []
        self.logs: list[tuple[str, str]] = []

    def _emit(self, msg: str, level: str = "info") -> None:
        self.logs.append((level, msg))

    def read(self, force: bool = True, roi=None, scale: float = 1.0):
        if not self.script:
            return []
        return self.script.pop(0)

    def click_norm(self, nx, ny, tag: str = "", **kw) -> None:
        self.clicks.append(tag)

    def press(self, key: str, **kw) -> None:
        self.presses.append(key)


def _flows(sess: _FakeS) -> GameFlows:
    f = GameFlows.__new__(GameFlows)
    f.s = sess
    return f


class MarketClaimTest(unittest.TestCase):
    def test_nothing_to_claim_clicks_nothing(self) -> None:
        s = _FakeS([_lines("当前无交易收益")])
        out = _flows(s).market_claim_trades()
        self.assertEqual(out["claimed"], 0)
        self.assertEqual(s.clicks, [])
        self.assertEqual(s.presses, [])

    def test_claim_two_trades_then_stops(self) -> None:
        s = _FakeS([
            _lines("当前有2笔交易可领取"),                  # 顶部提示：有货
            _lines("领取完成", "83.3K", "532K", "继续"),     # 弹窗
            [],                                            # 空格后：弹窗已关
            _lines("当前无交易收益"),                        # 下一轮：已领完
        ])
        out = _flows(s).market_claim_trades()
        self.assertEqual(out["claimed"], 2)
        self.assertEqual(out["amounts"], ["83.3K", "532K"])
        self.assertEqual(out["total"], 615300)
        self.assertEqual(s.clicks, ["market_trade_claim"])
        self.assertEqual(s.presses, ["space"])

    def test_no_popup_means_no_space(self) -> None:
        s = _FakeS([
            _lines("当前有1笔交易可领取"),
            _lines("上架数量 1/15"),                       # 点了但没弹窗
        ])
        out = _flows(s).market_claim_trades()
        self.assertEqual(out["claimed"], 0)
        self.assertIn("没出领取弹窗", out["hint"])
        self.assertEqual(s.presses, [])                    # 关键：不能盲按空格

    def test_unreadable_hint_skips(self) -> None:
        s = _FakeS([[]])
        out = _flows(s).market_claim_trades()
        self.assertEqual(out["claimed"], 0)
        self.assertEqual(s.clicks, [])


if __name__ == "__main__":
    unittest.main()
