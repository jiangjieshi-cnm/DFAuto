"""提权辅助纯函数离线测试（不触发 UAC）."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import elevate  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))


def main() -> int:
    check("is_admin 返回 bool", isinstance(elevate.is_admin(), bool))
    check("空参数", elevate._params_for([]) == "")
    check("普通参数", elevate._params_for(["--gui", "--version"]) == "--gui --version")
    check("含空格参数加引号", elevate._params_for(["a b"]).startswith('"'))
    check("含空格参数可解析", elevate._params_for(["a b", "c"]) == '"a b" c',
          elevate._params_for(["a b", "c"]))
    check("admin_hint 包含管理员/UAC", "管理员" in elevate.admin_hint())
    check("__all__ 导出完整", {"is_admin", "relaunch_elevated",
                             "require_admin_or_exit", "admin_hint"} <= set(elevate.__all__))
    failed = [c for c in CHECKS if not c[1]]
    print(f"[test_elevate_contract] {len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
