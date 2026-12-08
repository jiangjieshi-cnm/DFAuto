# -*- coding: utf-8 -*-
"""制造目标搜索下拉回归（2026-11-22）.

第一层三个制造目标下拉由只读 Combobox 改为可输入检索下拉：
- 输入 4.6 / 4 / 5.45 过滤对应弹药；
- 收益榜顶置（榜15 第一），点开 listbox 从顶部显示（yview=0.0）；
- adapter.get() 兼容 _custom_add_target。
"""
from __future__ import annotations

import unittest

from dfauto.gui import DFAutoApp


class ClSearchTargetTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = DFAutoApp()
        cls.app.withdraw()
        cls.app.update_idletasks()

    @classmethod
    def tearDownClass(cls):
        cls.app.destroy()

    def _make(self, default=None):
        return self.app._cl_search_target(
            self.app, self.app._cl_candidates["工作台"], default)

    def test_default_is_top_pinned(self):
        p = self._make("9x39mm BP")
        self.assertEqual(p["adapter"].get(), "9x39mm BP")

    def test_listbox_starts_at_top(self):
        p = self._make()
        self.assertEqual(p["listbox"].yview()[0], 0.0)
        self.assertTrue(p["listbox"].size() > 0)

    def test_first_item_is_leader(self):
        p = self._make()
        self.assertIn("榜", p["listbox"].get(0))

    def test_filter_46(self):
        p = self._make()
        p["var"].set("4.6")
        self.app.update_idletasks()
        items = [p["listbox"].get(i) for i in range(p["listbox"].size())]
        self.assertTrue(any("4.6x30mm" in s for s in items))
        self.assertEqual(p["listbox"].yview()[0], 0.0)

    def test_filter_single_digit(self):
        p = self._make()
        p["var"].set("4")
        self.app.update_idletasks()
        items = [p["listbox"].get(i) for i in range(p["listbox"].size())]
        self.assertTrue(items)
        self.assertTrue(any(s.lstrip().startswith(("4", ".4")) for s in items))

    def test_adapter_get_returns_name_without_tag(self):
        p = self._make()
        p["var"].set("4.6x30mm AP SX")
        self.assertEqual(p["adapter"].get(), "4.6x30mm AP SX")


if __name__ == "__main__":
    unittest.main()
