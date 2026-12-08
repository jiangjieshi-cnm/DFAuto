# -*- coding: utf-8 -*-
"""「希望本次买入数量」下拉回归.

2026-11-22 用户实测：values 只有需求×2/3/4，没有 0，选了倍数就改不回来。
2026-11-23 用户再次实测：输入框里写着 1、下拉里却没有 1/0 可选；手输 0 会被
立刻填回缺口，等于"想不买都不行"。

定稿语义：
  * ``自动``：不写 override，计划按「需求 − 持有」自己算；
  * ``0``   ：明确的 0，有缺口也不买；
  * 其它数字：按你填的买。
"""
from __future__ import annotations

import tkinter as tk
import unittest

from dfauto.gui import BUY_AUTO, DFAutoApp


class _MockApp:
    def __init__(self) -> None:
        self._cl_buy_vars: dict[str, tk.StringVar] = {}
        self._cl_buy_touched: set[str] = set()
        self._cl_sync_buy_default = None
        self.font_family = "Microsoft YaHei"

    def _sync_buy_default_if_ready(self, name: str) -> None:
        DFAutoApp._sync_buy_default_if_ready(self, name)

    def _sync_exchange_buy_defaults(self) -> None:
        pass


class BuyQtyComboTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()

    def _combo(self, name="原木木板", demand=2, gap="1"):
        app = _MockApp()

        def _sync(n: str) -> None:
            # 与真实 sync_default 一致：只有未被手改过的才回填缺口
            if n not in app._cl_buy_touched:
                app._cl_buy_vars[n].set(gap)

        app._cl_sync_buy_default = _sync
        cb = DFAutoApp._buy_qty_combo(app, self.root, name, demand)
        return app, cb, app._cl_buy_vars[name]

    def test_default_is_auto(self):
        _app, _cb, var = self._combo()
        self.assertEqual(var.get(), BUY_AUTO)

    def test_values_include_auto_and_zero(self):
        _app, cb, _var = self._combo(demand=2)
        vals = list(cb.cget("values"))
        self.assertEqual(vals[:2], [BUY_AUTO, "0"])
        self.assertIn("2", vals)          # 需求本身也可选
        self.assertIn("8", vals)          # 需求×4

    def test_values_when_demand_zero(self):
        _app, cb, _var = self._combo(demand=0)
        self.assertEqual(tuple(cb.cget("values")), (BUY_AUTO, "0"))

    def test_select_multiplier_marks_manual(self):
        app, cb, var = self._combo()
        var.set("8")
        cb.event_generate("<<ComboboxSelected>>")
        self.root.update()
        self.assertIn("原木木板", app._cl_buy_touched)

    def test_select_zero_is_explicit_and_survives_resync(self):
        """核心：0 是「不买」，不是「交还系统」，重算后仍是 0."""
        app, cb, var = self._combo()
        var.set("0")
        cb.event_generate("<<ComboboxSelected>>")
        self.root.update()
        self.assertIn("原木木板", app._cl_buy_touched)
        app._sync_buy_default_if_ready("原木木板")   # 模拟持有量/组数变动
        self.assertEqual(var.get(), "0")

    def test_select_auto_restores_gap(self):
        app, cb, var = self._combo()
        var.set("8")
        cb.event_generate("<<ComboboxSelected>>")
        self.root.update()
        var.set(BUY_AUTO)
        cb.event_generate("<<ComboboxSelected>>")
        self.root.update()
        self.assertNotIn("原木木板", app._cl_buy_touched)
        self.assertEqual(var.get(), "1")            # 回到系统缺口

    def test_invalid_text_falls_back_to_auto(self):
        app, cb, var = self._combo()
        var.set("abc")
        cb.event_generate("<<ComboboxSelected>>")
        self.root.update()
        self.assertNotIn("原木木板", app._cl_buy_touched)
        self.assertEqual(var.get(), "1")

    def test_generate_writes_zero_for_touched_zero(self):
        """复现 _custom_generate 的收集判据：手填 0 要进 override（=不买）."""
        app, cb, var = self._combo()
        var.set("0")
        cb.event_generate("<<ComboboxSelected>>")
        self.root.update()
        overrides: dict[str, int] = {}
        for name in app._cl_buy_touched:
            overrides[name] = max(0, int(app._cl_buy_vars[name].get()))
        self.assertEqual(overrides.get("原木木板"), 0)

    def test_generate_skips_untouched(self):
        """界面上的默认数字（自动）不进 override，避免"凭空下单"."""
        app, _cb, var = self._combo()
        var.set("3")                    # 程序内 set 不算用户改
        overrides = {n: 1 for n in app._cl_buy_touched}
        self.assertNotIn("原木木板", overrides)


if __name__ == "__main__":
    unittest.main()
