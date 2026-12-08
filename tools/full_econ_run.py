# -*- coding: utf-8 -*-
"""全链路经济实跑控制器：行情扫描 -> 计划生成 -> 领取 -> 买卖/制造 -> 出售 -> 收益领取。

与 GUI 手工点「更新行情 → 生成计划 → F9」等价，但：
  * 每一步的输入/输出/反应都落盘（logs/full_econ_<stamp>.log + state/heartbeat）；
  * 心跳由独立线程维护，执行任务期间不会因主线程阻塞被误判卡死；
  * 到 --seconds 或检测到急停标记/F12 时停止，并生成阶段化报告。

不修改任何规则：live/safety/respect_daily_windows 全部沿用 config.yaml。
用法：python tools/full_econ_run.py --seconds 1800
"""
from __future__ import annotations

import argparse
import faulthandler
import json
import os
import shutil
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

# 原生崩溃（onnxruntime 等）不打 Python 栈，打开 faulthandler 落盘定位。
_CRASH = ROOT / "logs" / "full_econ_crash.log"
_CRASH.parent.mkdir(parents=True, exist_ok=True)
_crash_fp = open(_CRASH, "a", encoding="utf-8", buffering=1)
faulthandler.enable(file=_crash_fp, all_threads=True)

from dfauto import config as config_mod  # noqa: E402
from dfauto.submit_guard import supervisor_operation  # noqa: E402

STAMP = datetime.now().strftime("%Y%m%d_%H%M%S")
LOG_DIR = ROOT / "logs"
RUN_DIR = ROOT / "docs" / "audit" / f"full_econ_{STAMP}"
FLAG_PATH = ROOT / "data" / "supervisor" / "f9_emergency_stop.flag"
LOGFILE = LOG_DIR / f"full_econ_{STAMP}.log"
HEARTBEAT = LOG_DIR / f"full_econ_{STAMP}.heartbeat"
STATEFILE = LOG_DIR / f"full_econ_{STAMP}.state.json"

LOG_DIR.mkdir(exist_ok=True)
RUN_DIR.mkdir(parents=True, exist_ok=True)

_lock = threading.Lock()
_events: list[dict] = []
_status = {
    "stamp": STAMP,
    "status": "init",
    "phase": "init",
    "updated": "",
    "pid": os.getpid(),
    "logfile": str(LOGFILE),
}
_phase_t0 = time.time()
_stop = threading.Event()
_market_quotes: dict = {}


def log(msg: str, level: str = "info", **extra) -> None:
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} [{level}] {msg}"
    with _lock:
        _events.append({"t": line[:19], "phase": _status["phase"],
                        "level": level, "msg": msg, "extra": extra or None})
        try:
            with LOGFILE.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except Exception:  # noqa: BLE001
            pass
    print(line, flush=True)


