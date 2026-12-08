"""自动化运行器：把「生产计划」翻译成游戏内动作序列，带风控与失败保护."""
from __future__ import annotations

import logging
import threading
import time
import traceback
from datetime import datetime

from . import anchors as A
from . import config as config_mod
from . import winio
from .flows import GameFlows
from .session import GameSession

log = logging.getLogger("dfauto.automation")

try:
    import ctypes
    _u32 = ctypes.windll.user32
except Exception:  # pragma: no cover
    _u32 = None


def hotkey_down(vk_name: str) -> bool:
    """轮询按键是否按下（用于 F9/F12 起停热键）."""
    if _u32 is None:
        return False
    vk = winio.VK.get(vk_name.lower())
    if not vk:
        return False
    return bool(_u32.GetAsyncKeyState(vk) & 0x8000)


class AutomationRunner:
    """后台线程执行游戏自动化；GUI 通过 start()/stop()/is_running 控制."""

    def __init__(self, cfg: dict, plan=None, log_cb=None, safety=None) -> None:
        self.cfg = cfg
        self.plan = plan
        self.log_cb = log_cb
        self.safety = safety
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._session: GameSession | None = None
        self._flows: GameFlows | None = None
        self._fail_count = 0
        self._actions_done = 0
        self._last_error = ""
        self._trade_done = False        # 交易行可选钩子本轮到是否已处理（默认关闭）
        self._last_sell_check = 0.0     # 上次出售规则检查时间（sell_plan.refresh_seconds 节流）
        self._hours_cache: dict = {}    # 标的 -> (取数时间, 24 长逐小时价)；缺窗口数据时实时补拉

    # ---------------------------------------------------------------- 控制
    def start(self) -> bool:
        if self.is_running:
            self._emit("已经在运行中", "warning")
            return False
        dry = bool(self.cfg["automation"].get("dry_run", True))
        if not dry and self.cfg["game"].get("require_admin") and not self._is_admin():
            self._emit("未以管理员身份运行：无法向游戏窗口发送键鼠（UIPI 拦截）。"
                       "请用『启动.bat』以管理员身份重启；或先保持『干跑』模式只做识别练习。", "error")
            return False
        self._stop.clear()
        self._fail_count = 0
        self._thread = threading.Thread(target=self._run, name="dfauto-runner", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._session:
            self._session.stopped.set()

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    # ---------------------------------------------------------------- 内部
    @staticmethod
    def _is_admin() -> bool:
        try:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:  # noqa: BLE001
            return False

    def _emit(self, msg: str, level: str = "info") -> None:
        log.log(getattr(logging, level.upper(), logging.INFO), msg)
        if self.log_cb:
            try:
                self.log_cb(msg, level)
            except Exception:  # noqa: BLE001
                pass

    def _task_queue(self) -> list[tuple[str, str]]:
        """从计划中提取 (facility, item) 任务队列；无计划时用配置优先级兜底."""
        tasks: list[tuple[str, str]] = []
        if self.plan is not None:
            for fac, opts in (self.plan.slots or {}).items():
                for opt in opts:
                    tasks.append((fac, opt.output))
        if not tasks:
            prio = self.cfg["planner"].get("priority_items") or [".300 BLK TTV"]
            tasks = [("workbench", prio[0])]
        return tasks

    def _window_decision(self, item: str) -> tuple[str, int | None]:
        """判断某产物当前是否处在"每日最佳开工窗口"内.

        Returns: ("ok"|"defer"|"no_data", 距下一个窗口的小时数)
        仅当 automation.respect_daily_windows = "enforce" 时才可能返回 defer；
        默认 "advise" 只提示不拦截。
        """
        mode = str(self.cfg["automation"].get("respect_daily_windows", "advise")).lower()
        if mode != "enforce":
            return "ok", None
        try:
            data = ((getattr(self.plan, "windows", {}) or {}).get(item) or {}).get("data") if self.plan else None
        except Exception:  # noqa: BLE001
            return "ok", None
        if not data or not data.get("available"):
            return "no_data", None
        hours = sorted({int(x["craft_hour"]) for x in (data.get("best_schedule") or [])})
        if not hours:
            return "no_data", None
        now_h = time.localtime().tm_hour
        if now_h in hours:
            return "ok", 0
        for d in range(1, 25):
            if (now_h + d) % 24 in hours:
                return "defer", d
        return "ok", None

    def _next_sleep(self, seconds: float) -> bool:
        """分段睡眠，期间响应停止；返回 False 表示已停止."""
        end = time.time() + seconds
        while time.time() < end:
            if self._stop.is_set() or hotkey_down(self.cfg["automation"]["stop_hotkey"]):
                return False
            time.sleep(0.25)
        return True

    def _run(self) -> None:
        cfg = self.cfg
        dry = cfg["automation"]["dry_run"]
        self._emit(f"自动化启动（{'干跑' if dry else '实跑'}）", "info")
        try:
            session = GameSession(cfg, dry_run=dry, log_cb=self.log_cb)
            self._session = session
            if not session.ensure_window():
                self._emit("未找到游戏窗口《三角洲行动》，请先打开游戏并保持窗口化", "error")
                return
            win = session.win
            assert win is not None
            self._emit(f"游戏窗口: {win.title!r} 客户区 {win.client_size()}", "info")
            if not win.foreground():
                self._emit("切换到游戏窗口", "info")
                win.foreground()
                time.sleep(0.6)

            flows = GameFlows(session)
            self._flows = flows
            tasks = self._task_queue()
            self._emit(f"本轮任务 {len(tasks)} 个: " + ", ".join(f"{f}:{i}" for f, i in tasks), "info")
            # 每日买卖窗口提示（只提示，不擅自等待数小时）
            try:
                for name, wd in (getattr(self.plan, "windows", {}) or {}).items():
                    data = (wd or {}).get("data") if isinstance(wd, dict) else None
                    if not data or not data.get("available"):
                        continue
                    sch = (data.get("best_schedule") or [None])[0]
                    if sch:
                        self._emit(f"每日窗口提示：{name} 建议 {sch['craft_hour']:02d}:00 开工、"
                                   f"{sch['sell_hour']:02d}:00 上架（预期单件利润 {sch['profit']:,}）", "info")
            except Exception:  # noqa: BLE001
                pass

            while not self._stop.is_set() and not hotkey_down(cfg["automation"]["stop_hotkey"]):
                try:
                    scr = flows.screen(force=True)
                    self._emit(f"当前界面: {scr}", "debug")
                    if scr == "unknown":
                        self._on_unknown(flows)
                        continue
                    # 弹窗优先处理
                    if flows.popup():
                        flows.dismiss_any_popup()
                        continue
                    # 设施详情中转页（OCR 分类可能与总览混淆，先显式判断）
                    if flows.is_facility_detail():
                        flows.esc()
                        continue
                    # 交易行（可选钩子；safety.allow_market_buy/sell 默认全 false，
                    # 关闭时函数立刻返回，不改变原有主循环行为）
                    self._maybe_trade(flows)
                    # 出售计划（sell_plan）：daily_window / price_threshold 两类规则
                    self._maybe_sell(flows)
                    # 交易收益领取：路过交易行时每日一次（日期状态文件防重复；dry_run 下只识别）
                    if scr == "market":
                        self._daily_income_claim(flows)
                    # 收尾：制造页/部门/交易行先退回
                    if scr in ("production", "facility_detail"):
                        flows.esc()
                        continue
                    if scr in ("department", "market", "warehouse"):
                        flows.esc()
                        continue
                    # 领取已完成产物
                    if scr == "specops_home":
                        n = flows.claim_all()
                        if n:
                            self._emit(f"领取完成 {n} 次", "info")
                        if not tasks:
                            break
                    # 按队列依次开工（若开启 enforce，非窗口时间的产物延后）
                    for fac, item in list(tasks):
                        if self._stop.is_set():
                            break
                        decision, wait_h = self._window_decision(item)
                        if decision == "defer":
                            self._emit(f"{item} 不在每日最佳开工窗口内，延后约 {wait_h} 小时（"
                                       f"可改 automation.respect_daily_windows=advise 关闭）", "info")
                            tasks.remove((fac, item))
                            continue
                        if not flows.ensure_specops_home():
                            self._on_failure(flows, "无法回到特勤处总览")
                            break
                        self._emit(f"尝试制造 {A.FACILITY_NAMES.get(fac, fac)} / {item}", "info")
                        res = flows.craft_one(
                            fac, item,
                            allow_buy=cfg["automation"].get("auto_buy_materials", False),
                            max_material_cost=int(cfg["safety"].get("max_spend_per_hour", 0) or 0),
                        )
                        self._emit(f"制造结果: {res}", "info" if res in ("started", "already") else "warning")
                        if res in ("started", "already"):
                            tasks.remove((fac, item))
                        elif res in ("need_materials", "recipe_missing"):
                            # 材料不足 / 该设施没有该配方：跳过该任务，等人工处理/下次行情刷新
                            tasks.remove((fac, item))
                        else:
                            self._on_failure(flows, f"制造失败 {fac}/{item}")
                    self._fail_count = 0
                    if not tasks:
                        self._emit("计划内任务已全部提交，进入待机（每 10 分钟检查一次领取）", "info")
                        if not self._next_sleep(float(cfg["automation"].get("idle_sleep_seconds", 600))):
                            break
                        # 待机结束后重建任务队列（下一轮再提交）
                        tasks = self._task_queue()
                except Exception:  # noqa: BLE001
                    self._on_failure(flows, "循环异常:\n" + traceback.format_exc(limit=3))
                if not self._next_sleep(8.0):
                    break
            self._emit("自动化已停止", "info")
        except Exception:  # noqa: BLE001
            self._emit("自动化异常退出:\n" + traceback.format_exc(limit=5), "error")
        finally:
            self._stop.set()
            if self._session:
                self._session.stopped.set()

    # ---------------------------------------------------------------- 交易行（可选）
    def _maybe_trade(self, flows: GameFlows) -> None:
        """可选的交易行钩子：**默认不动作**.

        仅当 ``cfg.safety.allow_market_buy/sell`` 为 true、且计划/配置里确实有
        待买/待卖清单时才调用 ``flows.market_buy`` / ``flows.market_sell``；
        关闭时立即返回，不改变原有主循环行为。所有购买都带 ``max_unit_price`` /
        ``max_total`` 安全阀，任何非成功结果立即停手（避免连续误操作）。
        """
        safety = self.cfg.get("safety", {}) or {}
        auto = self.cfg.get("automation", {}) or {}
        allow_buy = bool(safety.get("allow_market_buy", False))
        allow_sell = bool(safety.get("allow_market_sell", False))
        if not allow_buy and not allow_sell:
            return
        if self.plan is None or self._trade_done:
            return
        buy_list = list(getattr(self.plan, "buy_list", []) or [])
        sell_items: list = list(auto.get("trade_sell_items") or [])
        sell_items += list(getattr(self.plan, "sell_list", []) or [])
        if not buy_list and not sell_items:
            return
        self._trade_done = True
        try:
            # 卖前常驻动作：先进仓库触发自动整理，让物品落到稳定位置（只在有卖单时）
            if allow_sell and sell_items:
                if bool(auto.get("warehouse_sort_before_sell", True)):
                    flows.visit_warehouse_sort()
            if not flows.open_market():
                self._emit("交易行：无法进入交易行，本轮跳过", "warning")
                return
            if allow_buy and buy_list:
                limit = int(auto.get("trade_buy_limit", 3) or 3)
                max_spend = int(safety.get("max_spend_per_hour", 0) or 0)
                for need in buy_list[:limit]:
                    if self._stop.is_set():
                        break
                    name = str(getattr(need, "name", ""))
                    qty = max(1, int(getattr(need, "qty", 1) or 1))
                    unit_cap = int(getattr(need, "max_unit_price", 0) or 0)
                    res = flows.market_buy(name, qty, max_unit_price=unit_cap,
                                           max_total=max_spend, allow=True)
                    self._emit(f"交易行购买 {name} x{qty}: {res}",
                               "info" if res == "bought" else "warning")
                    if res != "bought":
                        break          # 失败/超预算立即停手
            if allow_sell and sell_items:
                for item in sell_items:
                    if self._stop.is_set():
                        break
                    if isinstance(item, str):
                        name, qty, price, minp = item, 1, 0, 0
                    else:
                        name = str(item.get("name", ""))
                        qty = max(1, int(item.get("qty", 1) or 1))
                        price = int(item.get("unit_price", 0) or 0)
                        minp = int(item.get("min_unit_price", 0) or 0)
                    res = flows.market_sell(name, qty, price, min_unit_price=minp, allow=True)
                    self._emit(f"交易行出售 {name} x{qty}: {res}",
                               "info" if res == "listed" else "warning")
                    if res not in ("listed", "disabled"):
                        break
            flows.ensure_lobby()
        except Exception as exc:  # noqa: BLE001
            self._emit(f"交易行钩子异常: {exc}", "warning")

    # ---------------------------------------------------------------- 出售计划
    def _sell_hours_map(self) -> dict:
        """逐小时价：优先用计划里已算好的 72h 窗口，缺的标的实时补拉.

        为什么要补拉：``plan.windows`` 只有在计划生成时把标的写进
        ``daily_window_targets`` 且找到配方才会有数据；计划文件可能是几小时前的，
        而卖价窗口每天在变。缺数据又直接按「当日一次」卖，等于没在窗口卖。
        这里对缺失标的直接调 zxfps 72h 分时（只取成品价，不涉及材料成本），
        结果缓存 ``sell_plan.hours_cache_minutes``（默认 30 分钟），不重复触网。
        """
        out: dict = {}
        from . import sellplan

        for name, wd in (getattr(self.plan, "windows", {}) or {}).items():
            data = (wd or {}).get("data") if isinstance(wd, dict) else None
            if data and data.get("hours"):
                out[name] = data["hours"]

        targets = [t.name for t in sellplan.load_targets(self.cfg)] if self.cfg else []
        missing = [n for n in targets if n not in out]
        if not missing:
            return out
        try:
            from . import windows as win_mod
            from .market import zxfps_client as zx
            client = zx.get_client()
        except Exception as exc:  # noqa: BLE001
            self._emit(f"出售：窗口数据补拉不可用（{type(exc).__name__}），"
                       f"缺窗口的标的按当日一次处理", "warning")
            return out
        ttl = float((self.cfg.get("sell_plan") or {}).get("hours_cache_minutes") or 30) * 60
        now = time.time()
        for name in missing:
            cached = self._hours_cache.get(name)
            if cached and (now - cached[0]) < ttl and cached[1]:
                out[name] = cached[1]
                continue
            try:
                item_id = int(client.find_item(name)["id"])
            except Exception:  # noqa: BLE001
                continue
            prof, samples = win_mod.hourly_profile(client, item_id)
            if samples:
                self._hours_cache[name] = (now, prof)
                out[name] = prof
                self._emit(f"出售：{name} 逐小时价已补拉（{samples} 个样本）", "info")
        return out

    def _sell_quotes(self, names: list[str]) -> dict:
        """出售决策用的现价：zxfps 实时价优先，失败退回计划快照."""
        from .models import ItemQuote

        quotes: dict = dict(getattr(self.plan, "quotes", None) or {})
        try:
            from .market import zxfps_client as zx
            client = zx.get_client()
        except Exception as exc:  # noqa: BLE001
            self._emit(f"出售：行情客户端不可用（用计划快照价）：{exc}", "warning")
            return quotes
        for n in names:
            try:
                d = client.fetch_item_price(n)
                price = int(d.get("price") or 0)
                if price > 0:
                    quotes[n] = ItemQuote(name=n, price=price, source="zxfps")
                else:
                    self._emit(f"出售：{n} zxfps 无有效价格（tradable={d.get('tradable')}）",
                               "warning")
            except Exception as exc:  # noqa: BLE001
                self._emit(f"出售：取价失败 {n}：{type(exc).__name__}: {exc}", "warning")
        return quotes

    def _maybe_sell(self, flows: GameFlows) -> None:
        """按 sell_plan 规则决定是否上架；不做任何提交前先过提交闸门（flows 内部）."""
        from . import sellplan

        if not sellplan.enabled(self.cfg):
            return
        safety = self.cfg.get("safety") or {}
        if not bool(safety.get("allow_market_sell", False)):
            return
        now = time.time()
        gap = float((self.cfg.get("sell_plan") or {}).get("refresh_seconds") or 600)
        if now - self._last_sell_check < gap:
            return
        self._last_sell_check = now

        targets = sellplan.load_targets(self.cfg)
        if not targets:
            return
        state = sellplan.load_state()
        quotes = self._sell_quotes([t.name for t in targets])
        decisions = sellplan.plan_sells(
            self.cfg, quotes, hours_map=self._sell_hours_map(), state=state, now=now)
        if not decisions:
            return
        self._emit(f"出售检查：{sellplan.summary(decisions)}", "info")

        for d in decisions:
            if self._stop.is_set():
                break
            if d.action == "wait":
                sellplan.mark_checked(state, d.name, price=d.data.get("quote_price"),
                                      note=d.reason)
                continue
            if d.action != "sell":
                continue
            self._emit(f"出售执行：{d.name} → {d.reason}，挂单价 {d.unit_price:,}", "info")
            res = None
            # 提交授权：automation 主循环不在 ServiceAdapter 里，没有受控操作上下文，
            # 直接调 flows 的非只读动作会被守卫判为旁路。这里把「一条上架」显式包成
            # 一个已授权动作，提交点仍然登记在 S02 站点（预算/次数/模式照旧受控）。
            from .submit_guard import authorized_action
            minp = int(getattr(next((t for t in targets if t.name == d.name), None),
                               "min_unit_price", 0) or 0)
            try:
                with authorized_action("sell", "market_sell", f"sell:{d.name}"):
                    res = flows.market_sell(d.name, d.qty, d.unit_price,
                                            min_unit_price=minp, allow=True)
            except Exception as exc:  # noqa: BLE001
                self._emit(f"上架异常：{d.name} → {type(exc).__name__}: {exc}", "error")
                res = "failed"
            info = dict(getattr(flows, "_last_sell", {}) or {})
            ok = res == "listed"
            sellplan.mark_sold(
                state, d.name, qty=int(info.get("qty") or d.qty or 0),
                unit_price=int(info.get("price") or d.unit_price), ok=ok, note=res)
            if ok:
                sellplan.clear_no_stock(state, d.name)
                sellplan.mark_checked(state, d.name, price=d.data.get("quote_price"))
                self._emit(f"上架完成：{d.name} x{info.get('qty')} @ "
                           f"{int(info.get('price') or d.unit_price):,}", "info")
            elif res == "not_found":
                # 仓库没有该物品：记负缓存，冷却期后重查，别每轮都白跑一趟交易行
                ttl = int((self.cfg.get("sell_plan") or {}).get("no_stock_ttl_minutes") or 30)
                sellplan.mark_no_stock(state, d.name, now=now, ttl_minutes=ttl)
                self._emit(f"上架跳过：{d.name} 仓库暂无（{ttl} 分钟后重查）", "info")
            else:
                self._emit(f"上架失败：{d.name} → {res}（本轮停手，不改价不重试）", "warning")
                break

        sellplan.save_state(state)

    # ---------------------------------------------------------------- 交易收益每日领取
    def _daily_income_claim(self, flows: GameFlows) -> None:
        """路过交易行时，每日检查并领取一次成交收益。

        * 配置开关 ``automation.claim_income_daily``（默认 true）；关闭时立即返回；
        * 日期状态文件 ``data/market_income_claim.json`` 记录上次领取日期，
          同一天只执行一次（跨天自动重置）；
        * 真正的点击由 ``flows.claim_market_income`` 完成，dry_run 下只识别不点击；
        * 任何异常都只记日志，绝不影响制造主循环。
        """
        auto = self.cfg.get("automation", {}) or {}
        if not bool(auto.get("claim_income_daily", True)):
            return
        today = time.strftime("%Y-%m-%d")
        state_path = config_mod.DATA / "market_income_claim.json"
        try:
            state = {}
            if state_path.exists():
                import json
                state = json.loads(state_path.read_text(encoding="utf-8") or "{}")
            if state.get("last_claim_date") == today:
                return
            res = flows.claim_market_income()
            self._last_income_claim = res  # 暴露给实验/诊断读取本次结果
            if res == "claimed":
                state["last_claim_date"] = today
                state["last_claim_at"] = datetime.now().isoformat(timespec="seconds")
                state_path.parent.mkdir(parents=True, exist_ok=True)
                import json
                state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
                self._emit("交易收益：已点击领取（每日一次）", "info")
            elif res == "none":
                self._emit("交易收益：暂无可领取", "debug")
        except Exception as exc:  # noqa: BLE001
            self._emit(f"交易收益领取异常（不影响主循环）: {exc!r}", "warning")

    # ---------------------------------------------------------------- 异常
    def _on_unknown(self, flows: GameFlows) -> None:
        self._fail_count += 1
        flows.dump("unknown_screen")
        self._emit(f"无法识别当前界面（第 {self._fail_count} 次），已保存截图与 OCR。"
                   "若 cfg.safety.pause_on_unknown_screen=true 则暂停。", "warning")
        if self.cfg["safety"].get("pause_on_unknown_screen", True) and self._fail_count >= 3:
            self._emit("连续 3 次无法识别界面，自动停止以免误操作", "error")
            self._stop.set()
        else:
            self._next_sleep(3.0)

    def _on_failure(self, flows: GameFlows, msg: str) -> None:
        self._fail_count += 1
        self._last_error = msg
        self._emit(msg, "error")
        try:
            flows.dump("failure")
        except Exception:  # noqa: BLE001
            pass
        max_fail = int(self.cfg["automation"].get("max_consecutive_failures", 3))
        if self._fail_count >= max_fail:
            self._emit(f"连续失败 {self._fail_count} 次，自动停止（可在设置里调大上限）", "error")
            self._stop.set()
        else:
            self._next_sleep(2.5)
