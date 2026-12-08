"""账本只做"几秒级防抖" + 按损失分权（2026-12-04 18:20 架构口径）.

用户原话：
「为什么不能将持续设计为每次都是从零开始，我们本来就要对账、记录，而且本身
使用场景就是即开即关，随时都会启停。」
「那就应该是将账本的权重降低，卖出而读不出、没卖出读不出都是远低于高开销
买入的损失……对于不可识别应该是总结在简短报告中呈现给客户。」

事故链（本文件要钉死的）：
1. 05:52 进程被杀时正卡在一笔卖单提交中途 → 账本留 doing；
2. 13:33 启动把它改成 unknown → 对账 hold → 循环退出 code=3，整天不干活；
3. 改成"永久 unknown + 人工清账"之后，任何一次中途被杀都会让某一项**永远
   不动**（14:39 的战地医疗箱就是，卡到 17:24 还在 unknown_blocked），
   与"即开即关"的场景直接冲突。

现在的契约：
* 账本条目带 DOING_TTL（180 秒）；窗口内拦（防重复点击），窗口外一律放行，
  由调用方以界面为准重试；
* migrate_stale 不再制造永久 unknown：窗口内→unknown，窗口外→failed；
* 未决提交**不再**让 reconcil 整轮 hold（只拦对应那几笔）；
* 只有"界面读不准"才 hold（认错槽位/挂单会做错事）；
* 每轮出一段人话小结，落 data/report/rounds.jsonl。

用法: python tests/test_ledger_ttl.py
"""
from __future__ import annotations

import json
import re
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import resident as R  # noqa: E402
from dfauto.loop_lock import DOING_TTL, Commit, CommitLog  # noqa: E402

PASS: list[str] = []
FAIL: list[str] = []
SRC_R = (ROOT / "src" / "dfauto" / "resident.py").read_text(encoding="utf-8")
SRC_C = (ROOT / "src" / "dfauto" / "reconcile.py").read_text(encoding="utf-8")


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASS if cond else FAIL).append(name if cond else f"{name} :: {detail}")


def _dead_commit(key: str, *, expired: bool, action: str = "craft") -> Commit:
    now = time.time()
    return Commit(op_id="opX", action=action, key=key,
                  state="doing", pid=999999,
                  created_at=now - 999, updated_at=now - 999,
                  expires_at=(now - 1) if expired else (now + 100))


def test_ttl_on_new_commit() -> None:
    with tempfile.TemporaryDirectory() as td:
        cl = CommitLog(Path(td))
        op, why = cl.begin("craft", "k1", {"output": "战地医疗箱"})
        check("新登记带 TTL", why == "begun" and op is not None
              and abs((op.expires_at - op.created_at) - DOING_TTL) < 1, str(why))
        check("TTL 是秒级不是永久", 0 < DOING_TTL <= 600, str(DOING_TTL))


def test_window_blocks() -> None:
    with tempfile.TemporaryDirectory() as td:
        cl = CommitLog(Path(td))
        op, _ = cl.begin("craft", "k1", {})
        cl.finish(op.op_id, "unknown", "")
        _op2, why = cl.begin("craft", "k1", {})
        check("窗口内再登记被拦（防重复点击）", why == "unknown", why)


def test_expired_releases() -> None:
    with tempfile.TemporaryDirectory() as td:
        cl = CommitLog(Path(td))
        op, _ = cl.begin("craft", "k1", {})
        cl.finish(op.op_id, "unknown", "")
        ops = cl.load()
        ops[0].expires_at = time.time() - 1
        cl.save(ops)
        _op3, why = cl.begin("craft", "k1", {})
        check("窗口过了就放行（以界面为准）", why == "begun", why)
        check("旧记录被标 failed 并留痕",
              cl.load()[0].state == "failed" and "防抖窗口" in cl.load()[0].result,
              cl.load()[0].result[:60])


def test_migrate_splits_by_window() -> None:
    with tempfile.TemporaryDirectory() as td:
        cl = CommitLog(Path(td))
        cl.save([_dead_commit("k-in", expired=False),
                 _dead_commit("k-out", expired=True)])
        moved = {c.key: c.state for c in cl.migrate_stale()}
        check("窗口内→unknown", moved.get("k-in") == "unknown", str(moved))
        check("窗口外→failed（不制造永久欠账）", moved.get("k-out") == "failed", str(moved))
        check("unknown() 只报还活着的",
              [c.key for c in cl.unknown()] == ["k-in"],
              str([c.key for c in cl.unknown()]))


def test_reconcile_no_hold_on_unknown() -> None:
    seg = SRC_C.split("# ---------------------------------------------------------- 0 未决提交", 1)[-1]
    seg = seg.split("# ---------------------------------------------------------- 1 槽位", 1)[0]
    check("未决提交不再触发 hold", 'verdict = "hold"' not in seg, seg[:200])
    check("仍然记进 notes", "还在确认中" in seg, seg[:120])