def set_phase(phase: str, **extra) -> None:
    global _phase_t0
    with _lock:
        _status["phase"] = phase
        _status["status"] = extra.pop("status", "running")
        _status.update(extra)
        _status["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        _phase_t0 = time.time()
    log(f"===== 阶段切换：{phase} =====", "phase")


def write_state(**extra) -> None:
    with _lock:
        _status.update(extra)
        _status["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        data = dict(_status)
    try:
        STATEFILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def heartbeat_loop(seconds: float) -> None:
    """独立线程写心跳：主线程执行任务/点击时也不会让看护误判卡死。"""
    from dfauto.automation import hotkey_down  # 纯读键盘状态，不注入

    while not _stop.is_set():
        try:
            HEARTBEAT.write_text(str(int(time.time())), encoding="utf-8")
            write_state()
        except Exception:  # noqa: BLE001
            pass
        try:
            if FLAG_PATH.exists():
                log("检测到急停标记，请求停止", "warn")
                _stop.set()
                break
            if hotkey_down("F12"):
                log("检测到 F12，请求停止", "warn")
                _stop.set()
                break
        except Exception:  # noqa: BLE001
            pass
        _stop.wait(5.0)


def deadline_hit(deadline: float) -> bool:
    if time.time() >= deadline:
        log("已到运行时长上限，跳过后续阶段", "warn")
        return True
    if _stop.is_set():
        log("收到停止信号，跳过后续阶段", "warn")
        return True
    return False


def run_thread(fn, timeout: float, name: str):
    """在守护线程里跑可能触网/耗时的一步，超时则放弃（避免整轮被网络卡死）。"""
    box: dict = {}

    def work() -> None:
        try:
            box["value"] = fn()
        except Exception as exc:  # noqa: BLE001
            box["error"] = f"{type(exc).__name__}: {exc}"
            box["trace"] = traceback.format_exc(limit=3)

    th = threading.Thread(target=work, name=name, daemon=True)
    th.start()
    th.join(timeout)
    if th.is_alive():
        return None, f"超时（>{timeout:.0f}s）"
    if "error" in box:
        return None, box.get("trace") or box["error"]
    return box.get("value"), None


# --------------------------------------------------------------------------- 阶段1 行情
def phase_market(cfg: dict) -> dict:
    set_phase("market_scan")

    def _fetch():
        try:
            from dfauto.gui import load_market_sync
            return load_market_sync(cfg, timeout=30)
        except Exception:  # noqa: BLE001 - GUI 依赖不可用时退回行情源
            from dfauto.market import sources as msrc
            res = msrc.fetch_all_detailed(cfg)
            return res

    log("开始更新行情（经济决策扫描）…")
    t0 = time.time()
    res, err = run_thread(_fetch, 180, "market")
    if err:
        log(f"行情更新失败/超时：{err}", "error")
        return {"ok": False, "error": err, "seconds": round(time.time() - t0, 1)}
    try:
        quotes, source, ts = res
    except Exception:  # noqa: BLE001
        log(f"行情返回格式异常：{type(res).__name__}", "error")
        return {"ok": False, "error": f"bad_result:{type(res).__name__}",
                "seconds": round(time.time() - t0, 1)}
    _market_quotes.clear()
    _market_quotes.update(quotes)
    log(f"行情更新完成：{len(quotes)} 条，来源={source}，"
        f"时间={time.strftime('%H:%M:%S', time.localtime(ts))}", "ok")
    return {"ok": True, "count": len(quotes), "source": source, "ts": ts,
            "seconds": round(time.time() - t0, 1)}


# --------------------------------------------------------------------------- 阶段2 计划
def phase_plan(cfg: dict, quotes, deadline: float) -> dict:
    set_phase("plan_build")
    from dfauto.planner import build_plan, save_plan

    old_plan = ROOT / "data" / "plan.json"
    if old_plan.exists():
        try:
            shutil.copy2(old_plan, RUN_DIR / "plan_before.json")
            log(f"旧计划已备份 -> {RUN_DIR / 'plan_before.json'}")
        except Exception as exc:  # noqa: BLE001
            log(f"备份旧计划失败：{exc!r}", "warn")

    log("开始生成计划（决策制定）…")
    t0 = time.time()
    plan, err = run_thread(lambda: build_plan(quotes or {}, cfg=cfg), 300, "plan")
    if err or plan is None:
        log(f"计划生成失败/超时：{err}", "error")
        return {"ok": False, "error": err, "seconds": round(time.time() - t0, 1)}

    slots = {fac: [getattr(o, "output", str(o)) for o in (opts or [])]
             for fac, opts in (getattr(plan, "slots", {}) or {}).items()}
    buy_n = len(getattr(plan, "buy_list", []) or [])
    log(f"计划生成完成：slots={slots} 采购项={buy_n} "
        f"候选={len(getattr(plan, 'options', []) or [])} 耗时={time.time() - t0:.1f}s", "ok")
    for w in list(getattr(plan, "warnings", []) or [])[:8]:
        log(f"计划警告：{w}", "warn")
    try:
        pj, pm = save_plan(plan)
        log(f"计划已写入 {pj} / {pm}", "ok")
    except Exception as exc:  # noqa: BLE001
        log(f"保存计划失败：{exc!r}", "error")
    return {"ok": True, "slots": slots, "buy_count": buy_n,
            "options": len(getattr(plan, "options", []) or []),
            "warnings": list(getattr(plan, "warnings", []) or []),
            "seconds": round(time.time() - t0, 1)}


def load_plan_dict() -> dict:
    p = json.loads((config_mod.DATA / "plan.json").read_text(encoding="utf-8"))
    return {
        "slots": p.get("slots") or {},
        "windows": p.get("windows") or {},
        "material_windows": p.get("material_windows") or {},
        "buy_list": p.get("buy_list") or [],
        "sell_list": p.get("sell_list") or [],
        "quotes": p.get("quotes") or {},
        "generated_at": p.get("generated_at", time.time()),
    }


# --------------------------------------------------------------------------- 阶段3 领取
def phase_claim(flows) -> dict:
    set_phase("claim_production")
    log("开始特勤处制造领取（claim_all）…")
    out = {"claim_all": None}
    try:
        with supervisor_operation("full_econ_claim_all", "claim", "claim_all"):
            n = flows.claim_all()
        out["claim_all"] = n
        log(f"特勤处领取返回：{n} 次", "ok" if n else "info",
            claim_all=n)
    except Exception as exc:  # noqa: BLE001
        out["claim_all_error"] = f"{type(exc).__name__}: {exc}"
        log(f"特勤处领取异常：{exc!r}\n{traceback.format_exc(limit=3)}", "error")
    return out


# --------------------------------------------------------------------------- 阶段4 执行
def phase_execute(cfg: dict) -> dict:
    set_phase("execute_supervisor")
    from dfauto.gui_supervisor import build_gui_supervisor

    plan = load_plan_dict()
    log(f"执行计划：slots={ {f: [o.get('output') for o in v] for f, v in (plan['slots'] or {}).items()} }")
    log(f"采购清单 {len(plan['buy_list'])} 项；出售清单 {len(plan['sell_list'])} 项")
    out = {"ok": False, "count": 0, "records": [], "summary": {}}
    try:
        runtime, meta = build_gui_supervisor(
            cfg, plan, log_cb=lambda m, lvl="info": log(m, lvl), operator="full_econ", assist=False)
        mode = meta.get("mode_controller").state.mode.value if meta.get("mode_controller") else "?"
        log(f"Supervisor 构建完成：mode={mode} run_id={meta.get('run_id')} "
            f"live={config_mod.live_enabled(cfg)}", "ok")
        out.update(run_id=meta.get("run_id"), mode=mode)
        count = runtime.start()
        out["count"] = count
        log(f"任务入队 {count} 个，开始 drain…", "ok")
        # 记录 task_id -> 业务/目标，便于报告还原「哪个动作触发了什么反应」
        # 注意：任务在 runtime.start() 才入队，start 前 queue 是空的；必须读
        # runtime.planned_tasks（2026-11-22 报告任务表为空的根因）。
        try:
            for t in runtime.planned_tasks:
                payload = getattr(t, "payload", {}) or {}
                out["records"].append({
                    "task_id": getattr(t, "task_id", ""),
                    "kind": getattr(getattr(t, "kind", None), "value", str(getattr(t, "kind", ""))),
                    "target": payload.get("output") or payload.get("name") or payload.get("item") or "",
                    "facility": payload.get("facility", ""),
                    "state": "queued", "reason": "", "submitted": None,
                })
        except Exception as exc:  # noqa: BLE001
            log(f"读取任务队列失败：{exc!r}", "warn")

        # 整夜无人值守：遇到「已提交但无法验证」的任务只把它挂起，不再让整轮停机
        # （2026-11-20 00:43 就是被这一条把 19 个任务砍到 5 个）。
        # 挂起任务不会被重试；预算上限仍由 SafetyLedger 按小时兜底。
        result = runtime.drain(stop_on_unknown=False)
        rdict = result.to_dict()
        out["summary"] = {k: v for k, v in rdict.items() if k != "records"}
        by_id = {r.get("task_id"): r for r in (rdict.get("records") or [])}
        for row in out["records"]:
            rec = by_id.get(row["task_id"]) or {}
            row["state"] = rec.get("task_state", "?")
            row["reason"] = rec.get("reason", "")
            row["submitted"] = rec.get("submitted")
        for row in out["records"]:
            log(f"任务 {row['kind']}/{row['target'] or row['facility']} → {row['state']}"
                f"（{row['reason']}）", "ok" if row["state"] == "done" else "warn", **row)
        log(f"执行完成：{json.dumps(out['summary'], ensure_ascii=False)}", "ok")
        out["ok"] = True
        try:
            runtime.stop(reason="manual", clean=True)
        except Exception:  # noqa: BLE001
            pass
        try:
            runtime.close()
        except Exception:  # noqa: BLE001
            pass
        out["rdict"] = rdict
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"{type(exc).__name__}: {exc}"
        log(f"执行阶段异常：{exc!r}\n{traceback.format_exc(limit=4)}", "error")
    return out


def phase_execute_custom(cfg: dict) -> dict:
    """阶段4b：自定义决策层计划 → Supervisor 任务 → 执行.

    与 phase_execute 的区别：任务来自 ``custom_layer_plan.json``（用户在 GUI 填的
    买/换/造清单），不是旧 planner 的 plan.json。转换/安全闸/心跳/预算全部复用
    已验证的 build_gui_supervisor 链路。价格上限由 custom_exec 动态算。
    """
    set_phase("execute_custom")
    from dfauto.gui_supervisor import build_gui_supervisor
    from dfauto import custom_exec as CE

    out: dict = {"ok": False, "count": 0, "records": [], "summary": {}}
    try:
        plan = CE.load_plan()
        cc = cfg.get("custom_craft") or {}
        rehearse = bool(cc.get("rehearse", True))
        log(f"自定义决策层计划：buy={len(plan.get('buy') or [])} "
            f"craft={len(plan.get('craft') or [])} exchange={len(plan.get('exchange') or [])} "
            f"（{'演练' if rehearse else '实跑'}）", "info")

        # 演练时强制 runtime dry_run；实跑沿用 config.live
        live = config_mod.live_enabled(cfg) and not rehearse
        run_cfg = dict(cfg)
        if rehearse:
            ac = dict(run_cfg.get("automation") or {})
            ac["dry_run"] = True
            run_cfg["automation"] = ac
            sa = dict(run_cfg.get("safety") or {})
            sa["live_trading"] = False
            run_cfg["safety"] = sa

        # 传伪 plan dict 给 build_gui_supervisor：runtime.create 会用真实 run_id
        # 调 converter.plan_to_tasks，保证 task.run_id 与 run_id 一致（否则被 scope 拒绝）。
        # 不能预先用固定 run_id 转 tasks（SupervisorScopeError，2026-11-22 演练踩过）。
        sp = CE.build_supervisor_plan(plan, run_cfg, log=lambda m, lvl="info": log(m, lvl))
        out["task_count"] = len(sp["buy_list"]) + sum(len(v) for v in sp["slots"].values())
        log(f"自定义任务编排完成：买入 {len(sp['buy_list'])} + 制造 "
            f"{sum(len(v) for v in sp['slots'].values())}", "ok")

        runtime, meta = build_gui_supervisor(
            run_cfg, sp, log_cb=lambda m, lvl="info": log(m, lvl),
            operator="custom_craft", assist=False,
            startup_mode="observe" if rehearse else None)
        # 从 runtime 计划清单读任务（run_id 已由 runtime 统一；start 前 queue 为空）
        for t in runtime.planned_tasks:
            p = t.payload or {}
            out["records"].append({
                "task_id": t.task_id, "kind": t.kind.value,
                "target": p.get("name") or p.get("item") or "",
                "facility": p.get("facility", ""),
            })
        count = runtime.start()
        out["count"] = count
        result = runtime.drain(stop_on_unknown=False)
        rdict = result.to_dict()
        out["summary"] = {k: v for k, v in rdict.items() if k != "records"}
        by_id = {r.get("task_id"): r for r in (rdict.get("records") or [])}
        for row in out["records"]:
            rec = by_id.get(row["task_id"]) or {}
            row["state"] = rec.get("task_state", "?")
            row["reason"] = rec.get("reason", "")
            row["submitted"] = rec.get("submitted")
        for row in out["records"]:
            log(f"自定义任务 {row['kind']}/{row['target']} → {row.get('state')}"
                f"（{row.get('reason','')}）",
                "ok" if row.get("state") == "done" else "warn", **row)
        out["run_id"] = meta.get("run_id")
        out["ok"] = True
        try:
            runtime.stop(reason="manual", clean=True)
        finally:
            try:
                runtime.close()
            except Exception:  # noqa: BLE001
                pass
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"{type(exc).__name__}: {exc}"
        log(f"自定义决策层执行异常：{exc!r}\n{traceback.format_exc(limit=4)}", "error")
    return out


# --------------------------------------------------------------------------- 阶段5 交易行
def phase_market_ops(flows, cfg: dict) -> dict:
    set_phase("market_income_and_sell")
    live = config_mod.live_enabled(cfg)
    out: dict = {}
    log("导航到交易行出售页（领取/出售共用）…")
    try:
        ok = flows._market_ensure("sell")
        log(f"交易行导航：{'成功' if ok else '失败'}", "ok" if ok else "error")
        out["nav_ok"] = ok
        if not ok:
            return out
    except Exception as exc:  # noqa: BLE001
        log(f"交易行导航异常：{exc!r}", "error")
        return {"nav_ok": False, "error": repr(exc)}

    # 5a 交易收益领取
    set_phase("market_income_claim")
    try:
        with supervisor_operation("full_econ_income", "claim", "claim_market_income"):
            res = flows.claim_market_income()
        out["income"] = res
        log(f"交易行收益领取返回：{res}", "ok" if res == "claimed" else "info")
    except Exception as exc:  # noqa: BLE001
        out["income_error"] = f"{type(exc).__name__}: {exc}"
        log(f"收益领取异常：{exc!r}", "error")

    # 5b 出售计划（daily_window / price_threshold，规则不做任何改动）
    set_phase("sell_plan")
    try:
        from dfauto.automation import AutomationRunner
        runner = AutomationRunner(cfg, plan=None, log_cb=log)
        runner._maybe_sell(flows)
        out["sell_checked"] = True
        log("出售检查完成（遵循 daily_window / price_threshold 规则）", "ok")
    except Exception as exc:  # noqa: BLE001
        out["sell_error"] = f"{type(exc).__name__}: {exc}"
        log(f"出售检查异常：{exc!r}", "error")

    # 5b2 自定义售卖清单（GUI 生成；位置辅助 + 品名核对 + 现有定价闸）
    # 默认 enabled=false 完全不执行；开启后默认 rehearse=true 只核对不上架。
    cs_cfg = cfg.get("custom_sell") or {}
    if bool(cs_cfg.get("enabled", False)):
        set_phase("custom_sell_list")
        try:
            from dfauto import custom_sell as CS
            entries = CS.load_list()
            if entries:
                rehearse = bool(cs_cfg.get("rehearse", True))
                log(f"自定义售卖清单 {len(entries)} 条（{'演练' if rehearse else '实卖'}）…")
                rs = CS.execute_list(
                    flows, entries, allow=True, rehearse=rehearse, cfg=cfg,
                    emit=lambda m, lvl="info": log(m, lvl))
                out["custom_sell"] = rs
                done = sum(1 for r in rs if r.get("result") in ("listed", "rehearse"))
                log(f"自定义售卖完成：{done}/{len(rs)} 条核对通过", "ok" if done else "warn")
            else:
                out["custom_sell"] = "empty"
                log("自定义售卖清单为空，跳过", "info")
        except Exception as exc:  # noqa: BLE001
            out["custom_sell_error"] = f"{type(exc).__name__}: {exc}"
            log(f"自定义售卖清单异常：{exc!r}", "error")

    # 5c 余额（作为「反应」证据，失败不影响结论）
    try:
        bal = flows.market_read_balance(click=live)
        out["balance"] = bal
        log(f"当前余额读数：{bal}", "info")
    except Exception as exc:  # noqa: BLE001
        log(f"读取余额失败：{exc!r}", "warn")
    return out


# --------------------------------------------------------------------------- 报告
def build_report(cfg: dict, phases: dict, stop_reason: str, elapsed: float,
                 cycles: list[dict] | None = None) -> Path:
    live = config_mod.live_enabled(cfg)
    auto = cfg.get("automation") or {}
    safety = cfg.get("safety") or {}

    ex = phases.get("execute") or {}
    records = ex.get("records") or []
    states = {}
    for r in records:
        states[r["state"]] = states.get(r["state"], 0) + 1

    fail_reasons = {}
    for r in records:
        if r["state"] in ("failed", "blocked", "unknown_hold"):
            key = (r.get("reason") or "未注明").split("：")[0][:40]
            fail_reasons[key] = fail_reasons.get(key, 0) + 1

    lines = [
        f"# DFAuto 全链路经济实跑报告 {STAMP}",
        "",
        f"- 生成时间：{datetime.now():%Y-%m-%d %H:%M:%S}",
        f"- 运行时长：{elapsed:.0f}s；停止原因：**{stop_reason}**",
        f"- 真实模式 live={live}；respect_daily_windows={auto.get('respect_daily_windows')}；"
        f"预算上限={safety.get('max_spend_per_hour')}/小时",
        "",
        "## 一、链路与口径",
        "本轮按 GUI 手工流程等价执行：**更新行情（经济扫描）→ 生成计划（决策）→ "
        "特勤处领取 → Supervisor 执行买卖/制造（F9 同款后端，自带 SubmitAuthority）→ "
        "交易行收益领取 → 出售计划检查**。",
        "",
        "## 二、各阶段结果",
    ]
    for key, title in (("market", "1. 行情扫描"), ("plan", "2. 计划生成"),
                       ("claim", "3. 特勤处领取"), ("execute", "4. 执行（买卖/制造）"),
                       ("market_ops", "5. 交易行（收益领取/出售/余额）")):
        data = phases.get(key)
        lines.append("")
        lines.append(f"### {title}")
        if not data:
            lines.append("- 未执行（超出时长或提前停止）")
            continue
        lines.append("```json")
        lines.append(json.dumps(data, ensure_ascii=False, indent=2, default=str)[:6000])
        lines.append("```")

    if cycles:
        lines += ["", "## 二.5 轮次汇总（整夜多轮）", "",
                  "| 轮 | 开始 | 结束 | 行情 | 采购项 | 领取 | 执行 done/failed/blocked | 收益领取 | 余额 | 备注 |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        for c in cycles:
            ex = c.get("exec") or {}
            lines.append(
                f"| {c.get('cycle')} | {c.get('started','')} | {c.get('finished','')} | "
                f"{c.get('market_count') or '-'} | {c.get('plan_buy') if c.get('plan_buy') is not None else '-'} | "
                f"{c.get('claim_all') if c.get('claim_all') is not None else '-'} | "
                f"{ex.get('done','-')}/{ex.get('failed','-')}/{ex.get('blocked','-')} | "
                f"{c.get('income') or '-'} | {c.get('balance') or '-'} | "
                f"{(c.get('error') or c.get('stopped') or '')[:40]} |")
        total_done = sum((c.get("exec") or {}).get("done", 0) or 0 for c in cycles)
        total_failed = sum((c.get("exec") or {}).get("failed", 0) or 0 for c in cycles)
        total_blocked = sum((c.get("exec") or {}).get("blocked", 0) or 0 for c in cycles)
        lines += ["", f"- 累计：成功 {total_done} 个任务、失败 {total_failed}、阻塞 {total_blocked}。",
                  f"- 领取合计：{sum((c.get('claim_all') or 0) for c in cycles)} 次。"]
        # 全轮次的失败原因归类（用来判断该修什么）
        agg: dict[str, int] = {}
        for c in cycles:
            for r in (c.get("records") or []):
                if r.get("state") in ("failed", "blocked"):
                    key = str(r.get("reason") or "未注明").split("：")[0][:36]
                    agg[key] = agg.get(key, 0) + 1
        lines += ["", "### 全轮次失败/阻塞原因归类", "```json",
                  json.dumps(dict(sorted(agg.items(), key=lambda kv: -kv[1])),
                             ensure_ascii=False, indent=2), "```"]

    lines += [
        "",
        "## 三、任务级结果（执行阶段）",
        "",
        "| # | 类型 | 目标 | 状态 | 已提交 | 原因 |",
        "|---|------|------|------|--------|------|",
    ]
    for i, r in enumerate(records, 1):
        lines.append(f"| {i} | {r['kind']} | {r['target'] or r['facility']} | "
                     f"{r['state']} | {r['submitted']} | {r['reason']} |")
    lines += [
        "",
        f"- 状态统计：{json.dumps(states, ensure_ascii=False)}",
        f"- 失败原因归类：{json.dumps(fail_reasons, ensure_ascii=False)}",
        "",
        "## 四、结论",
    ]
    done = states.get("done", 0)
    failed = states.get("failed", 0)
    blocked = states.get("blocked", 0)
    lines.append(f"- 执行阶段共 {len(records)} 个任务：成功 {done}，失败 {failed}，阻塞 {blocked}。")
    claim = (phases.get("claim") or {}).get("claim_all")
    lines.append(f"- 特勤处领取：{claim if claim is not None else '未执行/异常'} 次。")
    mk = phases.get("market_ops") or {}
    lines.append(f"- 交易行收益领取：{mk.get('income', '未执行')}；余额：{mk.get('balance', '未读到')}。")
    lines.append(f"- 出售检查：{'已执行' if mk.get('sell_checked') else '未执行/异常'}。")
    # 兑换结论必须按本轮实际执行记录统计（不能写死「未生成」，2026-11-21 实跑发现
    # 打开 enable_exchange 后确实生成并执行了兑换任务，旧文案与事实矛盾）。
    ex_records = [r for r in records if r.get("kind") == "exchange"]
    if ex_records:
        ex_states: dict[str, int] = {}
        for r in ex_records:
            st = r.get("state", "?")
            ex_states[st] = ex_states.get(st, 0) + 1
        ex_targets = "、".join(str(r.get("target", "?")) for r in ex_records)
        lines.append(f"- 兑换：本轮执行 {len(ex_records)} 个（{ex_targets}），结果 {ex_states}。")
    else:
        lines.append("- 兑换：本轮计划未生成 exchange 任务，未执行。")
    if "未配置 SubmitAuthority" in LOGFILE.read_text(encoding="utf-8", errors="replace"):
        lines.append("- ⚠ 日志中出现 SubmitAuthority 拒绝：需回看具体动作。")
    else:
        lines.append("- 日志中无 SubmitAuthority 拒绝：提交全部走 Supervisor 授权路径。")
    lines += ["", "## 五、完整时间线", "```text"]
    with _lock:
        lines += [f"{e['t']} [{e['phase']}/{e['level']}] {e['msg']}" for e in _events]
    lines += ["```", ""]

    path = RUN_DIR / "report.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


# --------------------------------------------------------------------------- 主流程
def main() -> int:
    ap = argparse.ArgumentParser(description="DFAuto 全链路经济实跑")
    ap.add_argument("--seconds", type=int, default=1800, help="总运行时长（默认1800秒）")
    ap.add_argument("--cooldown", type=int, default=120,
                    help="轮次之间的间隔秒数（默认120；0=跑完立刻下一轮）")
    ap.add_argument("--max-cycles", type=int, default=0,
                    help="最多跑几轮（0=不限，直到 --seconds 用完）")
    ap.add_argument("--dry-run", action="store_true",
                    help="强制全局演练（覆盖 config 的 dry_run/live_trading），不真点不提交")
    args = ap.parse_args()

    cfg = config_mod.load()
    if args.dry_run:
        # 全局演练：不写回 config，只在本进程内覆盖，跑完不影响 config.yaml
        ac = dict(cfg.get("automation") or {})
        ac["dry_run"] = True
        cfg["automation"] = ac
        sa = dict(cfg.get("safety") or {})
        sa["live_trading"] = False
        cfg["safety"] = sa
        log("--dry-run：本进程强制全局演练，config.yaml 未改动", "warn")
    live = config_mod.live_enabled(cfg)
    start_ts = time.time()
    deadline = start_ts + args.seconds
    log(f"全链路实跑启动：live={live} 时长={args.seconds}s pid={os.getpid()}")
    log(f"日志：{LOGFILE}")
    write_state(status="running", phase="init")

    # 清残留急停标记
    try:
        if FLAG_PATH.exists():
            FLAG_PATH.unlink()
            log("清除残留急停标记")
    except Exception as exc:  # noqa: BLE001
        log(f"清除急停标记失败：{exc!r}", "warn")

    hb = threading.Thread(target=heartbeat_loop, args=(args.seconds,), name="hb", daemon=True)
    hb.start()

    # 健康检查：游戏窗口
    set_phase("health_check")
    from dfauto import winio
    win = winio.find_game_window()
    if not win:
        log("未找到游戏窗口《三角洲行动》，退出", "error")
        _stop.set()
        write_state(status="failed", error="no_game_window")
        return 1
    log(f"游戏窗口：{win.title!r} 客户区={win.client_size()} 前台={win.is_foreground()}")
    if not win.foreground():
        win.foreground()
        time.sleep(0.6)

    phases: dict = {}
    cycles: list[dict] = []
    flows = None
    session = None

    try:
        for cycle_no in range(1, 10_000):
            if deadline_hit(deadline) or _stop.is_set():
                break
            if args.max_cycles and cycle_no > args.max_cycles:
                log(f"已达最大轮次 {args.max_cycles}，停止", "info")
                break
            if cycle_no > 1 and args.cooldown > 0:
                log(f"轮次间隔 {args.cooldown}s（心跳继续，可 F12/急停）")
                end = min(deadline, time.time() + args.cooldown)
                while time.time() < end and not _stop.is_set():
                    time.sleep(1.0)
                if deadline_hit(deadline):
                    break

            cyc: dict = {"cycle": cycle_no, "started": time.strftime("%H:%M:%S")}
            log(f"########## 第 {cycle_no} 轮开始 ##########", "phase")
            _market_quotes.clear()
            phases = {}          # 报告里的「最近一轮」明细

            # 单轮异常不终止整夜：记录后进入下一轮（会话失效等真故障会在下面显式 break）
            try:
                # 1 行情
                phases["market"] = phase_market(cfg)

                # 2 计划（行情不可用时沿用现有计划，避免用空行情生成空计划）
                if not deadline_hit(deadline):
                    if phases.get("market", {}).get("ok") or _market_quotes:
                        phases["plan"] = phase_plan(cfg, _market_quotes, deadline)
                    else:
                        set_phase("plan_build")
                        log("行情不可用，沿用现有 data/plan.json，不重新生成计划", "warn")
                        phases["plan"] = {"ok": False, "skipped": True,
                                          "reason": "market_unavailable"}

                # 3/4/5 需要真实会话（会话只建一次，多轮复用）
                if not deadline_hit(deadline):
                    if session is None:
                        from dfauto.session import GameSession
                        from dfauto.flows import GameFlows
                        session = GameSession(cfg, dry_run=not live, log_cb=log)
                        if not session.ensure_window():
                            log("GameSession 无法就绪，后续轮次不再执行", "error")
                            cyc["stopped"] = "no_session"
                            cycles.append(cyc)
                            _stop.set()
                            break
                        flows = GameFlows(session)
                    phases["claim"] = phase_claim(flows)
                    if not deadline_hit(deadline):
                        cc = cfg.get("custom_craft") or {}
                        if bool(cc.get("enabled", False)):
                            # 自定义决策层：从 custom_layer_plan 生成任务并执行
                            phases["execute"] = phase_execute_custom(cfg)
                        else:
                            phases["execute"] = phase_execute(cfg)
                    if not deadline_hit(deadline):
                        phases["market_ops"] = phase_market_ops(flows, cfg)
            except Exception as exc:  # noqa: BLE001
                cyc["error"] = f"{type(exc).__name__}: {exc}"
                log(f"第 {cycle_no} 轮异常，已跳过并继续：{exc!r}\n"
                    f"{traceback.format_exc(limit=4)}", "error")

            # 本轮小结
            ex = phases.get("execute") or {}
            cyc.update({
                "finished": time.strftime("%H:%M:%S"),
                "market_count": (phases.get("market") or {}).get("count"),
                "plan_buy": (phases.get("plan") or {}).get("buy_count"),
                "claim_all": (phases.get("claim") or {}).get("claim_all"),
                "exec": ex.get("summary"),
                "records": ex.get("records") or [],
                "income": (phases.get("market_ops") or {}).get("income"),
                "balance": (phases.get("market_ops") or {}).get("balance"),
                "sell_checked": (phases.get("market_ops") or {}).get("sell_checked"),
            })
            cycles.append(cyc)
            log(f"########## 第 {cycle_no} 轮结束：{json.dumps(cyc.get('exec') or {}, ensure_ascii=False)} ##########", "phase")

        # 保持存活到 deadline（心跳继续），支持 F12/急停标记
        while time.time() < deadline and not _stop.is_set():
            time.sleep(1.0)
    except Exception as exc:  # noqa: BLE001
        log(f"主流程异常：{exc!r}\n{traceback.format_exc(limit=5)}", "error")

    _stop.set()
    elapsed = time.time() - start_ts
    if FLAG_PATH.exists():
        stop_reason = "emergency_flag"
    elif elapsed >= args.seconds - 5:
        stop_reason = "timeout"
    else:
        stop_reason = "early_stop"
    write_state(status="done", stop_reason=stop_reason)

    try:
        report = build_report(cfg, phases, stop_reason, elapsed, cycles)
        log(f"报告已写入 {report}", "ok")
    except Exception as exc:  # noqa: BLE001
        log(f"写报告失败：{exc!r}\n{traceback.format_exc(limit=3)}", "error")
    try:
        (RUN_DIR / "stats.json").write_text(
            json.dumps({"stamp": STAMP, "stop_reason": stop_reason,
                        "elapsed_s": round(elapsed, 1), "phases": phases,
                        "cycles": cycles},
                       ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

    try:
        if session is not None:
            session.stopped.set()
    except Exception:  # noqa: BLE001
        pass
    log(f"实跑结束：reason={stop_reason} elapsed={elapsed:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
