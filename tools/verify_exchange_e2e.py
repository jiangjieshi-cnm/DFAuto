# -*- coding: utf-8 -*-
"""端到端核验：真实跑一次部门兑换（钛合金），走长跑同一条链路。

复用 build_gui_supervisor -> SupervisorRuntime.drain，任务只有一个 EXCHANGE，
因此不会触发买卖/制造。观察提交闸门与以物换物按钮判据在真实提交下是否工作：
  * 材料够（按钮「兑换」）→ 提交 → 成功弹窗 或 按钮翻「一键补齐」→ done
  * 材料不足（按钮「一键补齐」）→ BLOCKED，绝不点补齐
产物写到 docs/audit/exchange_e2e_verify_<ts>/，含任务结果与屏幕截图。
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import config as config_mod  # noqa: E402

OUT = ROOT / "docs" / "audit" / f"exchange_e2e_verify_{datetime.now():%Y%m%d_%H%M%S}"
OUT.mkdir(parents=True, exist_ok=True)
ITEM = "钛合金"


def main() -> int:
    cfg = config_mod.load()
    # 只含一个兑换需求的最小计划（obtain=exchange 会转成 EXCHANGE 任务）
    plan = {
        "slots": {},
        "buy_list": [{
            "name": ITEM, "qty": 1, "max_unit_price": 73671,
            "obtain": "exchange", "via": [], "exchange_materials": [],
        }],
        "sell_list": [],
    }
    log_lines: list[str] = []

    def log(msg: str, level: str = "info") -> None:
        line = f"[{level}] {msg}"
        log_lines.append(line)
        print(line)

    from dfauto.gui_supervisor import build_gui_supervisor

    # 预置现场：确保停在「医疗部门/收集品」且目标可见，避免导航抖动干扰兑换链路核验。
    # 只做只读导航，不点兑换/补齐/提交。
    try:
        from dfauto.session import GameSession
        from dfauto.flows import GameFlows
        _f = GameFlows(GameSession(cfg, dry_run=False))
        if _f.s.click_text("返回", timeout=0.8):
            import time as _t
            _t.sleep(0.8)
        _f.open_department("医疗部门", "收集品")
        import time as _t
        _t.sleep(0.8)
        hit = _f.find_department_item(ITEM)
        log(f"现场预置：screen={_f.screen()} 找到{ITEM}={bool(hit)}")
        if not hit:
            log("警告：预置现场未找到目标，兑换任务可能 not_found", "warn")
    except Exception as exc:  # noqa: BLE001
        log(f"现场预置失败（继续尝试）: {exc!r}", "warn")

    log(f"live={config_mod.live_enabled(cfg)} item={ITEM}")
    runtime, meta = build_gui_supervisor(cfg, plan, log_cb=log,
                                         operator="exchange_e2e_verify")
    result: dict = {
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "item": ITEM,
        "run_id": meta.get("run_id"),
        "live": meta.get("live"),
        "mode": meta.get("mode_controller").state.mode.value
        if meta.get("mode_controller") else "?",
    }
    try:
        n = runtime.start()
        result["queued"] = n
        log(f"入队 {n} 个任务", "ok")
        dr = runtime.drain(stop_on_unknown=False)
        d = dr.to_dict()
        result["summary"] = {k: v for k, v in d.items() if k != "records"}
        result["records"] = d.get("records") or []
        for r in result["records"]:
            log(f"任务 {r.get('task_id')} → {r.get('task_state')} "
                f"reason={r.get('reason')}", "ok" if r.get("task_state") == "done" else "warn")
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"{type(exc).__name__}: {exc}"
        import traceback
        result["traceback"] = traceback.format_exc(limit=5)
        log(f"异常: {exc!r}", "error")
    finally:
        # 截当前屏幕存证
        try:
            from dfauto.session import GameSession
            from dfauto.flows import GameFlows
            f = GameFlows(GameSession(cfg, dry_run=False))
            shot = f.s.shot()
            import cv2
            cv2.imwrite(str(OUT / "after_screen.png"), shot.img)
            result["screen_after"] = f.screen()
        except Exception as exc:  # noqa: BLE001
            result["screen_error"] = repr(exc)
        try:
            runtime.stop(reason="verify_done", clean=False)
            runtime.close()
        except Exception:  # noqa: BLE001
            pass

    result["log"] = log_lines
    (OUT / "report.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("REPORT:", OUT / "report.json")
    # 关键判定打印
    for r in result.get("records", []):
        data = r.get("data") or {}
        print("VERDICT:", r.get("task_state"), "| reason:", r.get("reason"),
              "| barter:", data.get("barter"), "| before:", data.get("action_before"),
              "| after:", data.get("action_after"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
