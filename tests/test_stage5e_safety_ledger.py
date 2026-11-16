"""阶段 5E E6 测试：统一 SafetyLedger（预留/提交/释放/UNKNOWN_HOLD/重启一致）。"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.supervisor import (  # noqa: E402
    CheckpointStore, Operation, Run, SafetyLedger, SafetyLedgerError, SafetyLimits,
)

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        PASS.append(name)
    else:
        FAIL.append(f"{name} :: {detail}")


def raises(fn, exc) -> bool:
    try:
        fn()
    except exc:
        return True
    except Exception:  # noqa: BLE001
        return False
    return False


def make_store(tmp: Path, run_id="ledger") -> CheckpointStore:
    store = CheckpointStore(Run(run_id=run_id), tmp, fsync=False, lock=False)
    store.recover()
    return store


def op(op_id: str, cost: int = 100, business: str = "buy") -> Operation:
    return Operation(operation_id=op_id, task_id="t1", business=business,
                     action="market_buy", cost=cost)


def test_reserve_commit_release() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        store = make_store(Path(tmp))
        ledger = SafetyLedger(store, SafetyLimits(max_spend_total=250))
        a = op("a", 100)
        ledger.reserve(a, 100)
        check("预留后 reserved=100", ledger.reserved_total == 100)
        check("预留后 spent=0", ledger.spent_total == 0)
        ledger.commit(a)
        check("提交后 spent=100", ledger.spent_total == 100)
        check("提交后 reserved=0", ledger.reserved_total == 0)
        ledger.commit(a)  # 幂等
        check("重复 commit 不重复记账", ledger.spent_total == 100)
        b = op("b", 100)
        ledger.reserve(b, 100)
        ledger.release(b)
        check("释放后 reserved=0", ledger.reserved_total == 0)
        check("释放不增加 spent", ledger.spent_total == 100)
        ledger.release(b)  # 幂等
        check("重复 release 幂等", ledger.reserved_total == 0)
        store.close()


def test_unknown_hold_retains() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        store = make_store(Path(tmp))
        ledger = SafetyLedger(store, SafetyLimits())
        u = op("u", 50)
        ledger.reserve(u, 50)
        ledger.hold_unknown(u, "verify_unknown")
        check("UNKNOWN_HOLD 保留预留", ledger.reserved_total == 50)
        check("UNKNOWN_HOLD 不释放", store.reservations.get("u") == 50)
        ledger.release(u)
        check("人工释放后 reserved=0", ledger.reserved_total == 0)
        store.close()


def test_limits() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        store = make_store(Path(tmp))
        ledger = SafetyLedger(store, SafetyLimits(max_spend_total=150,
                                                  max_actions=1))
        ledger.reserve(op("a", 100), 100)
        ledger.commit(op("a", 100))
        check("超总预算拒绝", raises(lambda: ledger.reserve(op("b", 60), 60),
                                    SafetyLedgerError))
        check("超动作数拒绝", raises(lambda: ledger.reserve(op("c", 10), 10),
                                    SafetyLedgerError))
        store.close()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        store = make_store(Path(tmp), "deny")
        ledger = SafetyLedger(store, SafetyLimits(allow_market_buy=False))
        check("默认权限拒绝真实买入",
              raises(lambda: ledger.check_action("buy", enforce_permissions=True),
                     SafetyLedgerError))
        ledger.check_action("buy")  # dry-run 模拟不检查权限
        check("权限检查可显式跳过（dry-run）", True)
        store.close()


def test_lock_unlock() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        store = make_store(Path(tmp))
        ledger = SafetyLedger(store, SafetyLimits())
        ledger.lock("watchdog_stop")
        check("锁定后拒绝动作", raises(lambda: ledger.check_action("buy"),
                                       SafetyLedgerError))
        check("锁定状态可见", ledger.status()["locked"] is True)
        ledger.unlock(operator="tester", reason="确认")
        check("解锁后可动作", not raises(lambda: ledger.check_action("buy"),
                                       SafetyLedgerError))
        check("解锁无审计参数拒绝",
              raises(lambda: ledger.unlock(operator="", reason=""), SafetyLedgerError))
        store.close()


def test_restart_consistency() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        tmp = Path(tmp)
        store = make_store(tmp, "restart")
        ledger = SafetyLedger(store, SafetyLimits(max_spend_total=500))
        ledger.reserve(op("r1", 120), 120)
        ledger.commit(op("r1", 120))
        ledger.reserve(op("r2", 80), 80)
        ledger.hold_unknown(op("r2", 80), "unknown")
        store.save_snapshot()
        store.close()
        # 重启恢复：spent/reserved 与保留的 held 操作一致
        store2 = make_store(tmp, "restart")
        ledger2 = SafetyLedger(store2, SafetyLimits(max_spend_total=500))
        check("重启 spent 一致", ledger2.spent_total == 120, str(ledger2.spent_total))
        check("重启 reserved 保留 UNKNOWN", ledger2.reserved_total == 80,
              str(ledger2.reserved_total))
        check("重启 held 操作仍登记", ledger2.status()["settled"].get("r2") == "reserved")
        ledger2.commit(op("r2", 80))
        check("重启后可正常结算", ledger2.spent_total == 200)
        store2.close()


def test_status_shape() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        store = make_store(Path(tmp))
        ledger = SafetyLedger(store, SafetyLimits())
        st = ledger.status()
        for key in ("spent_total", "reserved_total", "settled", "locked",
                    "blocked_reason", "limits"):
            check(f"status 含 {key}", key in st)
        check("limits 含权限矩阵", "allow_market_buy" in st["limits"])
        store.close()


def main() -> int:
    test_reserve_commit_release()
    test_unknown_hold_retains()
    test_limits()
    test_lock_unlock()
    test_restart_consistency()
    test_status_shape()
    print(f"[test_stage5e_safety_ledger] pass={len(PASS)} fail={len(FAIL)}")
    for f in FAIL:
        print("  FAIL:", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
