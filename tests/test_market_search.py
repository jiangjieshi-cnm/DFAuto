# -*- coding: utf-8 -*-
"""交易行搜索框输入回归（2026-11-30 00:56「可编程处理器清」事故）.

事故现场：买「清新橘味能量凝胶」时，搜索框里残留着上一笔的「可编程处理器」，
新名字只进了首字「清」，于是框里是「可编程处理器清」→ 列表空 →
报 ``not_found: 交易行未找到该物品``。根因两条：

1. 「×」在搜索框未聚焦时不显示，旧代码先点 × 那一下是空点（清空没生效）；
2. Unicode 逐字直输 15ms/字，游戏搜索框只吃到第一个字。

这里锁住新口径：先聚焦再清 → 回读确认 → 粘贴优先 → 逐字兜底（90ms/字）→
写完回读比对、不一致就清空重来一次；两次都不对就不硬搜（避免误报 not_found）。
"""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from dfauto.flows import GameFlows


class _FakeSession:
    """只实现搜索链路用到的那几个接口，把"搜索框内容"记在 box 里."""

    def __init__(self, *, paste_ok: bool = False, unicode_chars=None,
                 clear_ok: bool = True) -> None:
        self.box = ""
        self.logs: list[tuple[str, str]] = []
        self.paste_calls = 0
        self.unicode_calls: list[float | None] = []
        self.enter_calls = 0
        self._paste_ok = paste_ok
        self._clear_ok = clear_ok
        # unicode_chars: 每次 type_unicode 允许进几个字（模拟丢字），None=全进
        self._unicode_plan = list(unicode_chars or [])

    # -- session 接口
    def _emit(self, msg: str, level: str = "info") -> None:
        self.logs.append((level, msg))

    def click_norm(self, *a, tag: str = "", **kw) -> None:   # noqa: D401
        pass

    def clear_input(self) -> None:                          # noqa: D401
        if self._clear_ok:
            self.box = ""

    def press(self, key: str) -> None:                      # noqa: D401
        if key == "backspace":
            self.box = self.box[:-1]
        elif key == "enter":
            self.enter_calls += 1

    def type_ascii(self, text: str) -> bool:                # noqa: D401
        self.box += text
        return True

    def type_unicode(self, text: str, delay: float | None = None) -> bool:
        self.unicode_calls.append(delay)
        if self._unicode_plan:
            n = self._unicode_plan.pop(0)
        else:
            n = len(text)
        self.box += text[:max(0, n)]
        return True

    def paste_text(self, text: str) -> bool:                # noqa: D401
        self.paste_calls += 1
        if not self._paste_ok:
            return False
        self.box += text
        return True

    def read(self, force: bool = True, roi=None, scale: float = 1.0):  # noqa: D401
        return [SimpleNamespace(text=self.box)] if self.box else []


def _flows(sess: _FakeSession) -> GameFlows:
    f = GameFlows.__new__(GameFlows)      # 不跑 __init__（不需要 NavigationService）
    f.s = sess
    # 2026-12-02：搜索前会先「确认还在购买页 + 列表已加载」，测试里直接给定，
    # 免得一堆无关的页面判定把搜索链路本身的断言埋掉。
    f._market_page_kind = lambda: "buy"
    return f


