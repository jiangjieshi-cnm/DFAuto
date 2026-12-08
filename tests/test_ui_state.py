# -*- coding: utf-8 -*-
"""界面填写存档（ui_state）的离线测试.

锁住三条「不衍生 bug」的边界：
1. 存档只写 data/ui_state.json，**绝不动** custom_layer_input.json /
   custom_sell_list.json 这两份循环真正读的文件；
2. 存档损坏 / 字段缺失时返回空，不抛异常（不能把「生成计划」卡死）；
3. 恢复必须是显式调用（restore_*），并且能整体来回。
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import ui_state as UIS  # noqa: E402


class TestUiState(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        d = Path(self._tmp.name)
        self.state = d / "ui_state.json"
        self.layer = d / "custom_layer_input.json"
        self.sell = d / "custom_sell_list.json"
        self.layer.write_text(json.dumps({"targets": [{"facility": "工作台",
                                                       "output": "旧目标",
                                                       "qty": 1}]},
                                         ensure_ascii=False), encoding="utf-8")
        self._patches = [
            patch.object(UIS, "STATE_PATH", self.state),
            patch.object(UIS, "LAYER_INPUT", self.layer),
            patch.object(UIS, "SELL_LIST", self.sell),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self) -> None:
        for p in self._patches:
            p.stop()
        self._tmp.cleanup()

    # ------------------------------------------------------------------ 写读
    def test_save_and_read_back(self) -> None:
        ok = UIS.save_custom(targets=[{"facility": "工作台", "output": ".300 BLK TTV",
                                      "qty": 2}],
                            buy_wants={"高级燃料": "6"})
        self.assertTrue(ok)
        last = UIS.last_targets()
        self.assertEqual(last["工作台"]["output"], ".300 BLK TTV")
        self.assertEqual(last["工作台"]["qty"], 2)
        self.assertEqual(UIS.last_buy_wants()["高级燃料"], "6")

    def test_save_does_not_touch_running_files(self) -> None:
        """最关键的一条：存档不能改循环读的文件."""
        before_layer = self.layer.read_text(encoding="utf-8")
        UIS.save_custom(ui={"targets": [{"facility": "制药台", "output": "X", "qty": 1}],
                            "exchange": {}, "buy_overrides": {}},
                        targets=[{"facility": "制药台", "output": "X", "qty": 1}])
        self.assertEqual(self.layer.read_text(encoding="utf-8"), before_layer)
        self.assertFalse(self.sell.exists())

    def test_corrupt_state_is_ignored(self) -> None:
        self.state.write_text("{ 这不是 JSON", encoding="utf-8")
        self.assertEqual(UIS.load(), {})
        self.assertEqual(UIS.last_targets(), {})
        self.assertEqual(UIS.last_sell_entries(), [])
        # 坏存档还能被下一次保存覆盖修好
        self.assertTrue(UIS.save_custom(targets=[]))

    def test_sell_entry_roundtrip(self) -> None:
        class E:
            def to_dict(self):
                return {"name": "精英防弹背心（全新）", "category": "护甲",
                        "container": "主仓库", "node": 0, "row": 3, "col": 1,
                        "qty": 0, "unit_price": 0, "note": ""}

        self.assertTrue(UIS.save_sell([E()]))
        rows = UIS.last_sell_entries()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["row"], 3)
        self.assertEqual(rows[0]["col"], 1)

    # ------------------------------------------------------------------ 显式恢复
    def test_restore_without_snapshot_is_refused(self) -> None:
        why = UIS.restore_custom_input()
        self.assertIn("还没有存档", why)
        # 没有存档时不能把运行文件清空
        self.assertIn("旧目标", self.layer.read_text(encoding="utf-8"))

    def test_restore_writes_snapshot(self) -> None:
        UIS.save_custom(ui={"targets": [{"facility": "工作台", "output": "新目标",
                                         "qty": 1, "holdings": {"高级燃料": 5}}],
                            "exchange": {}, "buy_overrides": {}},
                        targets=[{"facility": "工作台", "output": "新目标", "qty": 1}])
        why = UIS.restore_custom_input()
        self.assertEqual(why, "")
        saved = json.loads(self.layer.read_text(encoding="utf-8"))
        self.assertEqual(saved["targets"][0]["output"], "新目标")
        self.assertEqual(saved["targets"][0]["holdings"]["高级燃料"], 5)

    def test_restore_refuses_empty_targets_without_clobbering(self) -> None:
        """存档里目标为空 → 拒绝恢复，且运行文件一个字都不能变.

        2026-11-25 实机路径：点「载入上次填写」把运行文件覆盖成 0 个目标，
        界面再报「没有可用的制造目标」，用户看到的就是「我填的 1 变 0 了」。
        """
        UIS.save_custom(ui={"targets": [], "exchange": {}, "buy_overrides": {}},
                        targets=[])
        before = self.layer.read_text(encoding="utf-8")
        why = UIS.restore_custom_input()
        self.assertIn("没有制造目标", why)
        self.assertEqual(self.layer.read_text(encoding="utf-8"), before)

    def test_auto_restore_with_empty_targets_keeps_running_file(self) -> None:
        UIS.save_custom(ui={"targets": [], "exchange": {}, "buy_overrides": {}},
                        targets=[])
        import os
        old = self.layer.stat().st_mtime
        os.utime(self.layer, (old - 600, old - 600))
        before = self.layer.read_text(encoding="utf-8")
        msg = UIS.auto_restore()
        self.assertNotIn("已自动载入", msg)
        self.assertEqual(self.layer.read_text(encoding="utf-8"), before)

    def test_restore_sell_list(self) -> None:
        UIS.save_sell([{"name": ".300 BLK TTV", "category": "子弹",
                        "container": "拓展箱1", "node": 1, "row": 0, "col": 1,
                        "qty": 0, "unit_price": 0, "note": ""}])
        why = UIS.restore_sell_list()
        self.assertEqual(why, "")
        payload = json.loads(self.sell.read_text(encoding="utf-8"))
        self.assertEqual(len(payload["entries"]), 1)
        self.assertEqual(payload["entries"][0]["name"], ".300 BLK TTV")

    # ------------------------------------------------------------ 启动自动载入（Q4=B）
    def test_auto_restore_no_snapshot_is_silent(self) -> None:
        """没存档：什么都不做，也不改运行文件."""
        before = self.layer.read_text(encoding="utf-8")
        self.assertEqual(UIS.auto_restore(), "")
        self.assertEqual(self.layer.read_text(encoding="utf-8"), before)

    def test_auto_restore_writes_when_running_file_older(self) -> None:
        """存档比运行文件新 → 自动写回（这是 Q4=B 的主路径）."""
        UIS.save_custom(ui={"targets": [{"facility": "工作台", "output": "新目标",
                                         "qty": 1}], "exchange": {}, "buy_overrides": {}})
        old = self.layer.stat().st_mtime
        import os
        os.utime(self.layer, (old - 600, old - 600))   # 把运行文件做旧
        msg = UIS.auto_restore()
        self.assertIn("已自动载入", msg)
        self.assertEqual(json.loads(self.layer.read_text(encoding="utf-8"))
                         ["targets"][0]["output"], "新目标")

    def test_auto_restore_keeps_newer_running_file(self) -> None:
        """运行文件比存档新（有人手动改过）→ 保留运行文件，不覆盖."""
        UIS.save_custom(ui={"targets": [{"facility": "工作台", "output": "旧存档",
                                         "qty": 1}], "exchange": {}, "buy_overrides": {}})
        import os
        self.layer.write_text(json.dumps({"targets": [{"facility": "工作台",
                                                       "output": "手改的",
                                                       "qty": 1}]},
                                         ensure_ascii=False), encoding="utf-8")
        now = __import__("time").time()
        os.utime(self.layer, (now + 60, now + 60))     # 运行文件"更新"
        msg = UIS.auto_restore()
        self.assertIn("保留运行文件", msg)
        self.assertEqual(json.loads(self.layer.read_text(encoding="utf-8"))
                         ["targets"][0]["output"], "手改的")

    def test_auto_restore_force_overrides_protection(self) -> None:
        """显式强制时无视 mtime 保护（对应「我就是要恢复上次」）."""
        UIS.save_custom(ui={"targets": [{"facility": "工作台", "output": "旧存档",
                                         "qty": 1}], "exchange": {}, "buy_overrides": {}})
        import os
        now = __import__("time").time()
        os.utime(self.layer, (now + 60, now + 60))
        msg = UIS.auto_restore(allow_newer_running=True)
        self.assertIn("已自动载入", msg)
        self.assertEqual(json.loads(self.layer.read_text(encoding="utf-8"))
                         ["targets"][0]["output"], "旧存档")


if __name__ == "__main__":
    unittest.main(verbosity=2)
