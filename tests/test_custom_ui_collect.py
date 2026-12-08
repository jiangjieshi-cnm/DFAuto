# -*- coding: utf-8 -*-
"""界面填写 → LayerInput 的唯一读取路径（2026-11-25）.

背景：用户反馈「我一直填 1，界面显示却读成 0」。旧实现里「生成计划」和
「存档」各写了一遍读界面的逻辑，两边不同步；而且填写只存在内存里，不点生成
就丢失。现在统一走 ``_collect_cl_ui``，并且每次改动都自动落盘。

这里用轻量假变量替代 Tk StringVar，只验证读取/组装这一层：
  * 持有写 1 → 计划里就是 1（不会被其它路径重置成 0）；
  * 兑换材料的持有量会进 exchange[item]["materials"]；
  * 兑换品目标按 3 倍需求算。
"""
from __future__ import annotations

import unittest

from dfauto import custom_layer as CL
from dfauto.gui import DFAutoApp as App


class FakeVar:
    """最小 StringVar 替身：只要 .get()/.set() 就够 _collect_cl_ui 用."""

    def __init__(self, value: str = "0"):
        self._v = str(value)

    def get(self) -> str:
        return self._v

    def set(self, v) -> None:  # noqa: D401 - 与 Tk 同名
        self._v = str(v)


class CollectUiTest(unittest.TestCase):
    def setUp(self):
        cand = next(c for c in CL.load_candidates()["工作台"]
                    if c.output == ".300 BLK TTV")
        self.cand = cand
        app = App.__new__(App)
        app._cl = CL
        app._cl_targets = [{"fac_cn": "工作台", "output": cand.output,
                            "qty": 1, "cand": cand}]
        app._cl_hold_vars = {}
        for m in cand.materials:
            app._cl_hold_vars[m["name"]] = FakeVar("0")
        app._cl_exm_vars = {}
        app._cl_buy_vars = {}
        app._cl_buy_touched = set()
        self.app = app

    def test_hold_one_reads_one(self):
        """填 1 就读 1——这是「填 1 读成 0」的直接回归."""
        for name in self.app._cl_hold_vars:
            self.app._cl_hold_vars[name].set("1")
        ui = self.app._collect_cl_ui()
        self.assertEqual(ui.targets[0]["holdings"]["高级燃料"], 1)
        for name in self.app._cl_hold_vars:
            self.assertEqual(ui.targets[0]["holdings"][name], 1)

    def test_exchange_material_holds_are_carried(self):
        """兑换材料持有（第二层右侧输入框）要进 exchange.materials."""
        self.app._cl_exm_vars = {"高级燃料": {"盒装挂耳咖啡": FakeVar("2"),
                                              "海盗弯刀": FakeVar("1")}}
        ui = self.app._collect_cl_ui()
        mats = ui.exchange["高级燃料"]["materials"]
        self.assertEqual(mats["盒装挂耳咖啡"], 2)
        self.assertEqual(mats["海盗弯刀"], 1)

    def test_reserve_mult_is_three(self):
        ui = self.app._collect_cl_ui()
        self.assertEqual(ui.reserve_mult, 3)

    def test_blank_or_bad_input_falls_back_to_zero(self):
        """空/非法输入按 0 处理，不抛异常（也不能把整份计划搞崩）."""
        hv = self.app._cl_hold_vars["高级燃料"]
        hv.set("")
        self.assertEqual(self.app._collect_cl_ui().targets[0]["holdings"]["高级燃料"], 0)
        hv.set("abc")
        self.assertEqual(self.app._collect_cl_ui().targets[0]["holdings"]["高级燃料"], 0)


if __name__ == "__main__":
    unittest.main()
