"""Controller 协议基类/错误类型/结构化契约测试（离线）."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.controller import Controller, ControllerError, FakeController  # noqa: E402
from dfauto.controller.base import __all__ as BASE_ALL  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))


def main() -> int:
    check("Controller 是 runtime_checkable Protocol",
          getattr(Controller, "_is_runtime_protocol", False) is True)
    fake = FakeController([np.zeros((20, 40, 3), dtype=np.uint8)])
    check("FakeController 满足 Controller 协议", isinstance(fake, Controller))
    check("ControllerError 是 RuntimeError", issubclass(ControllerError, RuntimeError))
    check("base __all__ 只导出协议与错误", set(BASE_ALL) == {"Controller", "ControllerError"})
    for name in ("capture", "click", "key", "wheel", "foreground", "health", "metrics"):
        check(f"协议声明 {name}", hasattr(Controller, name))
    failed = [c for c in CHECKS if not c[1]]
    print(f"[test_controller_base_protocol] {len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
