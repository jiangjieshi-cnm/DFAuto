# -*- coding: utf-8 -*-
"""开工判定：只认 craft 那条任务（2026-11-25 修 P1）.

事故：11-25 11:31 精英防弹背心那批——原木木板买入 done，craft 被 blocked
（缺钛合金×1），旧判定「执行记录里只要有任意一条 done 就算整批成功」于是：
账本挂了一条 8 小时在制、排程排出 19:33 领取，而防具台 11:26 起就空着，
白等 1 小时 23 分。根因是 ExecutionRecord 里没有任务类型，只能数个数。

修复：ExecutionRecord 增加 kind（craft/buy/exchange/sell），判定只看 kind=="craft"。
本文件锁住「买到了但没开工 = 失败」和「真的开工了 = 成功」。
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import custom_layer as CL  # noqa: E402
from dfauto import resident as R  # noqa: E402
from dfauto.duty import LoopStore  # noqa: E402
from dfauto.loop_lock import CommitLog  # noqa: E402

_CANDS = CL.load_candidates()
_FAC_CN = "防具台"
_OUT = _CANDS[_FAC_CN][0].output


class _FakeRuntime:
    def __init__(self, records: list[dict]) -> None:
        self._records = records

    def start(self) -> int:
        return len(self._records)

    def drain(self, stop_on_unknown: bool = False):
        st = {s: sum(1 for r in self._records if r.get("task_state") == s)
              for s in ("done", "failed", "blocked", "unknown_hold")}
        return SimpleNamespace(to_dict=lambda: {
            "executed": len(self._records),
            "done": st["done"], "failed": st["failed"],
            "blocked": st["blocked"], "unknown_hold": st["unknown_hold"],
            "stopped_reason": "", "records": self._records,
        })

    def stop(self, **_kw) -> None:
        pass

    def close(self) -> None:
        pass


class TestCraftVerdict(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.store = LoopStore(self.root)
        self.ctx = SimpleNamespace(
            cfg={"loop": {}, "planner": {}, "custom_craft": {}, "safety": {}},
            rehearse=False, store=self.store, commits=CommitLog(self.root),
            _win_cache={},
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, records: list[dict], buy: list[dict] | None = None):
        params = {"facility": "armory", "output": _OUT, "qty": 1,
                  "buy": buy or [], "exchange": []}
        with mock.patch.object(R, "_read_holdings", return_value={}), \
             mock.patch("dfauto.gui_supervisor.build_gui_supervisor",
                        return_value=(_FakeRuntime(records), {})), \
             mock.patch("dfauto.windows.daily_craft_window",
                        return_value={"available": False}):
            return R._craft_batch(self.ctx, params)

    # ---------------------------------------------------------------- 核心回归
    def test_buy_done_but_craft_blocked_is_failure(self) -> None:
        """买到料了、craft 被价格闸挡住 → 必须判失败（不能记在制）。"""
        ok, why = self._run([
            {"kind": "buy", "task_state": "done", "reason": ""},
            {"kind": "craft", "task_state": "blocked",
             "reason": "单价 496998 超过上限 387066"},
        ])
        self.assertFalse(ok)
        self.assertIn("blocked", why)
        self.assertIn("387066", why)

    def test_craft_done_is_success(self) -> None:
        ok, why = self._run([{"kind": "craft", "task_state": "done", "reason": ""}])
        self.assertTrue(ok)
        self.assertIn("craft done", why)

    def test_craft_failed_is_failure_even_if_buy_done(self) -> None:
        ok, _why = self._run([
            {"kind": "buy", "task_state": "done", "reason": ""},
            {"kind": "craft", "task_state": "failed", "reason": "点不到开工按钮"},
        ])
        self.assertFalse(ok)

    def test_craft_unknown_is_unknown_not_failed(self) -> None:
        """craft 结果不明 → 记 unknown（要人工对账），不能当失败静默重试."""
        ok, _why = self._run([
            {"kind": "craft", "task_state": "unknown_hold", "reason": "real_submit_blocked"},
        ])
        self.assertFalse(ok)
        ops = self.ctx.commits.load()
        self.assertEqual(ops[-1].state, "unknown")

    def test_old_records_without_kind_fall_back(self) -> None:
        """没有 kind 的老记录：退回旧口径，但不能抛异常."""
        ok, _why = self._run([{"task_state": "done", "reason": ""}])
        self.assertTrue(ok)


if __name__ == "__main__":
    unittest.main()
