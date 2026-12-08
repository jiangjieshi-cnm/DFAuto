"""阶段 5E（离线准备）测试：提交令牌/注册表/未接线静态检查；以及 L5 依赖边界。

注意：5E 的真实入口切换/旧链路封锁/GUI 接管**未执行**，本文件只验证离线守卫代码与注册表。
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.supervisor import (  # noqa: E402
    BypassBlocked, SubmitAuthority, SubmitSiteRegistry, current_token,
    require_submit_token,
)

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


def test_authority() -> None:
    clock = [1000.0]
    mode = {"value": "enforce"}
    auth = SubmitAuthority(mode_provider=lambda: mode["value"],
                           real_enabled=True, clock=lambda: clock[0])
    # OFF/OBSERVE 拒绝
    mode["value"] = "off"
    check("OFF 拒绝签发令牌",
          raises(lambda: auth.issue(operation_id="op1", business="buy",
                                    action="market_buy"), BypassBlocked))
    mode["value"] = "observe"
    check("OBSERVE 拒绝签发令牌",
          raises(lambda: auth.issue(operation_id="op1", business="buy",
                                    action="market_buy"), BypassBlocked))
    mode["value"] = "enforce"
    tok = auth.issue(operation_id="op1", business="buy", action="market_buy", ttl=10)
    check("ENFORCE 可签发", tok.operation_id == "op1" and not tok.used)
    check("令牌作用域校验", auth.validate(tok, business="buy",
                                          action="market_buy") is tok)
    check("作用域不匹配拒绝",
          raises(lambda: auth.validate(tok, business="sell", action="market_sell"),
                 BypassBlocked))
    check("缺令牌拒绝",
          raises(lambda: auth.validate(None, business="buy", action="market_buy"),
                 BypassBlocked))
    # 单次使用
    auth.validate(tok, business="buy", action="market_buy", consume=True)
    check("令牌复用拒绝",
          raises(lambda: auth.validate(tok, business="buy", action="market_buy"),
                 BypassBlocked))
    # 过期
    tok2 = auth.issue(operation_id="op2", business="buy", action="market_buy", ttl=5)
    clock[0] += 6
    check("令牌过期拒绝",
          raises(lambda: auth.validate(tok2, business="buy", action="market_buy"),
                 BypassBlocked))
    # 签发后模式降级 → 拒绝
    tok3 = auth.issue(operation_id="op3", business="buy", action="market_buy")
    mode["value"] = "observe"
    check("签发后降级拒绝",
          raises(lambda: auth.validate(tok3, business="buy", action="market_buy"),
                 BypassBlocked))
    # real_enabled=False 拒绝
    mode["value"] = "enforce"
    auth2 = SubmitAuthority(mode_provider=lambda: "enforce", real_enabled=False)
    check("real_enabled=False 拒绝签发",
          raises(lambda: auth2.issue(operation_id="op4", business="buy",
                                     action="market_buy"), BypassBlocked))
    # 上下文管理 + require_submit_token
    auth3 = SubmitAuthority(mode_provider=lambda: "enforce", real_enabled=True)
    with auth3.authorized(operation_id="op5", business="buy", action="market_buy"):
        check("上下文令牌可见", current_token() is not None
              and current_token().operation_id == "op5")
        tok4 = require_submit_token(auth3, business="buy", action="market_buy")
        check("require_submit_token 消费令牌", tok4.used)
    check("上下文退出后无令牌", current_token() is None)
    check("无令牌 require 拒绝",
          raises(lambda: require_submit_token(auth3, business="buy",
                                              action="market_buy"), BypassBlocked))


def test_registry() -> None:
    reg = SubmitSiteRegistry()
    reg.validate()
    check("注册表校验通过", len(reg.sites) >= 16, str(len(reg.sites)))
    check("包含 src 提交点", len(reg.by_file("src/dfauto/flows.py")) == 7)
    check("包含 sellflow 提交点", len(reg.by_file("src/dfauto/sellflow.py")) == 2)
    check("包含工具提交点", any(s.kind == "tool_submit" for s in reg.sites))
    check("包含总线动作", any(s.kind == "bus_action" for s in reg.sites))
    check("全部接线（wired=True）", len(reg.unwired()) == 0)
    check("按文件查找", any(s.symbol == "SellFlow.submit_listing"
                           for s in reg.by_file("src/dfauto/sellflow.py")))
    check("未注册提交点拒绝",
          raises(lambda: reg.ensure_registered("src/dfauto/flows.py",
                                               "NotASubmit"), ValueError))


def test_no_production_wiring() -> None:
    # 旧文件不得引用 supervisor/legacy_guard（5E 未接线）
    # 5E 授权后：GUI/统一守卫/Builder 是仅有的三处可引用 5E 符号的旧文件；
    # 阶段 6 scheduler.py 是新的 Plan→Task→Runtime 编排边界，显式加入白名单；
    # 2026-11-22 custom_exec.py 是「自定义决策层清单 → Task」的同类编排边界
    #   （只读 data/custom_layer_plan.json 调 converter.plan_to_tasks，
    #     不点界面、不碰提交点，真正执行仍走 adapter→Services）；
    # 其余旧业务文件仍不得直接依赖 Supervisor（防止绕过 Services）。
    # 2026-11-23 resident.py：常驻循环本体（原 tools/custom_loop.py 搬进包内，
    #   GUI「常驻循环」按钮与命令行共用）。它开工走的是 gui_supervisor.
    #   build_gui_supervisor 这条已授权入口，不自己拼 Task/Runtime；
    #   搬家前它在 tools/ 下，扫描范围外，所以一直没被列入白名单。
    allowed = {"gui.py", "gui_supervisor.py", "submit_guard.py", "scheduler.py",
               "custom_exec.py", "resident.py"}
    bad = []
    for p in (ROOT / "src").rglob("*.py"):
        if "supervisor" in p.parts or p.name in allowed:
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        if "supervisor" in text or "legacy_guard" in text or "require_submit_token" in text:
            bad.append(p.relative_to(ROOT).as_posix())
    check("仅授权文件引用 5E 入口（无其它直接依赖）", not bad, str(bad))
    # supervisor 模块不得直接 import L0/legacy
    forbidden = ("controller", "fastio", "session", "flows", "sellflow", "gui",
                 "automation", "uinav", "perception", "winio", "pyautogui", "tools")
    bad_imports = []
    services_importers = []
    for p in (ROOT / "src" / "dfauto" / "supervisor").glob("*.py"):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            mods = []
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                mods = [node.module]
            for mod in mods:
                if mod == "dfauto.services" or mod.startswith("dfauto.services."):
                    services_importers.append(p.name)
                if mod.startswith("dfauto."):
                    rest = mod[len("dfauto."):]
                    if any(rest == f or rest.startswith(f + ".") for f in forbidden):
                        bad_imports.append(f"{p.name}:{mod}")
    check("supervisor 不导入 L0/legacy/tools", not bad_imports, str(bad_imports))
    check("仅 adapter.py 导入 services",
          sorted(set(services_importers)) == ["adapter.py"], str(set(services_importers)))
    # 不得出现键鼠/旧业务符号（AST 引用；docstring/注册表字符串不算调用）
    forbidden_names = {"GameSession", "GameFlows", "SellFlow", "winio", "pyautogui"}
    forbidden_attrs = {"click_norm", "click_text", "key_tap", "click", "key", "wheel",
                       "submit_listing"}
    bad_sym = []
    for p in (ROOT / "src" / "dfauto" / "supervisor").glob("*.py"):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id in forbidden_names:
                bad_sym.append(f"{p.name}:{node.id}")
            if isinstance(node, ast.Attribute) and node.attr in forbidden_attrs:
                bad_sym.append(f"{p.name}:attr.{node.attr}")
    check("supervisor 无键鼠/legacy 调用符号", not bad_sym, str(set(bad_sym)))


def main() -> int:
    test_authority()
    test_registry()
    test_no_production_wiring()
    print(f"[test_supervisor_legacy_guard] pass={len(PASS)} fail={len(FAIL)}")
    for f in FAIL:
        print("  FAIL:", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
