"""阶段 5E E3/E4/E5 验收测试：统一提交守卫、提交点接线、工具/总线默认拒绝。

全部离线：不启动游戏、不发送真实总线命令、不点击真实鼠标键盘。
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import config as config_mod  # noqa: E402
from dfauto import submit_guard  # noqa: E402
from dfauto.supervisor import (  # noqa: E402
    BypassBlocked, SubmitAuthority, SubmitSiteRegistry, SUBMIT_SITES,
    SafetyLedger, SafetyLimits, configure_authority, current_token,
    require_submit_token, reset_authority,
)
from dfauto.supervisor.gui_bridge import GUI_MODES, decide_gui_start  # noqa: E402

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        PASS.append(name)
    else:
        FAIL.append(f"{name} :: {detail}")


def raises(fn, exc) -> bool:
    try:
        fn()
    except exc:
        return True
    except Exception:  # noqa: BLE001
        return False
    return False


def guard_before(path: str, func: str, target: str) -> bool:
    """静态检查：func 内 guard 调用行必须早于 target 首次出现行。"""
    lines = (ROOT / path).read_text(encoding="utf-8").splitlines()
    start = None
    for i, line in enumerate(lines):
        if line.strip().startswith(f"def {func}("):
            start = i
            break
    if start is None:
        return False
    end = len(lines)
    indent = len(lines[start]) - len(lines[start].lstrip())
    for j in range(start + 1, len(lines)):
        line = lines[j]
        if line.strip() and (len(line) - len(line.lstrip())) <= indent:
            end = j
            break
    guard_at = target_at = None
    for j in range(start, end):
        if "guard_legacy_submit(" in lines[j] or "require_submit_token(" in lines[j]:
            if guard_at is None:
                guard_at = j
        if target in lines[j]:
            target_at = j
            break
    return guard_at is not None and target_at is not None and guard_at < target_at


def test_single_authority() -> None:
    check("唯一 SubmitAuthority（supervisor 兼容导出）",
          submit_guard.SubmitAuthority is SubmitAuthority)
    check("唯一 SubmitToken", submit_guard.SubmitToken is not None)
    check("唯一 BypassBlocked",
          submit_guard.BypassBlocked is BypassBlocked)
    check("默认无全局 authority（真实提交默认拒绝）",
          submit_guard.get_authority() is None)


def test_registry_wired() -> None:
    reg = SubmitSiteRegistry()
    reg.validate()
    check("注册表 16 个提交点", len(reg.sites) == 16, str(len(reg.sites)))
    check("全部 wired", all(s.wired for s in reg.sites))
    check("全部 guarded", all(s.guarded for s in reg.sites))
    check("无未接线提交点", not reg.unwired())
    check("flows 7 个提交点", len(reg.by_file("src/dfauto/flows.py")) == 7)
    check("sellflow 2 个提交点", len(reg.by_file("src/dfauto/sellflow.py")) == 2)
    check("工具 3 个提交点", sum(1 for s in reg.sites if s.kind == "tool_submit") == 3)
    check("总线 4 个提交点", sum(1 for s in reg.sites if s.kind == "bus_action") == 4)
    check("未注册提交点拒绝",
          raises(lambda: reg.ensure_registered("src/dfauto/flows.py", "Nope"), ValueError))
    check("注册表 to_dict 一致", reg.to_dict()["count"] == 16)


def test_src_guard_placement() -> None:
    cases = [
        ("src/dfauto/flows.py", "handle_replenish", '_click_button("购买"', "S04"),
        ("src/dfauto/flows.py", "craft_one", 'click_action(expect="craft")', "S03"),
        ("src/dfauto/flows.py", "claim_from_production", 'click_action(expect="claim")', "S05"),
        ("src/dfauto/flows.py", "buy_department_item", 'for word in ("兑换"', "S07"),
        # 2026-11-18：购买的真实提交原语已收进 _market_commit_buy（点绿色购买条
        # 即成交，账号「跳过购买确认」），market_buy 里真正的提交入口就是它。
        ("src/dfauto/flows.py", "market_buy", "_market_commit_buy(expected_total=total)", "S01"),
        # 2026-11-18：出售拆成 prepare（填表回读，不提交）+ commit（唯一提交点），
        # 与购买 prepare_order/submit 对称，所以 S02 的提交物是 _market_sell_submit_click。
        ("src/dfauto/flows.py", "market_sell_commit", "_market_sell_submit_click()", "S02"),
        ("src/dfauto/sellflow.py", "batch_sell", "self.io.click(*LIST_BTN", "S08"),
        ("src/dfauto/sellflow.py", "submit_listing", "self.io.click(*LIST_BTN", "S09"),
    ]
    for path, func, target, site in cases:
        text = (ROOT / path).read_text(encoding="utf-8")
        check(f"{site} 守卫先于提交", guard_before(path, func, target), f"{path}:{func}")
        check(f"{site} 有登记 id", f"guard_legacy_submit(\"{site}\"" in text)


def test_guard_semantics() -> None:
    clock = [1000.0]
    mode = {"value": "enforce"}
    auth = SubmitAuthority(mode_provider=lambda: mode["value"], real_enabled=True,
                           clock=lambda: clock[0], default_ttl=5)
    token = auth.issue(operation_id="op1", business="buy", action="market_buy")
    check("有效令牌通过", auth.validate(token, business="buy",
                                       action="market_buy") is token)
    check("范围不匹配拒绝（买→卖）",
          raises(lambda: auth.validate(token, business="sell", action="market_sell"),
                 BypassBlocked))
    # 伪造
    forged = submit_guard.SubmitToken(token_id="forged", operation_id="op1",
                                      business="buy", action="market_buy",
                                      issued_at=clock[0], expires_at=clock[0] + 5,
                                      nonce="x", mode="enforce")
    check("伪造令牌拒绝",
          raises(lambda: auth.validate(forged, business="buy", action="market_buy"),
                 BypassBlocked))
    # 过期
    clock[0] += 6
    check("过期令牌拒绝",
          raises(lambda: auth.validate(token, business="buy", action="market_buy"),
                 BypassBlocked))
    # 单次使用
    clock[0] = 1000.0
    ok = auth.issue(operation_id="op2", business="buy", action="market_buy")
    auth.validate(ok, business="buy", action="market_buy", consume=True)
    check("复用令牌拒绝",
          raises(lambda: auth.validate(ok, business="buy", action="market_buy"),
                 BypassBlocked))
    # 模式降级
    mode["value"] = "enforce"
    token3 = auth.issue(operation_id="op4", business="buy", action="market_buy")
    mode["value"] = "observe"
    check("签发后降级拒绝",
          raises(lambda: auth.validate(token3, business="buy", action="market_buy"),
                 BypassBlocked))
    check("OBSERVE 拒绝签发",
          raises(lambda: auth.issue(operation_id="op5", business="buy",
                                    action="market_buy"), BypassBlocked))
    # 无令牌 / 无 authority 默认拒绝
    check("无令牌 require 拒绝",
          raises(lambda: require_submit_token(auth, business="buy",
                                              action="market_buy"), BypassBlocked))
    check("无 authority 默认拒绝",
          raises(lambda: require_submit_token(None, business="buy",
                                              action="market_buy"), BypassBlocked))
    # dry-run 无需令牌，但真实必须令牌
    check("dry-run 无需令牌放行",
          require_submit_token(None, business="buy", action="market_buy",
                               dry_run=True) is None)
    # auto_issue 仅测试
    test_auth = SubmitAuthority(mode_provider=lambda: "enforce", real_enabled=True,
                                auto_issue=True)
    with test_auth.authorized(operation_id="op6", business="buy", action="market_buy"):
        tok = require_submit_token(test_auth, business="buy", action="market_buy")
        check("auto_issue 仅测试路径可用", tok is not None and tok.used)


def test_tool_default_deny() -> None:
    reset_authority()
    for site, path, target in (
            ("T01", "tools/buy_coolant.py", "nav.io.click(0.851"),
            ("T02", "tools/sell_ttv.py", "io.click(0.683"),
            ("T03", "tools/sell_verify_one.py", "io.click(*LIST_BTN")):
        text = (ROOT / path).read_text(encoding="utf-8")
        check(f"{site} 默认 dry_run=False", "dry_run=False" in text)
        check(f"{site} 捕获 BypassBlocked", "except BypassBlocked" in text)
        check(f"{site} guard 先于点击",
              text.index("guard_legacy_submit(") < text.index(target),
              path)
        check(f"{site} 无 CLI 强制放行开关",
              "--force-submit" not in text and "allow_real=True" not in text)
        check(f"{site} 真实无 authority 拒绝",
              raises(lambda: submit_guard.guard_legacy_submit(site, "buy", "market_buy",
                                                              dry_run=False), BypassBlocked))
    check("buy_coolant 默认拒绝退出码 5", "return 5" in
          (ROOT / "tools/buy_coolant.py").read_text(encoding="utf-8"))


def test_bus_default_deny() -> None:
    reset_authority()
    read_only = {"status", "shot", "cap", "screen_cap", "stop", "wait_game"}
    for cmd in sorted(read_only):
        try:
            submit_guard.guard_bus_action(cmd)
            ok = True
        except Exception:  # noqa: BLE001
            ok = False
        check(f"只读总线命令放行: {cmd}", ok)
    for cmd in ("click", "key", "wheel", "screen_click", "key_text", "drag"):
        check(f"动作总线命令默认拒绝: {cmd}",
              raises(lambda c=cmd: submit_guard.guard_bus_action(c), BypassBlocked))
    for site, path in (("B01", "tools/live_agent.py"), ("B02", "tools/live_drive.py"),
                       ("B03", "tools/live_cli.py"), ("B04", "tools/screen_click.py")):
        text = (ROOT / path).read_text(encoding="utf-8")
        check(f"{site} 有总线守卫", "guard_bus_action(" in text)
        check(f"{site} 捕获 BypassBlocked", "except BypassBlocked" in text)
    check("live_agent 阻断返回 blocked",
          '"blocked": True' in (ROOT / "tools/live_agent.py").read_text(encoding="utf-8"))


def test_no_real_enabled_production() -> None:
    """默认值必须是安全的：真实提交只能由 live 双开关显式打开。"""
    check("默认配置 dry_run=True", config_mod.DEFAULTS["automation"]["dry_run"] is True)
    check("默认配置 live_trading=False",
          config_mod.DEFAULTS["safety"]["live_trading"] is False)
    check("默认配置下 live_enabled=False",
          config_mod.live_enabled(config_mod.DEFAULTS) is False)
    check("只开 live_trading 不算实战",
          config_mod.live_enabled({"automation": {"dry_run": True},
                                   "safety": {"live_trading": True}}) is False)
    check("只关 dry_run 不算实战",
          config_mod.live_enabled({"automation": {"dry_run": False},
                                   "safety": {"live_trading": False}}) is False)
    check("双开关才是实战",
          config_mod.live_enabled({"automation": {"dry_run": False},
                                   "safety": {"live_trading": True}}) is True)
    gui = (ROOT / "src" / "dfauto" / "gui.py").read_text(encoding="utf-8")
    check("GUI 实战升级受 live 控制", "live=bool(self.live)" in gui)
    gui_sup = (ROOT / "src" / "dfauto" / "gui_supervisor.py").read_text(encoding="utf-8")
    check("GUI builder 真实权限跟随 live", "real_enabled=live" in gui_sup)
    check("GUI builder dry-run 跟随 live", "dry_run=not live" in gui_sup)
    # 生产代码不得 auto_issue=True（仅 tests/ 允许）
    bad = []
    for p in (ROOT / "src").rglob("*.py"):
        if p.name == "submit_guard.py":
            continue
        tree = ast.parse(p.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func
                name = fn.id if isinstance(fn, ast.Name) else getattr(fn, "attr", "")
                if name == "SubmitAuthority":
                    for kw in node.keywords:
                        if (kw.arg == "auto_issue"
                                and isinstance(kw.value, ast.Constant)
                                and kw.value.value is True):
                            bad.append(f"{p.relative_to(ROOT).as_posix()}:{node.lineno}")
    check("生产源码无 auto_issue=True", not bad, str(bad))
    from dfauto.supervisor.modes import SupervisorMode as _SM
    check("GUI 模式白名单无 ENFORCE", _SM.ENFORCE not in GUI_MODES)


def test_gui_start_decision() -> None:
    from dfauto.supervisor.modes import SupervisorMode
    d = decide_gui_start(mode=SupervisorMode.OFF, dry_run=True)
    check("GUI OFF 拒绝 F9", not d.allowed)
    d = decide_gui_start(mode=SupervisorMode.OBSERVE, dry_run=True)
    check("GUI OBSERVE+dry-run 允许 F9", d.allowed, d.reason)
    check("GUI 禁止真实 dry_run=False",
          not decide_gui_start(mode=SupervisorMode.OBSERVE, dry_run=False).allowed)
    check("GUI 禁止 ENFORCE",
          not decide_gui_start(mode=SupervisorMode.ENFORCE, dry_run=True).allowed)
    check("安全锁未解除拒绝",
          not decide_gui_start(mode=SupervisorMode.OBSERVE, dry_run=True,
                               runtime_locked=True).allowed)
    check("双执行器拒绝",
          not decide_gui_start(mode=SupervisorMode.OBSERVE, dry_run=True,
                               already_running=True).allowed)


def test_ledger_single_source() -> None:
    # 静态：仅一个 SafetyLedger 类定义
    defs = []
    for p in (ROOT / "src").rglob("*.py"):
        tree = ast.parse(p.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == "SafetyLedger":
                defs.append(p.relative_to(ROOT).as_posix())
    check("唯一 SafetyLedger 实现", defs == ["src/dfauto/supervisor/safety_ledger.py"],
          str(defs))
    # 旧业务文件不得自建预算/权限旁路
    bad = []
    for rel in ("flows.py", "sellflow.py", "automation.py"):
        p = ROOT / "src" / "dfauto" / rel
        if p.exists() and "SafetyLedger" in p.read_text(encoding="utf-8",
                                                        errors="replace"):
            bad.append(rel)
    check("旧业务不自行实现 SafetyLedger", not bad, str(bad))


def main() -> int:
    test_single_authority()
    test_registry_wired()
    test_src_guard_placement()
    test_guard_semantics()
    test_tool_default_deny()
    test_bus_default_deny()
    test_no_real_enabled_production()
    test_gui_start_decision()
    test_ledger_single_source()
    reset_authority()
    print(f"[test_stage5e_submit_guard] pass={len(PASS)} fail={len(FAIL)}")
    for f in FAIL:
        print("  FAIL:", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