class MarketSearchTest(unittest.TestCase):
    NAME = "清新橘味能量凝胶"

    def test_residue_and_first_char_only_then_retry(self) -> None:
        """残留旧字 + 首字只进一个 → 重试一次后框里必须是完整名字."""
        s = _FakeSession(paste_ok=False, unicode_chars=[1])   # 第一次只进 1 个字
        s.box = "可编程处理器"                                  # 上一笔的残留
        f = _flows(s)                                          # 不跑 __init__
        self.assertTrue(f._market_search(self.NAME))
        self.assertEqual(s.box, self.NAME)
        self.assertEqual(s.enter_calls, 1)
        self.assertTrue(any("内容不符" in m for _, m in s.logs))

    def test_paste_preferred_and_no_unicode(self) -> None:
        """粘贴能进就用粘贴：一次成型，不走逐字直输."""
        s = _FakeSession(paste_ok=True)
        s.box = "可编程处理器"
        f = _flows(s)
        self.assertTrue(f._market_search(self.NAME))
        self.assertEqual(s.box, self.NAME)
        self.assertEqual(s.paste_calls, 1)
        self.assertEqual(s.unicode_calls, [])
        self.assertEqual(s.enter_calls, 1)

    def test_fallback_unicode_uses_slow_delay(self) -> None:
        """粘贴不认时逐字兜底，且必须放慢（15ms 连发就是丢字的元凶）."""
        s = _FakeSession(paste_ok=False)
        f = _flows(s)
        self.assertTrue(f._market_search(self.NAME))
        self.assertEqual(s.box, self.NAME)
        self.assertTrue(s.unicode_calls)
        self.assertTrue(all(d == 0.09 for d in s.unicode_calls))

    def test_gives_up_instead_of_fake_not_found(self) -> None:
        """两次都输不对 → 不按回车、返回 False（否则只会误报 not_found）."""
        s = _FakeSession(paste_ok=False, unicode_chars=[1, 1])
        f = _flows(s)
        self.assertFalse(f._market_search(self.NAME))
        self.assertEqual(s.enter_calls, 0)
        self.assertTrue(any("不再硬搜" in m for _, m in s.logs))

    def test_unreadable_box_still_searches(self) -> None:
        """回读不到内容（OCR 抖动）≠ 没输进去：照旧回车，不误判失败."""
        s = _FakeSession(paste_ok=False)
        s.box = ""
        f = _flows(s)
        f._market_search_text = lambda: ""          # 永远读不到
        self.assertTrue(f._market_search(self.NAME))
        self.assertEqual(s.enter_calls, 1)

    def test_search_text_ok_tolerates_ocr_noise(self) -> None:
        self.assertTrue(GameFlows._search_text_ok("清新橘味能量凝胶", self.NAME))
        self.assertTrue(GameFlows._search_text_ok("清新橘味能量凝胶（绑定）", self.NAME))
        self.assertFalse(GameFlows._search_text_ok("可编程处理器清", self.NAME))
        self.assertFalse(GameFlows._search_text_ok("", self.NAME))

    def test_leading_punctuation_is_rejected(self) -> None:
        """「.低级燃料」必须判不符——归一化会吃掉点，旧判据直接放行了."""
        self.assertFalse(GameFlows._search_text_ok(".低级燃料", "低级燃料"))
        self.assertFalse(GameFlows._search_text_ok("。低级燃料", "低级燃料"))
        self.assertFalse(GameFlows._search_text_ok("、低级燃料", "低级燃料"))
        # 型号里的点在中段，属于正常名字
        self.assertTrue(GameFlows._search_text_ok("5.56x45mm M855A1", "5.56x45mm M855A1"))
        # 代码名本身以点开头（.300 BLK）也不能被误杀
        self.assertTrue(GameFlows._search_text_ok(".300 BLK TTV", ".300 BLK TTV"))


class KeyInjectionTest(unittest.TestCase):
    """Delete 必须带 KEYEVENTF_EXTENDEDKEY，否则扫描码 0x53 被当成小键盘句点."""

    def test_delete_uses_extended_flag(self) -> None:
        from dfauto import winio as W

        inp = W._key_input(W.VK["delete"], False)
        self.assertTrue(inp.ki.dwFlags & W.KEYEVENTF_EXTENDEDKEY)
        up = W._key_input(W.VK["delete"], True)
        self.assertTrue(up.ki.dwFlags & W.KEYEVENTF_EXTENDEDKEY)

    def test_plain_letter_has_no_extended_flag(self) -> None:
        from dfauto import winio as W

        inp = W._key_input(W.VK["a"], False)
        self.assertFalse(inp.ki.dwFlags & W.KEYEVENTF_EXTENDEDKEY)
        self.assertTrue(inp.ki.dwFlags & W.KEYEVENTF_SCANCODE)


if __name__ == "__main__":
    unittest.main()
