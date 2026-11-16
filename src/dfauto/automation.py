"""自动化运行器：把「生产计划」翻译成游戏内动作序列，带风控与失败保护."""
from __future__ import annotations

import logging
import threading
import time
import traceback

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
