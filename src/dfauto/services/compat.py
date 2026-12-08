"""兼容适配层：把 legacy driver（flows / sellflow）包装成服务 backend.

阶段 4 的迁移策略（ADR-0013）：
* **不删除**旧实现：``flows.GameFlows.market_buy/market_sell/craft_one/
  buy_department_item``、``sellflow.SellFlow.batch_sell/submit_listing``、
  ``tools/sell_*.py`` 全部保留，旧入口可继续工作；
* 服务层是唯一的**生产编排**：业务决策、成功判据、提交闸门都在 services 内；
  旧实现降级为“底层原语 driver”，只在本模块被适配调用；
* 旧入口与新服务并存一个版本，配置开关为 ``automation.dry_run`` 与
  ``safety.allow_market_*``；阶段 5 监督层接入后再评估停用旧入口；
* 本模块是唯一允许 import legacy 模块的文件；其他 services 文件只依赖
  ``base`` 与注入的 backend（由测试静态检查保证）。

注意：本模块的方法都是“动作原语”的转接，不在本模块做提交；提交只发生在
``SubmitGate.perform`` 内。真实游戏运行本阶段不做（D 类测试未授权）。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from . import get_service
from .base import ServiceContext

_FAC_ALIAS = {"技术中心": "tech", "技术": "tech", "tech": "tech",
              "工作台": "workbench", "workbench": "workbench",
              "制药台": "pharmacy", "pharmacy": "pharmacy",
              "防具台": "armory", "装甲台": "armory", "armory": "armory"}


def _norm_fac(value: Any) -> str:
    s = str(value or "").strip()
    return _FAC_ALIAS.get(s.lower(), _FAC_ALIAS.get(s, s.lower()))


def _item_key(value: Any) -> str:
    """品名归一：去空白/括号/「全新」后缀，用于「设施在做这件东西吗」比对."""
    s = str(value or "")
    for junk in ("（全新）", "(全新)", "全新", "（", "）", "(", ")"):
        s = s.replace(junk, "")
    return "".join(s.split()).lower()


# 旧入口清单（供验收/文档一致性检查；role: canonical / legacy_driver / tool）
LEGACY_ENTRYPOINTS: dict[str, list[dict[str, str]]] = {
    "buy": [
        {"module": "dfauto.flows", "symbol": "GameFlows.market_buy",
         "role": "legacy_driver", "canonical": "services.buy.BuyService"},
        {"module": "tools.buy_coolant", "symbol": "main",
         "role": "tool", "canonical": "services.buy.BuyService"},
    ],
    "sell": [
        {"module": "dfauto.flows", "symbol": "GameFlows.market_sell",
         "role": "legacy_driver", "canonical": "services.sell.SellService"},
        {"module": "dfauto.sellflow", "symbol": "SellFlow.batch_sell",
         "role": "legacy_driver", "canonical": "services.sell.SellService"},
        {"module": "dfauto.sellflow", "symbol": "SellFlow.submit_listing",
         "role": "legacy_driver", "canonical": "services.sell.SellService"},
        {"module": "tools.sell_ttv", "symbol": "main", "role": "tool",
         "canonical": "services.sell.SellService"},
    ],
    "craft": [
        {"module": "dfauto.flows", "symbol": "GameFlows.craft_one",
         "role": "legacy_driver", "canonical": "services.craft.CraftService"},
        {"module": "dfauto.flows", "symbol": "GameFlows.claim_from_production",
         "role": "legacy_driver", "canonical": "services.craft.CraftService"},
        {"module": "tools.craft_cycle", "symbol": "main", "role": "tool",
         "canonical": "services.craft.CraftService"},
    ],
    "exchange": [
        {"module": "dfauto.flows", "symbol": "GameFlows.buy_department_item",
         "role": "legacy_driver", "canonical": "services.exchange.ExchangeService"},
    ],
}


# --------------------------------------------------------------------- 交易行购买
class GameFlowsBuyBackend:
    """购买 backend：复用 ``GameFlows`` 的读价/点按/弹窗原语。"""

    def __init__(self, flows: Any) -> None:
        self.flows = flows
        self._cell: dict | None = None
        self._unit_price: int | None = None
        self._expected_total: int | None = None
        self._baseline: list[dict] = []

    def find_item(self, name: str) -> dict:
        f = self.flows
        if not f._market_ensure("buy"):
            self._log(f"买入 {name}：交易行打不开（nav_fail）", "warning")
            return {"found": False, "reason": "nav_fail"}
        # 先把「购买记录」当前状态记成基线：记录里的数量是同物品累计值，
        # 只有前后增量才能证明「这一单真的成交了」。
        self._baseline = f._market_records_snapshot()
        hit = f.market_find_item(name, tab="buy")
        if hit is None:
            f.dump(f"market_buy_not_found_{name}")
            self._log(f"买入 {name}：搜索无结果（not_found），本笔跳过", "warning")
            return {"found": False, "reason": "not_found"}
        nx, ny = f.s._frame.ncenter(hit)
        self._cell = {"x": nx, "y": ny}
        self._log(f"买入 {name}：命中「{hit.text}」@({nx:.2f},{ny:.2f})", "debug")
        return {"found": True, "cell": self._cell}

    def _log(self, msg: str, level: str = "info") -> None:
        """把 backend 内的判断打进主日志。

        2026-11-25 20:26 实跑：买入 3 笔全部静默 blocked（无日志、无截图），
        只能靠「T0 基线出现过、T1 核验没出现」反推卡在 quote→unreadable。
        这里补上可见性，不改变任何判定。
        """
        try:
            self.flows.log(msg, level)
        except Exception:  # noqa: BLE001 - 日志失败不影响业务
            pass

    def quote(self) -> dict:
        f = self.flows
        if self._cell is None:
            self._log("买入报价：没有命中坐标（no_cell）", "warning")
            return {"unit_price": None, "reason": "no_cell"}
        f.s.click_norm(self._cell["x"], self._cell["y"], tag="market_item")
        time.sleep(0.9)
        price = f._market_unit_price()
        if price is None:
            self._unit_price = None
            # 读不到单价就不提交（宁可不买），但必须留现场：此前是静默 blocked。
            try:
                f.dump("market_buy_price_unreadable")
            except Exception:  # noqa: BLE001
                pass
            self._log("买入报价：点开商品后读不到单价（unreadable），本笔不提交", "warning")
            return {"unit_price": None, "reason": "unreadable"}
        self._unit_price = int(price)
        return {"unit_price": int(price)}

    def prepare_order(self, qty: int) -> dict:
        """准备订单：调数量 + 读买条总价，**绝不点「购买」**.

        实机（2026-11-18 实测）：该账号已开启「跳过购买确认」，点右下绿色购买条
        立即成交、没有二次确认弹窗。所以金额/数量的核对必须发生在点击之前，
        真正扣币的那一步放在 ``submit()``，只由 ``SubmitGate`` 授权后调用。
        """
        f = self.flows
        qty = max(1, int(qty))
        got_qty = f._market_set_qty(qty)
        expect = (self._unit_price or 0) * qty
        # 传 expected：默认读数区在部分布局只框到数字右半截，允许宽区复核
        # （只有恰好等于预期才采信，判据不放松）。
        bar_total = f._market_bar_total(expected=expect or None)
        self._expected_total = expect or None
        # 可见性：数量/买条总价对不上是「不提交」的常见原因，必须能看到。
        if got_qty is not None and int(got_qty) != qty:
            self._log(f"买入准备：数量调整失败（要 {qty} 实际 {got_qty}），不提交", "warning")
        elif bar_total is not None and expect and bar_total != expect:
            self._log(f"买入准备：买条总价 {bar_total} ≠ 预期 {expect}，不提交", "warning")
        else:
            self._log(f"买入准备：单价 {self._unit_price} × {qty} = {expect}，"
                      f"买条读数 {bar_total}，等待提交闸门", "debug")
        return {"pending_submit": True, "skip_confirm": True,
                "qty_read": got_qty, "bar_total": bar_total,
                "expected_total": expect or None, "unit_price": self._unit_price}

    def cancel(self) -> None:
        # 跳过确认的账号点「购买」就已经成交，没有弹窗可关；
        # 此时乱点「取消/关闭」只会误触。仅在确认弹窗确实存在时清理。
        try:
            if self.flows._market_dialog_open():
                self.flows._market_cancel_confirm()
        except Exception:  # noqa: BLE001 - 清理失败不改变主结果
            pass

    def submit(self) -> None:
        f = self.flows
        mode = f._market_commit_buy(expected_total=self._expected_total)
        if mode == "aborted_total_mismatch":
            raise RuntimeError("确认弹窗总价与预期不一致，已取消（未成交）")

    def verify_bought(self, name: str, qty: int) -> str:
        # 2026-11-28 用户口径：**不再逐项查「交易记录 → 购买记录」**。
        # 那页是累计流水（只能证明"这个物品累计变多了"，证明不了"这一单成了"）、
        # 一屏只显示 5 行、9 项要找齐必须翻页，是全流程最贵的识别负担；
        # 而且价格栏 OCR 一抖（7,287 读成 7,267）或滑价超过容差，就会把真实成交
        # 判成"没买到"，下一轮重排再买一次 —— 弯刀连买 3 次就是这么来的。
        #
        # 现在改成：提交后**默认视为成功**，真实校验交给"使用处持有量"
        # （批次状态机 batch_fsm：买完看配方页够不够，不够才补买，最多 3 次对账）。
        # 想退回旧行为：config 里 loop.batch_fsm.verify_buy_records = true。
        try:
            from ..batch_fsm import cfg_of
            verify_records = cfg_of(getattr(self.flows, "cfg", None))["verify_buy_records"]
        except Exception:  # noqa: BLE001 - 配置读不到按新口径（不查记录页）
            verify_records = False
        if not verify_records:
            self._log(f"买入 {name}×{qty}：已提交，按新口径不查购买记录"
                      f"（成败交给使用处对账）", "debug")
            return "ok"
        # 实机不弹「购买成功」，旧判据是「交易记录 → 购买记录」里该物品的累计
        # 数量比提交前增加了（记录数量是累计值，不是本单数量）。
        # 核验不到返回 unknown（不猜测成功、也绝不重试下单）。
        try:
            if self.flows._market_verify_buy_in_records(
                    name, qty=qty, unit_price=self._unit_price,
                    baseline=self._baseline):
                return "ok"
        except Exception:  # noqa: BLE001 - 核验异常按 unknown 处理
            pass
        return "unknown"


# --------------------------------------------------------------------- 批量出售
class SellFlowBackend:
    """出售 backend：复用 ``SellFlow`` 的网格/表单原语。"""

    def __init__(self, flow: Any, templates_dir: str | Path | None = None) -> None:
        self.flow = flow
        if templates_dir is None:
            from ..sellflow import ROOT  # 延迟 import，保持 services 包导入轻量
            templates_dir = ROOT / "data" / "templates"
        self.templates_dir = Path(templates_dir)

    def _template(self, item: str) -> Path | None:
        tpl_sell = self.templates_dir / f"{item}_sell.png"
        if tpl_sell.exists():
            return tpl_sell
        tpl = self.templates_dir / f"{item}.png"
        return tpl if tpl.exists() else None

    def find_item(self, item: str) -> dict | None:
        tpl = self._template(item)
        if tpl is None:
            return {"reason": "template_missing"}
        img = self.flow.io.shot()
        if tpl.name.endswith("_sell.png"):
            hits = self.flow.identify_cells(img, tpl, threshold=0.80)
        else:
            hits = self.flow.match_icon(img, tpl)
        if not hits:
            return {"reason": "not_found"}
        return dict(hits[0])

    def probe(self, cell: dict, undercut: bool = True) -> dict:
        return self.flow.batch_probe(cell, undercut=undercut)

    def submit(self, cell: dict, unit_price: int, qty: int) -> None:
        # submit_listing 内部会复核表单仍在，再点唯一提交按钮 LIST_BTN
        self.flow.submit_listing(price=unit_price, qty=qty, confirm=True)

    def verify_listed(self, item: str, qty: int) -> str:
        # SellFlow 没有“上架成功”OCR 原语；显式 unknown，绝不猜测成功
        return "unknown"

    def close_form(self) -> None:
        self.flow.close_form()


# --------------------------------------------------------------------- 制造
class GameFlowsCraftBackend:
    """制造 backend：复用 ``GameFlows`` 的设施/配方/主按钮原语。"""

    def __init__(self, flows: Any) -> None:
        self.flows = flows
        self._facility = ""

    def open_facility(self, facility: str) -> bool:
        self._facility = str(facility or "")
        return bool(self.flows.open_facility(facility))

    def read_state(self) -> dict:
        f = self.flows
        kind, _ = f.action_kind()
        # 生产页未选配方时主按钮 OCR 可能为 unknown；此时页面仍是生产页，
        # 应按 idle 继续「选配方」，不能直接判 UNKNOWN 卡死（真实链路实测）。
        if kind == "unknown":
            try:
                if f.s.classify() == "production":
                    kind = "idle"
            except Exception:  # noqa: BLE001
                pass
        mapping = {"abort": "crafting", "claim": "claimable",
                   "replenish": "idle", "craft": "idle", "fixed": "idle",
                   "idle": "idle"}
        return {"state": mapping.get(kind, "unknown"), "kind": kind,
                "timer": f._read_timer()}

    def select_recipe(self, item: str) -> bool:
        return bool(self.flows.select_recipe(item))

    def prepare(self) -> dict:
        f = self.flows
        kind, _ = f.action_kind()
        # 2026-11-23 事故：**空闲**制造页右下角那串「08:00:00」是配方耗时，不是倒计时。
        # 以前无条件把它读成 pre_timer，提交后倒计时变成 07:59:5x，两者只差几秒，
        # 于是被 verify_started 判成「本来就在制造（already）」→ 真开工却记 failed。
        # 只有主按钮是「中止」（kind=abort，设施确实在制）时读到的才是真倒计时。
        timer = f._read_timer() if kind == "abort" else None
        return {"kind": kind, "timer": timer}

    def submit_craft(self) -> Any:
        return self.flows.click_action(expect="craft")

    def verify_started(self, pre_timer: Any, item: str = "") -> str:
        f = self.flows
        started = bool(f._verify_started())
        if not started:
            # 2026-11-20 实跑：.300 BLK TTV 提交后判 failed，但设施确实进入制造中
            # （同轮后续 TAC-TX 报「设施正在制造中」证实）。制造页提交后有一段
            # 转场，3.5s 内既没匹配到「中止/收货」按钮也没读到倒计时，属假失败。
            # 这里再复核两轮 + 用设施状态兜底，宁可多等几秒也不误判（误判会让
            # 队列以为没开工而重复下单）。
            for _ in range(2):
                time.sleep(1.5)
                started = bool(f._verify_started(timeout=3.0))
                if started:
                    break
            if not started:
                try:
                    state = self.read_state()
                    if str((state or {}).get("state") or "") == "crafting":
                        started = True
                except Exception:  # noqa: BLE001
                    pass
            if not started:
                # 长工时配方（防具台 8h 件）转场更慢，再等一轮并用设施状态复核。
                time.sleep(6.0)
                started = bool(f._verify_started(timeout=4.0))
                if not started:
                    try:
                        started = str((self.read_state() or {}).get("state") or "") in (
                            "crafting", "claimable")
                    except Exception:  # noqa: BLE001
                        started = False
            if not started:
                # 最后一道兜底：回特勤处总览看槽位。8h 长工时（防具台）提交后
                # 生产页转场更久，OCR 常常在页面还没稳定时判失败；总览卡片
                # 只要显示「设施 制造中 + 这件物品」，就是真的开工了。
                # 2026-11-22 14:5x 实跑：精英防弹背心被判 failed（submitted=True），
                # 复核总览确为 armory working 07:54:32 —— 假失败。
                evidence = self._slot_shows_working(item)
                if evidence:
                    self._slot_evidence = evidence
                    started = True
        post = f._read_timer()
        if started:
            # 走到这里说明「中止/收货」按钮或倒计时已经出现，就是本次点起来的。
            # 以前这里还有一条「post 与 pre 相差 <5s 视为本来就在制造，返回 already」，
            # 但服务在提交前已经拦截了 kind=abort（设施在制）的情况，pre_timer 只能是
            # None 或配方耗时，这条判定只可能造成假失败——2026-11-23 因此把
            # .300 BLK TTV、精英防弹背心两批真开工记成了 failed。已删除。
            try:
                f.log(f"制造已确认开始（提交后计时 {post}）", "debug")
            except Exception:  # noqa: BLE001 - 日志失败不影响结论
                pass
            return "ok"
        return "failed"

    def slot_evidence(self) -> str:
        """最近一次 verify_started 用槽位兜底判定成功时的证据文本（无则空）."""
        return str(getattr(self, "_slot_evidence", "") or "")

    def _slot_shows_working(self, item: str) -> str:
        """特勤处总览：目标设施正在做目标物品 → 返回证据文本，否则空串."""
        f = self.flows
        if not item or not hasattr(f, "scan_home_slots"):
            return ""
        try:
            slots = f.scan_home_slots() or []
        except Exception:  # noqa: BLE001
            return ""
        want = _norm_fac(self._facility)
        key = _item_key(item)
        for st in slots:
            if str(getattr(st, "state", "")) != "working":
                continue
            if want and _norm_fac(getattr(st, "facility", "")) != want:
                continue
            txt = _item_key(getattr(st, "text", ""))
            if key and (key in txt or (txt and txt[:4] in key)):
                return f"{getattr(st, 'facility', '')} working {txt[:24]}"
        return ""

    def claim(self) -> bool:
        return bool(self.flows.claim_from_production())

    def close(self) -> None:
        try:
            self.flows.esc()
        except Exception:  # noqa: BLE001
            pass


# --------------------------------------------------------------------- 部门兑换
class GameFlowsExchangeBackend:
    """兑换 backend：复用 ``GameFlows`` 的部门导航/卡片/价格原语。"""

    def __init__(self, flows: Any) -> None:
        self.flows = flows
        self._hit: Any = None
        # 提交前的「持有」数字，供 verify_received 对比（见该方法注释）
        self._holds_before: tuple[int, ...] = ()
        # 提交前读到的按钮种类（exchange / one_click_fill），用于「按钮翻面」判据
        self._label_before: str = ""
        self._dumped_unreadable: bool = False

    def open_department(self, department: str) -> bool:
        return bool(self.flows.open_department(department))

    def find_item(self, name: str) -> dict:
        hit = self.flows.find_department_item(name)
        if hit is None:
            return {"found": False, "reason": "not_found"}
        self._hit = hit
        return {"found": True}

    def read_price(self) -> dict:
        f = self.flows
        if self._hit is None:
            return {"unit_price": None, "reason": "no_item"}
        fr = f.s._frame
        nx, ny = fr.ncenter(self._hit)
        f.s.click_norm(nx, ny, tag="dept_item")
        time.sleep(0.9)
        det = f.A.ANCHORS["department"]["rois"]["detail"]
        plines = f.s.read(force=True,
                          roi=(det[0], det[1], det[2] + 0.06, det[3] + 0.15),
                          scale=1.4)
        from ..ocr import parse_int
        price = None
        for ln in plines:
            v = parse_int(ln.text)
            if v and v > 100 and (price is None or v > price):
                price = v
        if price is None:
            return {"unit_price": None, "reason": "unreadable"}
        return {"unit_price": int(price)}

    def _unreadable_dump(self) -> None:
        """按钮区连读三次都空 → 存一张现场图 + 一行日志（每次进程只存一次）."""
        f = self.flows
        if getattr(self, "_dumped_unreadable", False):
            return
        self._dumped_unreadable = True
        try:
            f.log("兑换按钮区三读全空（详情没打开/画面未刷出），已存现场；"
                  "本轮按不可读处理，不点击", "warning")
        except Exception:  # noqa: BLE001
            pass
        try:
            f.dump("dept_action_unreadable")
        except Exception as exc:  # noqa: BLE001
            try:
                f.log(f"存现场失败：{exc!r}", "debug")
            except Exception:  # noqa: BLE001
                pass

    def read_action(self, focus: bool = True) -> dict:
        """读部门详情底部按钮文字，判断兑换材料是否足够（以物换物专用）。

        游戏自己算好的信号，比 OCR 猜币价可靠：
        * 材料够 → 按钮显示「兑换」，可以提交；
        * 材料不足 → 按钮显示「一键补齐」，此时**绝不能点**
          （点了游戏会自动从交易行买料补齐，绕过我们的材料价格上限）。
        兑换后材料被消耗，按钮从「兑换」翻成「一键补齐」，可作为兑换完成的证据。

        ``focus=True``（提交前）：barter 模式跳过了 read_price，而后者原本负责
        点开物品详情，所以这里必须自己点一次 self._hit 打开详情，否则详情没开、
        按钮区读到空串。``focus=False``（提交后复核）：只读当前屏幕，不点击——
        此时可能有成功弹窗，乱点会误触。

        ROI 只框详情面板底部按钮区（锚点 buy_button=(0.845,0.855)），
        避开详情正文里「一次性兑换四个」等无关的「兑换」二字。
        """
        f = self.flows
        if self._hit is None:
            return {"action": None, "label": "", "reason": "no_item"}
        if focus and f.s._frame is not None:
            nx, ny = f.s._frame.ncenter(self._hit)
            f.s.click_norm(nx, ny, tag="dept_detail_for_action")
            # 2026-12-04 提速：0.9s 时实测**每次**都读到空串（面板还在画），
            # 于是每轮都要多走一次「重开详情 + 再识别」，白花两次 OCR（每次 1.6s）。
            # 1.5s 让首次就读到按钮，正常路径不再进重试分支。
            time.sleep(1.5)
        roi = (0.74, 0.80, 0.99, 0.92)
        lines = f.s.read(force=True, roi=roi, scale=1.8)
        raw = " | ".join(getattr(ln, "text", "") for ln in (lines or []))
        # 2026-12-04：空读时给两次补救机会，再不行就留现场。
        # 实跑取证（gui_runs/snapshot.json 的 operations 记录）：04:24 / 04:39 / 04:55
        # 三次兑换全是 raw=''——按钮区一个字符都没认出来，服务层因此返回
        # 「兑换按钮状态不可读」，循环日志却写成「已点确认但结果不明」，把人引偏。
        # 按钮区正常一定有「N 时 N 分后更新上架」+「兑换」两行，空读只可能是
        # 面板没打开或画面还没刷出来。
        for attempt in range(2):
            if raw:
                break
            if focus and attempt == 1 and f.s._frame is not None:
                # 第二次：面板可能是"点了一下又被关掉"，重新点开再读
                nx, ny = f.s._frame.ncenter(self._hit)
                f.s.click_norm(nx, ny, tag="dept_detail_retry")
            time.sleep(0.9)
            lines = f.s.read(force=True, roi=roi, scale=1.8)
            raw = " | ".join(getattr(ln, "text", "") for ln in (lines or []))
        if not raw:
            self._unreadable_dump()

        # 提交前记一份「持有」数字，提交后用它判断是否真的换成了
        if focus:
            self._holds_before = f.dept_hold_signature()
            self._label_before = ""
            if f.ocr.one(lines or [], "一键补齐"):
                self._label_before = "one_click_fill"
            elif f.ocr.one(lines or [], "兑换"):
                self._label_before = "exchange"
            f.log(f"兑换前：按钮={self._label_before or '读不出'}，"
                  f"持有={list(self._holds_before) or '读不出'}", "debug")
        if f.ocr.one(lines or [], "一键补齐"):
            return {"action": "one_click_fill", "label": "一键补齐", "raw": raw}
        if f.ocr.one(lines or [], "兑换"):
            return {"action": "exchange", "label": "兑换", "raw": raw}
        return {"action": None, "label": "", "raw": raw, "reason": "unreadable"}

    # 兑换确认弹窗的安全区（2026-12-04 实机 1600x900 标定）：
    # 弹窗标题在 y≈0.40，取消/确认按钮在 y≈0.626，确认中心 x≈0.583。
    # 只在这个框里找「确认」，避免全屏 click_text 抓到别处的同名文字。
    _DIALOG_ROI = (0.28, 0.35, 0.72, 0.72)
    _DIALOG_CONFIRM_POINT = (0.583, 0.626)

    def prepare_exchange(self) -> dict:
        f = self.flows
        # 必须以物换物的真实按钮为准：详情正文含「一次性兑换四个」等字样，
        # 全屏 click_text("兑换") 会命中说明文字而不是底部按钮，导致确认框不弹。
        # 因此优先点详情底部按钮锚点（buy_button=(0.845,0.855)）——此处在
        # read_action(focus=True) 之后必然是兑换/补齐按钮，点击才弹确认框。
        anchor = f.A.ANCHORS["department"]["points"].get("buy_button")
        if anchor:
            f.s.click_norm(*anchor, tag="dept_buy(anchor)")
        else:
            f.s.click_text("兑换", timeout=0.6)
        time.sleep(1.3)
        lines = f.s.read(force=True)
        if f.ocr.one(lines, "仓库") and f.ocr.one(lines, "不足"):
            return {"confirm_open": False, "reason": "warehouse_full"}
        # 弹窗只在安全区里认：形如「确定用以下物品兑换钛合金×4吗？」+「确认」。
        # 2026-12-04 之前是全屏认「确认」，页面上任何带这两个字的文字都会让
        # 判定为"弹窗已开"，随后 submit 又全屏点「确认」点到别处（机械工蜂那次
        # 点在 0.637 而不是按钮中心 0.583），结果是"点了确认但材料没变"。
        dlg = f.s.read(force=True, roi=self._DIALOG_ROI, scale=1.8) or []
        confirm = any("兑换" in getattr(ln, "text", "") and "吗" in getattr(ln, "text", "")
                      for ln in dlg)
        if not confirm:
            confirm = any(str(getattr(ln, "text", "")).strip() in ("确认", "确定")
                          for ln in dlg)
        return {"confirm_open": bool(confirm)}

    def cancel(self) -> None:
        try:
            self.flows.dismiss_any_popup()
        except Exception:  # noqa: BLE001
            pass

    def submit(self) -> None:
        """点弹窗「确认」：安全区内按文本精确定位，找不到就点实测锚点.

        2026-12-04 事故：`click_text("确认")` 全屏模糊匹配，点到了
        (0.637,0.626)——离按钮中心 0.054，落在按钮外，弹窗没关、材料没动，
        却返回"已点确认"，对外表现成 `unknown_hold`（机械工蜂那次）。
        """
        f = self.flows
        frame = f.s._frame
        size = getattr(frame, "size", None)
        if not (isinstance(size, tuple) and len(size) == 2):
            img = getattr(frame, "img", None)
            size = (img.shape[1], img.shape[0]) if getattr(img, "shape", None) else (1600, 900)
        w, h = size
        lines = f.s.read(force=True, roi=self._DIALOG_ROI, scale=1.8) or []
        hit = next((ln for ln in lines
                    if str(getattr(ln, "text", "")).strip() in ("确认", "确定")), None)
        if hit is not None:
            nx, ny = hit.center[0] / w, hit.center[1] / h
            f.s.click_norm(nx, ny, tag=f"dialog_confirm={hit.text!r}")
        else:
            f.s.click_norm(*self._DIALOG_CONFIRM_POINT, tag="dialog_confirm(anchor)")
        time.sleep(0.6)

    def verify_received(self, item: str) -> str:
        """兑换是否成交：**先看材料栏数字有没有变小**，再退回按钮状态/弹窗判据.

        2026-12-04 实测：以物换物成交后游戏不弹「获得/兑换成功」，只是把
        持有数改小（海盗金币 4/1→3/1、高级咖啡豆 2/1→1/1）、限购减 1。
        旧实现只等弹窗，于是每次都报 unknown → 每轮重复兑换。

        三条判据按可靠性排序（任何一条成立即 ok）：
          1. 提交前后「持有」数字变小 —— 最硬，直接是资产变化；
          2. 按钮从「兑换」翻成「一键补齐」—— 料被扣掉了，游戏自己算的结论；
          3. 出现「获得/兑换成功/购买成功」弹窗 —— 少数情况才有。
        三条都不成立才返回 unknown（不记账，下轮再试）。
        """
        before = tuple(getattr(self, "_holds_before", ()) or ())
        label_before = str(getattr(self, "_label_before", "") or "")
        time.sleep(1.0)
        try:
            after = tuple(self.flows.dept_hold_signature())
        except Exception:  # noqa: BLE001
            after = ()
        if (len(before) == len(after) and before and after
                and any(a < b for a, b in zip(after, before))):
            self.flows.log(f"兑换判定：持有 {list(before)} → {list(after)}，判成交", "info")
            return "ok"
        # 判据 2：只有「提交前是兑换」才成立——提交前本来就是一键补齐的话，
        # 之后读到的补齐不能当成成交证据。
        if label_before == "exchange":
            try:
                now = self.read_action(focus=False)
            except Exception:  # noqa: BLE001
                now = {}
            if str((now or {}).get("action") or "") == "one_click_fill":
                self.flows.log("兑换判定：按钮由「兑换」翻成「一键补齐」，料已扣，判成交",
                               "info")
                return "ok"
        wait = self.flows.s.wait_for("获得|兑换成功|购买成功", timeout=4.0)
        if wait:
            return "ok"
        self.flows.log(f"兑换判定：持有 {list(before) or '读不出'} → "
                       f"{list(after) or '读不出'}，按钮 {label_before or '读不出'} → "
                       f"读不出变化，判不明", "warning")
        return "unknown"

    def close(self) -> None:
        try:
            self.flows.esc()
        except Exception:  # noqa: BLE001
            pass


# --------------------------------------------------------------------- 构造入口
def buy_service(flows: Any, ctx: ServiceContext) -> Any:
    return get_service("buy", ctx, GameFlowsBuyBackend(flows))


def sell_service(flow: Any, ctx: ServiceContext) -> Any:
    return get_service("sell", ctx, SellFlowBackend(flow))


def craft_service(flows: Any, ctx: ServiceContext) -> Any:
    return get_service("craft", ctx, GameFlowsCraftBackend(flows))


def exchange_service(flows: Any, ctx: ServiceContext) -> Any:
    return get_service("exchange", ctx, GameFlowsExchangeBackend(flows))


def services_for_flows(flows: Any, ctx: ServiceContext) -> dict[str, Any]:
    """同一份 GameFlows 上的 buy/craft/exchange 服务集合（sell 需 SellFlow）。"""
    return {
        "buy": get_service("buy", ctx, GameFlowsBuyBackend(flows)),
        "craft": get_service("craft", ctx, GameFlowsCraftBackend(flows)),
        "exchange": get_service("exchange", ctx, GameFlowsExchangeBackend(flows)),
    }