def test_craft_skip_only_in_window() -> None:
    """窗口内跳过（省钱、不算失败）；窗口外必须真的去读界面重试."""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        day = time.strftime("%Y%m%d")
        key = CommitLog.key_of("craft", facility="pharmacy",
                               output="战地医疗箱", day=day, n=1, seq=0)
        cl = CommitLog(root)
        op, _ = cl.begin("craft", key, {"facility": "pharmacy"})
        cl.finish(op.op_id, "unknown", "")

        ctx = SimpleNamespace(
            store=SimpleNamespace(root=root,
                                  load_ledger=lambda: SimpleNamespace(crafts=[])),
            commits=CommitLog(root), rehearse=False, cfg={})
        called: list[int] = []
        orig_hold, orig_log = R._read_holdings, R.log
        R._read_holdings = lambda *a, **k: called.append(1) or {}  # type: ignore
        R.log = lambda *a, **k: None  # type: ignore
        try:
            ok1, why1 = R._craft_batch(
                ctx, {"facility": "pharmacy", "output": "战地医疗箱", "qty": 1})
            check("窗口内：跳过且不读界面",
                  ok1 is False and why1 == "checking_in_flight" and called == [],
                  f"{ok1}/{why1}/called={called}")

            ops = cl.load()
            ops[0].expires_at = time.time() - 1
            cl.save(ops)
            # 窗口外会真的往下走（读界面 → 提交）。测试环境没有 Supervisor，
            # 走到 runtime.start() 抛"模式 OFF"也算"不再被账本拦住"的正证。
            try:
                ok2, why2 = R._craft_batch(
                    ctx, {"facility": "pharmacy", "output": "战地医疗箱", "qty": 1})
                reached = why2 != "checking_in_flight"
            except Exception as exc:  # noqa: BLE001
                why2 = f"{type(exc).__name__}: {exc}"
                reached = "Supervisor" in type(exc).__name__ or "模式" in str(exc)
            check("窗口外：不再被拦，真的去读界面",
                  reached and called, f"{why2} / called={called}")
        finally:
            R._read_holdings, R.log = orig_hold, orig_log  # type: ignore


def test_blind_only() -> None:
    check("hold 只剩界面读不准这一种",
          hasattr(R, "_log_blind") and not hasattr(R, "_log_hold_detail"))
    got: list[str] = []
    orig = R.log
    R.log = lambda msg, level="info": got.append(str(msg))  # type: ignore
    try:
        R._log_blind(SimpleNamespace(notes=["没读到特勤处槽位"],
                                     unknown_commits=[{"action": "craft"}]))
    finally:
        R.log = orig  # type: ignore
    text = " ".join(got)
    check("界面读不准进日志", "没读到特勤处槽位" in text, text[:120])
    check("未决提交在窗口内不再要求人工",
          "无需处理" in text and "commit_resolve" not in text, text[:120])


def test_round_report() -> None:
    with tempfile.TemporaryDirectory() as td:
        orig_root, orig_log = R.ROOT, R.log
        got: list[str] = []
        R.ROOT = Path(td)  # type: ignore
        R.log = lambda msg, level="info": got.append(str(msg))  # type: ignore
        try:
            R._round_reset()
            R._round_add("done", "DICH-9重型头盔（开工）")
            R._round_add("skipped", "机械工蜂模型 —— 材料不足")
            R._round_add("unknown", "战地医疗箱（开工结果确认中）")
            ctx = SimpleNamespace(store=SimpleNamespace(
                load_ledger=lambda: SimpleNamespace(balance=214652332)))
            R._round_report(ctx, 1)
            out = Path(td) / "data" / "report" / "rounds.jsonl"
            rec = json.loads(out.read_text(encoding="utf-8").strip().splitlines()[-1])
        finally:
            R.ROOT, R.log = orig_root, orig_log  # type: ignore
        text = " ".join(got)
        check("小结分三段（完成/跳过/未确认）",
              all(k in text for k in ("完成 1 项", "跳过 1 项", "未确认 1 项")), text[:160])
        check("小结落盘 rounds.jsonl",
              rec.get("done") and rec.get("unknown") and rec.get("balance") == 214652332,
              str(rec)[:160])
        check("小结里不出现技术词（op_id/key/commit）",
              not re.search(r"op\d{6,}|commit|key=", text), text[:200])


def main() -> int:
    test_ttl_on_new_commit()
    test_window_blocks()
    test_expired_releases()
    test_migrate_splits_by_window()
    test_reconcile_no_hold_on_unknown()
    test_craft_skip_only_in_window()
    test_blind_only()
    test_round_report()
    print(f"[test_ledger_ttl] pass={len(PASS)} fail={len(FAIL)}")
    for f in FAIL:
        print("  FAIL:", f)
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
