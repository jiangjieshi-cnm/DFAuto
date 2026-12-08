"""GUI Supervisor 构建器离线测试：干跑默认安全、实战双开关生效、模式与 authority 一致。"""
from __future__ import annotations

import copy
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import config as C  # noqa: E402
from dfauto.gui_supervisor import build_gui_supervisor, default_mode_path  # noqa: E402
from dfauto.models import Plan  # noqa: E402
from dfauto.submit_guard import reset_authority  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))


def main() -> int:
    live_cfg = C.load()
    safe_cfg = copy.deepcopy(live_cfg)
    safe_cfg.setdefault("automation", {})["dry_run"] = True
    safe_cfg.setdefault("safety", {})["live_trading"] = False
    plan = Plan(generated_at=0.0, quotes={}, options=[], slots={}, buy_list=[])

    # ---- 安全配置：默认 OFF + 全干跑 ----
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        root = Path(td)
        check("default_mode_path 跟随 root",
              default_mode_path(root) == root / "data" / "supervisor" / "gui_mode.json")
        rt = None
        try:
            rt, meta = build_gui_supervisor(safe_cfg, plan, root=root)
            check("builder 返回 meta", isinstance(meta, dict) and
                  {"mode_controller", "authority", "store_dir", "run_id"} <= set(meta))
            check("安全配置下默认模式 OFF",
                  meta["mode_controller"].state.mode.value == "off",
                  str(meta["mode_controller"].state.mode))
            check("安全配置下 runtime 干跑", rt.run.dry_run is True)
            check("安全配置下 executor 禁止真实提交", rt.executor.allow_real is False)
            check("安全配置下 authority 关闭",
                  meta["authority"].real_enabled is False and meta.get("live") is False)
            check("store_dir 在临时 root 下", Path(meta["store_dir"]).is_relative_to(root))
            check("OFF 启动被拒绝", _raises(rt.start))
            check("GUI 模式文件已创建", default_mode_path(root).exists())
            status = rt.status()
            check("status 模式/队列可读", status.mode == "off" and "queue" in status.to_dict())
        finally:
            if rt is not None:
                rt.close()
            reset_authority()

    # ---- 实战配置：ENFORCE + 真实提交权限 ----
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        root = Path(td)
        rt = None
        try:
            rt, meta = build_gui_supervisor(live_cfg, plan, root=root)
            check("实战配置进入 ENFORCE",
                  meta["mode_controller"].state.mode.value == "enforce",
                  str(meta["mode_controller"].state.mode))
            check("实战配置 runtime 非干跑", rt.run.dry_run is False)
            check("实战配置 executor 允许真实提交", rt.executor.allow_real is True)
            check("实战配置 authority 打开",
                  meta["authority"].real_enabled is True and meta.get("live") is True)
            check("实战空计划可启动", rt.start() == 0)
        finally:
            if rt is not None:
                rt.close()
            reset_authority()

    failed = [c for c in CHECKS if not c[1]]
    print(f"[test_gui_supervisor_builder] {len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    return 0 if not failed else 1


def _raises(fn) -> bool:
    try:
        fn()
    except Exception:  # noqa: BLE001
        return True
    return False


if __name__ == "__main__":
    raise SystemExit(main())
