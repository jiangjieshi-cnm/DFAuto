# -*- coding: utf-8 -*-
"""架构审计统计（只读）：代码规模、双栈分布、工具引用面。"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "dfauto"
TOOLS = ROOT / "tools"


def lines(p: Path) -> int:
    return len(p.read_text(encoding="utf-8", errors="ignore").splitlines())


def main() -> int:
    src_files = sorted(SRC.glob("*.py"))
    tool_files = sorted(TOOLS.glob("*.py"))
    tot_src = sum(lines(p) for p in src_files)
    tot_tools = sum(lines(p) for p in tool_files)
    print(f"src/dfauto: {len(src_files)} 文件 {tot_src} 行")
    print(f"tools:      {len(tool_files)} 文件 {tot_tools} 行")
    for p in src_files:
        print(f"  {p.name:14s} {lines(p):5d}")
    new_mods = ("fastio", "uinav", "sellflow")
    old_mods = ("GameSession", "GameFlows", "from dfauto.session", "from dfauto.flows", "AgentIO")
    c_new = c_old = c_both = 0
    for p in tool_files:
        s = p.read_text(encoding="utf-8", errors="ignore")
        hn = any(m in s for m in new_mods)
        ho = any(m in s for m in old_mods)
        c_new += int(hn)
        c_old += int(ho)
        c_both += int(hn and ho)
    print(f"tools 引用新栈(fastio/uinav/sellflow): {c_new}")
    print(f"tools 引用旧栈(GameSession/GameFlows/AgentIO): {c_old}")
    print(f"tools 同时引用两栈: {c_both}")
    new_lines = sum(lines(SRC / f) for f in ("fastio.py", "uinav.py", "sellflow.py"))
    print(f"新栈三模块 {new_lines} 行 ({new_lines / tot_src * 100:.1f}% of src)")
    legacy = ("app.py", "gui.py", "flows.py", "planner.py", "automation.py", "session.py",
              "safety.py", "anchors.py", "ammo.py", "models.py", "ui_map.py", "windows.py",
              "templates.py", "vision.py")
    leg = sum(lines(SRC / f) for f in legacy)
    print(f"旧业务/GUI栈 {leg} 行 ({leg / tot_src * 100:.1f}% of src)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
