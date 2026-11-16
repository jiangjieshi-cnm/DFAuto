# -*- coding: utf-8 -*-
"""端到端集成测试：真实截图 → OCR → 界面识别 → 点击 → 状态流转（离线 Mock 窗口）.

运行（不依赖 pytest，直接执行）::

    D:\\DELL\\Documents\\DFAuto\\.venv\\Scripts\\python.exe tests\\test_e2e_mock.py

测试链路
--------
1. 后台线程起 ``MockGame``（窗口标题 ``三角洲行动-MOCK``，普通权限 / Medium 完整性）；
2. 用 ``winio.iter_windows()`` 找到该窗口并构造 ``winio.WindowInfo``，
   构造 ``GameSession(cfg, win=mock_win, dry_run=False)``（**只传 win，不改
   ``find_game_window()`` 的正式实现**）；
3. 依次断言大厅 → 特勤处 → 工作台制造页 → 选配方 → 读主按钮 → 制造 →
   一键领取 → 部门购买 → 交易行购买/出售（默认关闭、单价上限、价格回读校验）；
4. 失败时把当前 OCR 文本与截图写入 ``_shots/e2e/``，退出码 1；
5. 结束销毁 Mock 窗口，不留后台进程。

尺寸参数
--------
``--size 1920x1080`` 时 Mock 用无边框窗口铺满屏幕，验证归一化坐标/字号缩放后
flows 无硬编码像素依赖（默认 ``960x540``）。

安全说明（重要）
----------------
* **绝不触碰真实游戏**：全程只操作本进程自己创建的 Mock 窗口；本文件不采用
  ``find_game_window()`` 去寻找目标窗口（仅传 ``win``），并且在测试期间把
  ``winio.find_game_window`` 临时指向 ``None``，防止 Mock 意外销毁后会话回落到
  正在运行的真实游戏窗口。
* 输入注入层（``_InputShim``）先做安全探测：真实 ``SendInput`` 可用时走原生键鼠；
  若被系统 UIPI 拦截（例如真实游戏以高完整性进程占据前台时，Medium 进程的
  ``SendInput`` 会被静默吞掉），则**只对 Mock 窗口**启用消息级注入（Canvas
  ``event_generate``），并逐次校验目标坐标落在 Mock 客户区内，绝不向其它窗口发输入。
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHOTS = ROOT / "_shots" / "e2e"
for p in (ROOT / "src", ROOT / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from dfauto import config as config_mod  # noqa: E402
from dfauto import winio  # noqa: E402
from dfauto.flows import GameFlows  # noqa: E402
from dfauto.submit_guard import SubmitAuthority, configure_authority, reset_authority  # noqa: E402
from dfauto.session import GameSession  # noqa: E402

from mock_game import TITLE as MOCK_TITLE, MockGame  # noqa: E402

TOTAL_STEPS = 15


# ====================================================================== 工具
def _slug(text: str, limit: int = 42) -> str:
    """把步骤名转成安全文件名（只保留 ASCII，避免 Windows 中文路径/编码坑）."""
    out = []
    for ch in text:
        if ch.isascii() and (ch.isalnum() or ch in "._-"):
            out.append(ch)
        else:
            out.append("_")
    s = "".join(out).strip("_")
    while "__" in s:
        s = s.replace("__", "_")
    return (s[:limit] or "step")


class StepFailure(RuntimeError):
    def __init__(self, idx: int, name: str, detail: str) -> None:
        super().__init__(f"步骤 {idx} [{name}] 失败: {detail}")
        self.idx = idx
        self.name = name
        self.detail = detail


# ====================================================================== 输入注入层
class InputShim:
    """测试专用输入注入中间层（安全探测 + Mock 专用回退）.

    * ``sendinput`` 模式：真实 ``SendInput`` 可用，走原始 ``winio`` 实现；
    * ``mock`` 模式：``SendInput`` 被系统拦截（UIPI），改装为只对 Mock 窗口
      Canvas 派发事件；每次点击都校验屏幕坐标落在 Mock 客户区内。
    * 两种模式都临时禁用 ``find_game_window()``，避免会话回落到真实游戏窗口。
    """

    SENDINPUT = "sendinput"
    MOCK = "mock"

    def __init__(self, mock: MockGame, win: winio.WindowInfo) -> None:
        self.mock = mock
        self.win = win
        self.mode = self.MOCK
        self._orig: dict = {}
        self.clicks = 0
        self.keys = 0
        self.wheels = 0
        self.detail = ""

    # ---------------------------------------------------------------- 探测
    def detect(self) -> str:
        """探测真实 SendInput 是否可把光标移到 Mock 客户区中心."""
        before = winio.cursor_pos()
        cx, cy = self.win.client_to_screen(0.5, 0.5)
        after = before
        try:
            winio.move_to(cx, cy)
            time.sleep(0.25)
            after = winio.cursor_pos()
        except Exception:  # noqa: BLE001
            after = before
        sendinput_ok = abs(after[0] - cx) <= 3 and abs(after[1] - cy) <= 3
        # 键盘（ESC）需要有前台焦点；抢不到焦点时真实模式也不可用
        fg_ok = False
        if sendinput_ok:
            try:
                fg_ok = bool(self.win.foreground()) or self.win.is_foreground()
            except Exception:  # noqa: BLE001
                fg_ok = False
        # 光标恢复：原位置在 Mock 客户区内才恢复，否则留在 Mock 中心（不朝其它窗口移动）
        l, t, r, b = self.win.client_rect()
        if l <= before[0] <= r and t <= before[1] <= b:
            try:
                winio.move_to(*before)
            except Exception:  # noqa: BLE001
                pass
        if sendinput_ok and fg_ok:
            self.mode = self.SENDINPUT
            self.detail = "真实 SendInput 可用（原生键鼠注入）"
        else:
            self.mode = self.MOCK
            why = []
            if not sendinput_ok:
                why.append("SendInput 未能移动光标（可能被 UIPI/前台高完整性进程拦截）")
            if not fg_ok:
                why.append("无法把 Mock 窗口切到前台，ESC 键盘不可靠")
            self.detail = "；".join(why) + " → 启用 Mock 专用消息级注入回退"
        return self.mode

    # ---------------------------------------------------------------- 安装
    def install(self) -> None:
        self._orig["click_at"] = winio.click_at
        self._orig["key_tap"] = winio.key_tap
        self._orig["scroll"] = winio.scroll
        self._orig["move_to"] = winio.move_to
        self._orig["find_game_window"] = winio.find_game_window
        self._orig["foreground"] = self.win.foreground

        # 安全兜底：会话若丢失 Mock 窗口，不允许自动连到任何真实窗口
        winio.find_game_window = lambda: None  # type: ignore[assignment]

        if self.mode == self.SENDINPUT:
            return
        winio.click_at = self._click_at  # type: ignore[assignment]
        winio.key_tap = self._key_tap  # type: ignore[assignment]
        winio.scroll = self._scroll  # type: ignore[assignment]
        winio.move_to = lambda x, y: None  # type: ignore[assignment]
        # mock 模式不抢前台/不移动真实鼠标，避免任何 OS 级输入
        self.win.foreground = lambda: True  # type: ignore[method-assign]

    def uninstall(self) -> None:
        for name, fn in self._orig.items():
            if name == "foreground":
                self.win.foreground = fn  # type: ignore[method-assign]
            elif hasattr(winio, name):
                setattr(winio, name, fn)

    # ---------------------------------------------------------------- 注入
    def _click_at(self, x: int, y: int, human: bool = True, button: str = "left") -> None:
        l, t, r, b = self.win.client_rect()
        if not (l - 2 <= x <= r + 2 and t - 2 <= y <= b + 2):
            raise RuntimeError(
                f"拒绝注入：点击坐标 ({x},{y}) 不在 Mock 客户区 {(l, t, r, b)} 内（防误触真实窗口）")
        nx = (x - l) / max(1, r - l)
        ny = (y - t) / max(1, b - t)
        self.clicks += 1
        self.mock.inject_click_norm(nx, ny)

    def _key_tap(self, vk, hold: float = 0.03) -> None:
        ch = ""
        name = ""
        if isinstance(vk, str):
            name = vk.lower()
        else:
            iv = int(vk)
            if iv == 0x1B:
                name = "esc"
            elif 0x30 <= iv <= 0x39:          # 0-9
                ch = chr(iv)
            elif 0x41 <= iv <= 0x5A:          # A-Z
                ch = chr(iv).lower()
            else:
                raise RuntimeError(f"Mock 注入模式不支持键 {vk!r}")
        if ch:
            self.keys += 1
            self.mock.inject_char(ch)
            return
        if name != "esc":
            raise RuntimeError(f"Mock 注入模式只实现 ESC/数字/字母，收到键 {vk!r}")
        self.keys += 1
        self.mock.inject_key("Escape")

    def _scroll(self, notches: int = -1) -> None:
        self.wheels += 1
        self.mock.inject_wheel(int(notches) * 120)


# ====================================================================== 测试主体
class E2E:
    def __init__(self, width: int = 960, height: int = 540) -> None:
        self.width = int(width)
        self.height = int(height)
        self.mock: MockGame | None = None
        self.win: winio.WindowInfo | None = None
        self.shim: InputShim | None = None
        self.session: GameSession | None = None
        self.flows: GameFlows | None = None
        self.results: list[tuple] = []
        self.shots = 0
        self.ocr_calls = 0
        self.game_running = False
        self.log_lines: list[str] = []
        self.t_start = time.time()
        self.fail: StepFailure | None = None

    # ---------------------------------------------------------------- setup
    def setup(self) -> None:
        SHOTS.mkdir(parents=True, exist_ok=True)
        print("=" * 78)
        print("DFAuto 离线 Mock 端到端集成测试")
        print(f"  Mock 窗口标题: {MOCK_TITLE}  尺寸: {self.width}x{self.height}  证据目录: {SHOTS}")
        print("=" * 78)

        self.mock = MockGame(width=self.width, height=self.height, seed=20261114)
        self.mock.start()
        self.win = self._wait_mock_window(15.0)
        self._preflight()

        self.shim = InputShim(self.mock, self.win)
        mode = self.shim.detect()
        self.shim.install()
        print(f"  输入模式: {mode}  ({self.shim.detail})")

        cfg = config_mod.load()
        cfg["automation"].update({
            "dry_run": False,
            "action_delay_ms": [80, 160],
            "click_jitter_px": 1,
            "max_actions_per_minute": 600,
        })
        # 测试窗口按自身尺寸精确定位（1920x1080 用无边框窗口铺满），禁止会话再平移
        cfg["game"]["fit_window_on_screen"] = False
        # 会话日志收敛到 _shots/e2e/session.log，控制台只留测试步骤结果
        logging.getLogger("dfauto").addHandler(logging.NullHandler())
        logging.getLogger("dfauto").propagate = False
        self.session = GameSession(cfg, win=self.win, dry_run=False, log_cb=self._log_cb)
        self._instrument()
        self.flows = GameFlows(self.session)
        print(f"  Session: dry_run={self.session.dry_run}  窗口客户区={self.win.client_size()}")
        print("-" * 78)

    def _log_cb(self, msg: str, level: str = "info") -> None:
        self.log_lines.append(f"[{level}] {msg}")

    def _wait_mock_window(self, timeout: float) -> winio.WindowInfo:
        assert self.mock is not None
        deadline = time.time() + timeout
        while time.time() < deadline:
            for w in winio.iter_windows():
                if MOCK_TITLE in w.title:
                    return w
            time.sleep(0.1)
        raise RuntimeError(f"未找到 Mock 窗口（标题含 {MOCK_TITLE!r}）")

    def _preflight(self) -> None:
        assert self.win is not None and self.mock is not None
        assert self.win.title == MOCK_TITLE, f"窗口标题异常: {self.win.title!r}"
        assert self.win.pid == os.getpid(), "Mock 窗口不在本进程内"
        assert self.win.is_alive(), "Mock 窗口不可用"
        # 只读枚举确认真实游戏窗口，仅用于避开它（绝不交互）
        game_hwnds = {
            w.hwnd for w in winio.iter_windows()
            if "deltaforceclient" in (w.exe or "").lower() or w.title.startswith("三角洲行动  ")
        }
        self.game_running = bool(game_hwnds)
        assert self.win.hwnd not in game_hwnds, "目标窗口竟是真实游戏进程，终止测试"
        topmost = bool(winio.user32.GetWindowLongW(self.win.hwnd, -20) & 0x00000008)
        print(f"  Mock 窗口: hwnd={self.win.hwnd} pid={self.win.pid} topmost={topmost} "
              f"client={self.win.client_rect()}")
        if game_hwnds:
            print("  [安全] 检测到真实游戏窗口正在运行 —— 测试全程只操作 Mock 窗口，"
                  "对其仅做只读窗口枚举，不发任何键鼠。")
        if not topmost:
            print("  [警告] Mock 窗口不是 topmost，截图可能被其它窗口遮挡")

    def _instrument(self) -> None:
        assert self.session is not None
        s = self.session
        orig_shot, orig_read = s.shot, s.ocr.read

        def shot():
            self.shots += 1
            return orig_shot()

        def read(*args, **kwargs):
            self.ocr_calls += 1
            return orig_read(*args, **kwargs)

        s.shot = shot                    # type: ignore[method-assign]
        s.ocr.read = read                # type: ignore[method-assign]

    # ---------------------------------------------------------------- 步骤执行
    def step(self, idx: int, name: str, fn, bonus: bool = False) -> None:
        self._assert_mock_alive(f"步骤 {idx}")
        t0 = time.time()
        try:
            detail = fn() or ""
        except StepFailure:
            raise
        except Exception as exc:  # noqa: BLE001
            self._dump_artifacts(idx, name, f"{exc.__class__.__name__}: {exc}")
            raise StepFailure(idx, name, f"{exc.__class__.__name__}: {exc}") from exc
        dt = time.time() - t0
        label = "BONUS PASS" if bonus else "PASS"
        print(f"[{idx}/{TOTAL_STEPS}] {name:<44} {label}  {dt:6.2f}s  {detail}")
        self.results.append((idx, name, label, dt, detail))
        self._save_evidence(idx, name)

    def _assert_mock_alive(self, where: str) -> None:
        assert self.mock is not None
        if self.mock.is_closed:
            raise StepFailure(0, where, "Mock 窗口已关闭")
        assert self.win is not None and self.win.is_alive(), f"Mock 窗口丢失: {where}"

    # ---------------------------------------------------------------- 证据
    def _ocr_hit(self, pattern: str) -> str:
        """从当前缓存帧里取 OCR 命中信息（不额外截图/识别）."""
        if self.session is None or self.session._frame is None:
            return f"{pattern}=MISS"
        lines = self.session._frame.lines
        hit = self.session.ocr.one(lines, pattern) if lines else None
        if hit is None:
            return f"{pattern}=MISS"
        cx, cy = hit.center
        return f"{pattern}@({cx:.0f},{cy:.0f})/{hit.score:.2f}"

    def _save_evidence(self, idx: int, name: str) -> None:
        if self.session is None or self.win is None:
            return
        tag = f"{idx:02d}_{_slug(name)}"
        try:
            # 用 PIL 保存（cv2.imwrite 在 Windows 上不支持非 ASCII 路径）
            winio.capture_window(self.win).save(str(SHOTS / f"{tag}.png"))
        except Exception:  # noqa: BLE001
            pass
        try:
            with open(SHOTS / f"{tag}.txt", "w", encoding="utf-8") as f:
                fr = self.session._frame
                f.write(f"# screen={fr.screen if fr else '?'} "
                        f"score={fr.screen_score if fr else 0}\n")
                for ln in (fr.lines if fr else []):
                    f.write(f"{ln.box[0]:6.1f},{ln.box[1]:6.1f} {ln.score:.2f} {ln.text}\n")
        except Exception:  # noqa: BLE001
            pass

    def _dump_artifacts(self, idx: int, name: str, why: str) -> None:
        print(f"\n--- 步骤 {idx} [{name}] 失败: {why}")
        tag = f"fail_{idx:02d}_{_slug(name)}"
        try:
            if self.win is not None and self.win.is_alive():
                winio.capture_window(self.win).save(str(SHOTS / f"{tag}.png"))
                print(f"    失败截图: {SHOTS / (tag + '.png')}")
        except Exception:  # noqa: BLE001
            pass
        lines = []
        try:
            if self.session is not None:
                lines = self.session.read(force=True)
        except Exception:  # noqa: BLE001
            pass
        try:
            snap = self.mock.snapshot() if self.mock and not self.mock.is_closed else {}
        except Exception:  # noqa: BLE001
            snap = {}
        if self.session is not None and self.session._frame is not None:
            fr = self.session._frame
            print(f"    当前界面: {fr.screen} (score={fr.screen_score:.1f})  "
                  f"Mock 状态: {snap.get('state')} popup={snap.get('popup')} "
                  f"action={snap.get('action')}")
            print("    当前 OCR 文本:")
            for ln in lines:
                print(f"      {ln.box[0]:6.1f},{ln.box[1]:6.1f} {ln.score:.2f} {ln.text}")
            try:
                with open(SHOTS / f"{tag}.txt", "w", encoding="utf-8") as f:
                    f.write(f"step={idx} {name}\nwhy={why}\n"
                            f"screen={fr.screen} score={fr.screen_score}\nmock={snap}\n\n")
                    for ln in lines:
                        f.write(f"{ln.box[0]:6.1f},{ln.box[1]:6.1f} {ln.score:.2f} {ln.text}\n")
                print(f"    OCR 转储: {SHOTS / (tag + '.txt')}")
            except Exception:  # noqa: BLE001
                pass
        if snap:
            print(f"    点击记录(最近 5 条): {snap.get('recent_clicks', [])[-5:]}")

    # ---------------------------------------------------------------- 断言步骤
    def step1_classify_lobby(self) -> str:
        sess = self.session
        assert sess is not None
        scr = sess.classify(force=True)
        score = sess._frame.screen_score if sess._frame else 0.0
        assert scr == "lobby", f"期望 lobby，实际 {scr!r} (score={score})，文本={sess.texts()}"
        snap = self.mock.snapshot()
        assert snap["state"] == "lobby", f"Mock 内部状态应为 lobby，实际 {snap['state']}"
        return f"screen=lobby score={score:.1f} {self._ocr_hit('行前备战')}"

    def step2_ensure_specops_home(self) -> str:
        assert self.flows is not None
        assert self.session is not None
        ok = self.flows.ensure_specops_home()
        assert ok, "ensure_specops_home() 返回 False"
        scr = self.session.classify(force=True)
        assert scr == "specops_home", f"期望 specops_home，实际 {scr!r}，文本={self.session.texts()}"
        snap = self.mock.snapshot()
        assert snap["state"] == "specops_home", f"Mock 状态={snap['state']}"
        hits = [c["hit"] for c in self.mock.click_log()]
        assert "specops_entry" in hits, f"没有点中大厅『特勤处』入口，点击记录={hits[-6:]}"
        return (f"screen=specops_home {self._ocr_hit('升级制造')} "
                f"状态={ {k: v['state'] for k, v in snap['slots'].items()} }")

    def step3_open_facility(self) -> str:
        assert self.flows is not None and self.session is not None
        ok = self.flows.open_facility("workbench")
        assert ok, "open_facility('workbench') 返回 False"
        snap = self.mock.snapshot()
        assert snap["state"] == "production", f"Mock 状态={snap['state']}"
        assert snap["facility"] == "workbench", f"Mock 设施={snap['facility']}"
        scr = self.session.classify(force=True)
        assert scr == "production", f"期望 production，实际 {scr!r}，文本={self.session.texts()}"
        return f"screen=production facility=workbench action={snap['action']} {self._ocr_hit('全部类型')}"

    def step4_select_recipe(self) -> str:
        assert self.flows is not None and self.mock is not None
        scroll_before = self.mock.snapshot()["scroll"]
        ok = self.flows.select_recipe(".300 BLK TTV")
        assert ok, "select_recipe('.300 BLK TTV') 返回 False"
        snap = self.mock.snapshot()
        assert snap["recipe"] == ".300 BLK TTV", f"Mock 选中配方={snap['recipe']!r}"
        scrolled = snap["scroll"] != scroll_before
        return (f"已选中 {snap['recipe']!r}；列表滚动={scrolled}"
                f"（scroll {scroll_before}->{snap['scroll']}）")

    def step5_action_kind(self) -> str:
        assert self.flows is not None
        kind, ln = self.flows.action_kind()
        assert kind in ("craft", "replenish"), f"action_kind 读到 {kind!r}，应为 生产/一键补齐 之一"
        assert ln is not None, "action_kind 未返回 OCR 行"
        cx, cy = ln.center
        return f"kind={kind} 主按钮文字={ln.text!r} @({cx:.0f},{cy:.0f})"

    def step6_craft_one(self) -> str:
        assert self.flows is not None and self.mock is not None
        res = self.flows.craft_one("workbench", ".300 BLK TTV")
        assert res in ("started", "need_materials"), f"craft_one 返回 {res!r}"
        snap = self.mock.snapshot()
        slot = snap["slots"]["workbench"]["state"]
        if res == "need_materials":
            assert snap["materials_ok"] is False, "need_materials 但 Mock 材料充足"
            assert slot == "idle", f"need_materials 时工作台应空闲，实际 {slot}"
            how = "Mock 初始材料不足 → 弹出一键补齐 → 未开启自动购买被取消"
        else:
            assert slot == "working", f"started 时工作台应在制造中，实际 {slot}"
            how = "材料充足 → 点击生产 → 工作台进入倒计时"
        return f"craft_one -> {res}（{how}）"

    def step7_claim_all(self) -> str:
        assert self.flows is not None and self.mock is not None
        slots = self.flows.scan_home_slots()
        states = {s.facility: s.state for s in slots}
        assert len(slots) == 4, f"scan_home_slots 应返回 4 个槽位，实际 {len(slots)}"
        done_before = [f for f, st in states.items() if st == "done"]
        assert done_before, f"Mock 未预置『领取』状态槽位: {states}"
        n0 = len(self.mock.click_log())
        n = self.flows.claim_all()
        assert n >= 1, f"claim_all 领取次数={n}，期望 >=1"
        snap = self.mock.snapshot()
        left = [f for f, v in snap["slots"].items() if v["state"] == "done"]
        assert not left, f"领取后仍有 done 槽位: {left}"
        hits = [c["hit"] for c in self.mock.click_log()[n0:]]
        assert "production_action" in hits, f"没有点中制造页『领取』按钮，点击记录={hits}"
        assert "collect_dismiss" in hits, f"没有点中奖励弹窗『确定』，点击记录={hits}"
        assert snap["popup"] is None, f"领取后弹窗未关闭: {snap['popup']}"
        return (f"scan={states} 预置done={done_before} 领取={n} 次；"
                f"奖励弹窗已关闭（collect_dismiss 命中）")

    def step8_buy_department(self) -> str:
        assert self.flows is not None and self.session is not None and self.mock is not None
        assert self.flows.ensure_lobby(), "ensure_lobby() 失败"
        ok = self.flows.open_department("医疗部门", "特殊道具")
        assert ok, "open_department() 失败"
        scr = self.session.classify(force=True)
        assert scr == "department", f"期望 department，实际 {scr!r}，文本={self.session.texts()}"
        n0 = len(self.mock.click_log())
        res = self.flows.buy_department_item("高级燃料", qty=1)
        assert res == "bought", f"buy_department_item 返回 {res!r}"
        snap = self.mock.snapshot()
        assert snap["state"] == "department", f"购买后 Mock 状态={snap['state']}"
        assert snap["dept_item"] == "高级燃料", f"Mock 选中物品={snap['dept_item']!r}"
        hits = [c["hit"] for c in self.mock.click_log()[n0:]]
        assert "dept_item_0" in hits, f"没有点中『高级燃料』卡片，点击记录={hits}"
        assert "dept_buy" in hits, f"没有点中部门页『一键补齐』购买按钮，点击记录={hits}"
        assert "collect_dismiss" in hits, f"购买后奖励弹窗未点『确定』关闭，点击记录={hits}"
        assert snap["popup"] is None, f"购买后弹窗未关闭: {snap['popup']}"
        return (f"bought；部门={snap['department']}/{snap['sub_tab']} "
                f"物品=高级燃料 价格={self._ocr_hit('25,614')}")

    def step9_bonus_craft_started(self) -> str:
        """附加验证：材料充足时 craft_one 走『生产』按钮并返回 started（不参与必过断言）."""
        assert self.flows is not None and self.mock is not None
        self.mock.set_materials(True)
        res = self.flows.craft_one("workbench", ".300 BLK TTV")
        assert res == "started", f"材料充足时 craft_one 应返回 started，实际 {res!r}"
        slot = self.mock.snapshot()["slots"]["workbench"]
        assert slot["state"] == "working", f"工作台状态={slot['state']}"
        return "材料充足 → craft_one -> started；工作台进入倒计时（中止按钮）"

    # ---------------------------------------------------------------- 交易行（10-15）
    def step10_open_market(self) -> str:
        assert self.flows is not None and self.session is not None and self.mock is not None
        n0 = len(self.mock.click_log())
        ok = self.flows.open_market()
        assert ok, "open_market() 返回 False"
        scr = self.session.classify(force=True)
        assert scr == "market", f"期望 market，实际 {scr!r}，文本={self.session.texts()}"
        snap = self.mock.snapshot()
        assert snap["state"] == "market", f"Mock 状态={snap['state']}"
        hits = [c["hit"] for c in self.mock.click_log()[n0:]]
        assert "market_entry" in hits, f"没有点中大厅『交易行』入口，点击记录={hits}"
        return (f"screen=market tab={snap['market_tab']} "
                f"{self._ocr_hit('交易行')}")

    def step11_buy_disabled(self) -> str:
        assert self.flows is not None and self.mock is not None
        n0 = len(self.mock.click_log())
        res = self.flows.market_buy("高级燃料", 1, max_unit_price=0, allow=False)
        assert res == "disabled", f"allow=False 应返回 disabled，实际 {res!r}"
        assert len(self.mock.click_log()) == n0, "allow=False 不应产生任何点击"
        snap = self.mock.snapshot()
        assert not snap["market_bought"], f"allow=False 不应产生购买: {snap['market_bought']}"
        return "disabled；未产生任何点击/购买（默认安全）"

    def step12_buy_over_budget(self) -> str:
        assert self.flows is not None and self.mock is not None
        n0 = len(self.mock.click_log())
        res = self.flows.market_buy("高级燃料", 1, max_unit_price=1000, allow=True)
        assert res == "over_budget", f"单价上限 1,000 时应 over_budget，实际 {res!r}"
        snap = self.mock.snapshot()
        assert not snap["market_bought"], f"超预算不应产生购买: {snap['market_bought']}"
        assert snap["popup"] is None, f"超预算不应进入确认弹窗: {snap['popup']}"
        hits = [c["hit"] for c in self.mock.click_log()[n0:]]
        assert "market_buy_button" not in hits, f"超预算不应点『购买』，点击记录={hits}"
        return "over_budget；单价 93,000 > 上限 1,000，未进入确认弹窗/未点购买"

    def step13_buy_ok(self) -> str:
        assert self.flows is not None and self.mock is not None and self.session is not None
        n0 = len(self.mock.click_log())
        res = self.flows.market_buy("高级燃料", 1, max_unit_price=999999, allow=True)
        assert res == "bought", f"预算充足时应 bought，实际 {res!r}，文本={self.session.texts()}"
        snap = self.mock.snapshot()
        assert len(snap["market_bought"]) == 1, f"Mock 购买记录={snap['market_bought']}"
        bought = snap["market_bought"][0]
        assert bought["name"] == "高级燃料" and bought["qty"] == 1, f"购买记录={bought}"
        assert bought["unit_price"] == 93000 and bought["total"] == 93000, f"价格={bought}"
        assert snap["popup"] is None, f"购买后弹窗未关闭: {snap['popup']}"
        hits = [c["hit"] for c in self.mock.click_log()[n0:]]
        for need in ("market_item_0", "market_buy_button", "market_confirm_ok"):
            assert need in hits, f"缺少点击 {need}；点击记录={hits}"
        return f"bought；{bought['name']} x{bought['qty']} 单价 {bought['unit_price']:,}（确认弹窗已确认）"

    def step14_sell_disabled(self) -> str:
        assert self.flows is not None and self.mock is not None
        n0 = len(self.mock.click_log())
        res = self.flows.market_sell(".300 BLK TTV", 100, unit_price=7000,
                                     min_unit_price=4000, allow=False)
        assert res == "disabled", f"allow=False 应返回 disabled，实际 {res!r}"
        assert len(self.mock.click_log()) == n0, "allow=False 不应产生任何点击"
        snap = self.mock.snapshot()
        assert not snap["market_listed"], f"allow=False 不应上架: {snap['market_listed']}"
        return "disabled；未产生任何点击/上架（默认安全）"

    def step15_sell_ok(self) -> str:
        assert self.flows is not None and self.mock is not None and self.session is not None
        n0 = len(self.mock.click_log())
        res = self.flows.market_sell(".300 BLK TTV", 100, unit_price=7000,
                                     min_unit_price=4000, allow=True)
        assert res == "listed", f"应 listed，实际 {res!r}，文本={self.session.texts()}"
        snap = self.mock.snapshot()
        assert len(snap["market_listed"]) == 1, f"Mock 上架记录={snap['market_listed']}"
        listed = snap["market_listed"][0]
        assert listed["name"] == ".300 BLK TTV", f"上架物品={listed}"
        assert listed["unit_price"] == 7000, f"上架单价={listed}"
        assert snap["market_listing"] is None, "上架表单未关闭"
        hits = [c["hit"] for c in self.mock.click_log()[n0:]]
        for need in ("market_tab_sell", "market_item_0", "market_sell_list", "market_sell_confirm"):
            assert need in hits, f"缺少点击 {need}；点击记录={hits}"
        return f"listed；{listed['name']} x{listed['qty']} 单价 {listed['unit_price']:,}（回读校验通过）"

    # ---------------------------------------------------------------- 收尾
    def teardown(self) -> None:
        if self.session is not None:
            try:
                self.session.close()
            except Exception:  # noqa: BLE001
                pass
        if self.shim is not None:
            try:
                self.shim.uninstall()
            except Exception:  # noqa: BLE001
                pass
        if self.mock is not None:
            try:
                self.mock.close()
            except Exception:  # noqa: BLE001
                pass

    def run(self) -> int:
        self.setup()
        try:
            self.step(1, "session.classify() == lobby", self.step1_classify_lobby)
            self.step(2, "flows.ensure_specops_home()", self.step2_ensure_specops_home)
            self.step(3, "flows.open_facility('workbench')", self.step3_open_facility)
            self.step(4, "flows.select_recipe('.300 BLK TTV')", self.step4_select_recipe)
            self.step(5, "flows.action_kind() ∈ {生产, 一键补齐}", self.step5_action_kind)
            self.step(6, "flows.craft_one('workbench', '.300 BLK TTV')", self.step6_craft_one)
            self.step(7, "flows.claim_all() 领取并关闭奖励弹窗", self.step7_claim_all)
            self.step(8, "flows.buy_department_item('高级燃料', qty=1)", self.step8_buy_department)
            self.step(9, "BONUS: 材料充足时 craft_one -> started",
                      self.step9_bonus_craft_started, bonus=True)
            # ---- 交易行全链路（10-15）----
            self.step(10, "flows.open_market() 且 classify==market", self.step10_open_market)
            self.step(11, "market_buy(... allow=False) == disabled", self.step11_buy_disabled)
            self.step(12, "market_buy(单价上限 1,000) == over_budget", self.step12_buy_over_budget)
            self.step(13, "market_buy(高级燃料, 预算充足) == bought", self.step13_buy_ok)
            self.step(14, "market_sell(... allow=False) == disabled", self.step14_sell_disabled)
            self.step(15, "market_sell(.300 BLK TTV, 7000/4000) == listed", self.step15_sell_ok)
        except StepFailure as exc:
            self.fail = exc
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self.fail = StepFailure(0, "setup/teardown", f"{exc.__class__.__name__}: {exc}")
        finally:
            self.teardown()
        return self._report()

    def _write_session_log(self) -> None:
        try:
            with open(SHOTS / "session.log", "w", encoding="utf-8") as f:
                f.write("\n".join(self.log_lines) + "\n")
        except Exception:  # noqa: BLE001
            pass

    def _report(self) -> int:
        elapsed = time.time() - self.t_start
        self._write_session_log()
        print("-" * 78)
        for idx, name, label, dt, detail in self.results:
            print(f"  [{idx}] {label:<10} {dt:6.2f}s  {name}")
        mode = self.shim.mode if self.shim else "?"
        clickn = self.shim.clicks if self.shim else 0
        keyn = self.shim.keys if self.shim else 0
        wheel = self.shim.wheels if self.shim else 0
        stats = (f"耗时 {elapsed:.1f}s | 截图 {self.shots} 帧 | OCR {self.ocr_calls} 次 | "
                 f"点击 {clickn} 次 / 按键 {keyn} 次 / 滚轮 {wheel} 次 | 输入模式={mode}")
        print(f"  {stats}")
        print(f"  证据目录: {SHOTS}")
        if self.fail is not None:
            print("=" * 78)
            print(f"E2E FAIL: 步骤 {self.fail.idx} [{self.fail.name}]")
            print(f"  原因: {self.fail.detail}")
            tail = self.log_lines[-12:]
            if tail:
                print("  会话日志(末尾):")
                for line in tail:
                    print(f"    {line}")
            print(f"  会话日志: {SHOTS / 'session.log'}")
            print("=" * 78)
            return 1
        print("=" * 78)
        print("E2E PASS")
        print("=" * 78)
        return 0


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    ap = argparse.ArgumentParser(description="DFAuto 离线 Mock 端到端测试")
    ap.add_argument("--size", default="960x540",
                    help="Mock 窗口尺寸，如 960x540 / 1920x1080（默认 960x540）")
    args = ap.parse_args(argv)
    try:
        width, height = (int(x) for x in str(args.size).lower().split("x"))
    except Exception as exc:  # noqa: BLE001
        print(f"无法解析 --size {args.size!r}: {exc}", file=sys.stderr)
        return 2
    # 阶段 5E：e2e mock 连续提交需要受控测试 authority（非生产；real_enabled 仅测试）
    configure_authority(SubmitAuthority(mode_provider=lambda: "enforce",
                                        real_enabled=True, auto_issue=True))
    try:
        return E2E(width=width, height=height).run()
    finally:
        reset_authority()


if __name__ == "__main__":
    raise SystemExit(main())
