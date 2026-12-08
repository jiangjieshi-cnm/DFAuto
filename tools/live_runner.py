"""实战运行器（LIVE）：走与 GUI 完全相同的生产链路，不含任何旁路脚本。

链路：Task → ServiceAdapter → BuyService/SellService/... → SubmitGate → flows 原语

与 GUI F9 的差异只有两点：不启动 tkinter；不写 Supervisor 检查点（单次调试用）。
真实权限仍然只由 ``config.live_enabled(cfg)``（safety.live_trading + dry_run=false）
决定，不在本脚本里硬编码任何开关。

用法：
    python tools/live_runner.py buy 原木木板 --qty 1 --max-unit-price 6000
    python tools/live_runner.py state
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import config as config_mod  # noqa: E402
from dfauto.flows import GameFlows  # noqa: E402
from dfauto.services.compat import GameFlowsBuyBackend  # noqa: E402
from dfauto.session import GameSession  # noqa: E402
from dfauto.supervisor.adapter import ServiceAdapter  # noqa: E402
from dfauto.supervisor.models import Task, TaskKind  # noqa: E402


def build(cfg: dict):
    live = config_mod.live_enabled(cfg)
    session = GameSession(cfg, dry_run=not live, log_cb=lambda m, lv="info": print(f"[{lv}] {m}"))
    flows = GameFlows(session)
    adapter = ServiceAdapter(
        {"buy": GameFlowsBuyBackend(flows)}, cfg=cfg, dry_run=not live,
        business_allow={k: True for k in ("buy", "sell", "craft", "exchange")},
    )
    return live, session, flows, adapter


def cmd_state(cfg: dict) -> int:
    live, session, _, _ = build(cfg)
    screen = session.classify(force=True)
    try:
        w, h = int(session._frame.size[0]), int(session._frame.size[1])
    except Exception:  # noqa: BLE001
        w = h = 0
    print(json.dumps({
        "live": live,
        "dry_run": not live,
        "admin": bool(__import__("ctypes").windll.shell32.IsUserAnAdmin()),
        "frame": f"{w}x{h}",
        "aspect": (f"{w / h:.3f}" if h else "unknown"),
        "screen": screen,
        "texts": [ln.text for ln in session.read()][:24],
        "safety": {k: v for k, v in (cfg.get("safety") or {}).items() if k.startswith("allow") or k == "live_trading"},
    }, ensure_ascii=False, indent=1))
    return 0


def cmd_buy(cfg: dict, args: argparse.Namespace) -> int:
    live, session, flows, adapter = build(cfg)
    print(f"live={live} dry_run={not live} screen={session.classify(force=True)}")
    task = Task(task_id="live_buy_1", run_id="live_run", kind=TaskKind.BUY,
                payload={"name": args.name, "qty": args.qty,
                         "max_unit_price": args.max_unit_price,
                         "max_total": args.max_total})
    dry = bool(not live or args.rehearse)
    if args.rehearse:
        print("[rehearse] 只演练到提交点：定位/读价/调数量/核对买条总价，绝不点购买条")
    out = adapter.run(task, dry_run=dry, confirm=bool(live and not dry))
    data = out.to_dict()
    print(json.dumps(data, ensure_ascii=False, indent=1, default=str))
    raw = getattr(out, "raw", None)
    if raw is not None and hasattr(raw, "to_dict"):
        print(json.dumps(raw.to_dict(), ensure_ascii=False, indent=1, default=str))
    return 0 if data.get("status") in ("ok", "dry_run", "assist") else 1


def cmd_sell(cfg: dict, args: argparse.Namespace) -> int:
    """上架出售：与 automation._maybe_sell 同一条链路（决策器 → flows 原语 → S02 站点）."""
    from dfauto import sellplan
    from dfauto.submit_guard import authorized_action

    live, session, flows, _ = build(cfg)
    print(f"live={live} dry_run={not live} screen={session.classify(force=True)}")

    qty = int(args.qty)
    price = int(args.price or 0)
    reason = "手动指定"
    if args.auto or price <= 0:
        targets = {t.name: t for t in sellplan.load_targets(cfg)}
        target = targets.get(args.name)
        if target is None:
            print(f"未在 sell_plan.targets 中找到 {args.name!r}，无法自动定价")
            return 2
        # 逐小时窗口：计划里有就用，没有就实时补拉 72h
        hours_map: dict = {}
        try:
            from dfauto import windows as win_mod
            from dfauto.market import zxfps_client as zx
            client = zx.get_client()
            item_id = int(client.find_item(args.name)["id"])
            prof, samples = win_mod.hourly_profile(client, item_id)
            if samples:
                hours_map[args.name] = prof
                print(f"逐小时窗口：{samples} 个样本，最贵时段 {sp_best(prof, target.window_rank)}")
            else:
                print("逐小时窗口：zxfps 无数据")
        except Exception as exc:  # noqa: BLE001
            print(f"逐小时窗口：取数失败 {type(exc).__name__}: {exc}")

        quote_price = price
        if quote_price <= 0:
            try:
                from dfauto.market import zxfps_client as zx
                quote_price = int(zx.get_client().fetch_item_price(args.name).get("price") or 0)
            except Exception as exc:  # noqa: BLE001
                print(f"现价：取数失败 {type(exc).__name__}: {exc}")
        d = sellplan.decide_one(target, quote_price=quote_price,
                                hours=hours_map.get(args.name), state=sellplan.load_state())
        print(f"决策：{d.action} qty={d.qty or '全部'} price={d.unit_price or '-'} | {d.reason}")
        if not d.should_sell:
            print("按规则不卖（这是预期行为，不是失败）")
            return 0
        qty, price, reason = d.qty, d.unit_price, d.reason

    if price <= 0:
        print("单价必须 > 0")
        return 2
    dry = bool(not live or args.rehearse)
    # 业务下限（如医疗箱 200,000）由 sell_plan 的 target 决定，手动执行也不能绕过：
    # 在售最低价低于它时 flows 会返回 price_below_min，不挂单。
    minp = 0
    for t in sellplan.load_targets(cfg):
        if t.name == args.name:
            minp = int(t.min_unit_price or 0)
            break
    if args.rehearse:
        print("[rehearse] 只演练到提交点：导航/定位/数量/价格全部回读核对，绝不点「上架」")
    with authorized_action("sell", "market_sell", f"live_sell:{args.name}"):
        res = flows.market_sell(args.name, qty, price, min_unit_price=minp,
                                allow=True, rehearse=dry)
    info = dict(getattr(flows, "_last_sell", {}) or {})
    print(json.dumps({"res": res, **info, "reason": reason}, ensure_ascii=False, indent=1))
    # 结果落状态文件，避免同一标的当天被重复卖
    if res == "listed":
        state = sellplan.load_state()
        sellplan.mark_sold(state, args.name, qty=int(info.get("qty") or qty),
                           unit_price=int(info.get("price") or price), ok=True, note=res)
        sellplan.clear_no_stock(state, args.name)
        sellplan.save_state(state)
    elif res == "not_found":
        ttl = int((cfg.get("sell_plan") or {}).get("no_stock_ttl_minutes") or 30)
        state = sellplan.load_state()
        sellplan.mark_no_stock(state, args.name, ttl_minutes=ttl)
        sellplan.save_state(state)
    return 0 if res in ("listed", "rehearse") else 1


def sp_best(hours, n: int):
    from dfauto import sellplan
    return sellplan.best_hours(sellplan.hourly_prices(hours), n)


def main() -> int:
    p = argparse.ArgumentParser(description="DFAuto 实战运行器（生产链路，无旁路）")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("state")
    b = sub.add_parser("buy")
    b.add_argument("name")
    b.add_argument("--qty", type=int, default=1)
    b.add_argument("--max-unit-price", type=int, default=0)
    b.add_argument("--max-total", type=int, default=0)
    b.add_argument("--rehearse", action="store_true",
                   help="演练：走完整流程到提交点但不点击购买条（不花钱）")
    s = sub.add_parser("sell", help="上架出售（sell_plan 决策 + 真实提交）")
    s.add_argument("name")
    s.add_argument("--qty", type=int, default=0, help="0 = 全部卖出")
    s.add_argument("--price", type=int, default=0,
                   help="0 = 按 sell_plan 自动决策；给定值仅作读不到表单默认价时的兜底，正常情况下原样用表单默认价")
    s.add_argument("--auto", action="store_true", help="强制走 sell_plan 规则（窗口/阈值）决策")
    s.add_argument("--rehearse", action="store_true",
                   help="演练：填好表单并回读核对，但不点「上架」")
    args = p.parse_args()

    cfg = config_mod.load()
    if args.cmd == "state":
        return cmd_state(cfg)
    if args.cmd == "sell":
        return cmd_sell(cfg, args)
    return cmd_buy(cfg, args)


if __name__ == "__main__":
    raise SystemExit(main())
