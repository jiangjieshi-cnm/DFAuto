# -*- coding: utf-8 -*-
"""自定义决策层执行链演练：只跑 custom_layer_plan 的转换 + Supervisor 编排，
全局 dry-run，不真点、不提交。用于实跑前验证任务数量/优先级/定价闸正确。

用法：python tools/custom_dryrun.py [--live]
  默认演练；--live 才真提交（需 config 已设 custom_craft.rehearse=false）。
"""
from __future__ import annotations

import argparse
import faulthandler
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

# 原生层崩溃（onnxruntime 等）不会打印 Python 栈，会把进程直接打掉。
# 打开 faulthandler 并把栈写进 crash 文件，便于事后定位（2026-11-22 段错误）。
_CRASH = ROOT / "logs" / "custom_crash.log"
_CRASH.parent.mkdir(parents=True, exist_ok=True)
_crash_fp = open(_CRASH, "a", encoding="utf-8", buffering=1)
faulthandler.enable(file=_crash_fp, all_threads=True)

from dfauto import config as config_mod  # noqa: E402
import full_econ_run as FE  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="自定义决策层执行链演练")
    ap.add_argument("--live", action="store_true", help="真提交（否则全局 dry-run）")
    args = ap.parse_args()

    cfg = config_mod.load()
    if not args.live:
        ac = dict(cfg.get("automation") or {})
        ac["dry_run"] = True
        cfg["automation"] = ac
        sa = dict(cfg.get("safety") or {})
        sa["live_trading"] = False
        cfg["safety"] = sa
        cc = dict(cfg.get("custom_craft") or {})
        cc["rehearse"] = True
        cfg["custom_craft"] = cc
        FE.log("=== 自定义执行链演练（全局 dry-run）===", "warn")
    else:
        FE.log("=== 自定义执行链实跑（live）===", "warn")

    result = FE.phase_execute_custom(cfg)
    FE.log(f"演练结果：ok={result.get('ok')} 任务={result.get('count')} "
           f"记录={len(result.get('records') or [])}", "ok" if result.get("ok") else "error")
    for row in result.get("records") or []:
        FE.log(f"  {row['kind']}/{row['target']} → {row.get('state')} "
               f"（{row.get('reason','')}）")
    if result.get("error"):
        FE.log(f"错误：{result['error']}", "error")
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
