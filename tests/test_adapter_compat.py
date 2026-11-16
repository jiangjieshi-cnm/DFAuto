"""旧接口兼容性测试（阶段 1）.

验证 `FastAgentIO` / `uinav.AgentIO` 在迁移后：
  * 公共方法签名与旧版一致（inspect.signature 快照断言）；
  * 正式具备 Controller 协议方法（capture/foreground/health/metrics）；
  * FastAgentIO 的 L0 能力确由 FastAgentController 提供（FakeBus 注入，不发真实命令）；
  * `tools/live_cli.py` CLI 仍可运行（--help 冒烟）；
  * Controller 不依赖 tools（反向依赖检查由 stage1_accept.py 复核）。

用法: python tests/test_adapter_compat.py
"""
from __future__ import annotations

import inspect
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from dfauto.controller import Controller, FakeBus  # noqa: E402
from dfauto.controller.fast import FastAgentController  # noqa: E402
from dfauto.fastio import FastAgentIO  # noqa: E402
from dfauto.uinav import AgentIO  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if (detail and not ok) else ""))


def sig(obj) -> str:
    return str(inspect.signature(obj))


def make_io(tmp: Path, *, screen_ok=True) -> FastAgentIO:
    bus = FakeBus()
    img = np.full((100, 120, 3), 3, dtype=np.uint8)
    cap_path = tmp / "cap.png"

    def _screen_cap(rec):
        cv2.imwrite(str(cap_path), img)
        return {"ok": True, "shot": str(cap_path)}

    bus.respond("screen_cap", responder=_screen_cap) if screen_ok else bus.respond(
        "screen_cap", {"ok": False, "error": "no shot"})
    bus.respond("status", {"ok": True, "game": {"client": [0, 0, 120, 100], "foreground": True}})
    for cmd in ("screen_click", "key", "wheel"):
        bus.respond(cmd, {"ok": True})
    ctl = FastAgentController(bus, window_probe=lambda: {"alive": True, "foreground": True,
                                                         "client": (0, 0, 120, 100)})
    return FastAgentIO(controller=ctl)


def main() -> int:
    # ---------------- 公共签名快照（迁移前 fastio.py / uinav.py 的签名）
    check("FastAgentIO.__init__(tag, controller=None) 兼容",
          sig(FastAgentIO.__init__) == "(self, tag: 'str' = 'fast', controller: 'FastAgentController | None' = None) -> 'None'",
          sig(FastAgentIO.__init__))
    check("FastAgentIO.shot(save=False) 不变", sig(FastAgentIO.shot) == "(self, save: 'bool' = False) -> 'np.ndarray | None'",
          sig(FastAgentIO.shot))
    check("FastAgentIO.click(nx,ny,wait=0.35,human=False) 不变",
          "nx: 'float', ny: 'float', wait: 'float' = 0.35, human: 'bool' = False" in sig(FastAgentIO.click),
          sig(FastAgentIO.click))
    check("FastAgentIO.key(k,wait=0.35) 不变", "k: 'str', wait: 'float' = 0.35" in sig(FastAgentIO.key),
          sig(FastAgentIO.key))
    check("FastAgentIO.wheel(n,at,wait=0.4) 不变", "n: 'int', at: 'list[float]', wait: 'float' = 0.4" in sig(FastAgentIO.wheel),
          sig(FastAgentIO.wheel))

    # ---------------- FastAgentIO 协议适配 + L0 委托
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        io = make_io(tmp)
        check("FastAgentIO 实现 Controller 协议", isinstance(io, Controller))
        check("FastAgentIO 具备协议方法",
              all(callable(getattr(io, m, None)) for m in
                  ("capture", "click", "key", "wheel", "foreground", "health", "metrics")))
        img = io.shot()
        check("shot 经 Controller 返回客户区图", isinstance(img, np.ndarray) and img.shape == (100, 120, 3),
              str(getattr(img, "shape", None)))
        check("shot 记录 timings(screen_cap)", any(t["op"] == "screen_cap" for t in io.timings), str(io.timings[-2:]))
        check("rect 属性转发控制器", io.rect is not None, str(io.rect))
        io.click(0.5, 0.5, 0.0)
        io.key("esc", 0.0)
        io.wheel(-3, [0.5, 0.5], 0.0)
        check("click/key/wheel 记录 timings",
              {"click", "key", "wheel"} <= {t["op"] for t in io.timings}, str(io.timings[-3:]))
        check("capture() 协议方法可用", isinstance(io.capture(), np.ndarray))
        check("foreground() 协议方法可用", io.foreground() is True)
        h = io.health()
        check("health() 协议方法可用", {"agent_alive", "ok", "backend"} <= set(h), str(h))
        check("metrics() 协议方法可用", "timings" in io.metrics() and io.metrics()["captures"] >= 1)

        # shot 失败保持旧语义：返回 None（不抛异常）
        io_bad = make_io(tmp, screen_ok=False)
        check("shot 失败返回 None（旧语义）", io_bad.shot() is None)

    # ---------------- uinav.AgentIO 协议适配
    io_nav = AgentIO()
    check("AgentIO 实现 Controller 协议", isinstance(io_nav, Controller))
    check("AgentIO 具备协议方法",
          all(callable(getattr(io_nav, m, None)) for m in
              ("capture", "click", "key", "wheel", "foreground", "health", "metrics")))
    check("AgentIO 的协议 L0 委托 FastAgentController",
          type(io_nav._controller()).__name__ == "FastAgentController")
    check("AgentIO 保留 cap/click/double_click/key/wheel",
          all(callable(getattr(io_nav, m, None)) for m in
              ("cap", "click", "double_click", "key", "wheel")))

    # ---------------- live_cli CLI 冒烟（不发送命令）
    proc = subprocess.run([sys.executable, str(ROOT / "tools" / "live_cli.py"), "--help"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    check("tools/live_cli.py --help 可运行", proc.returncode == 0 and "usage" in (proc.stdout or "").lower(),
          f"rc={proc.returncode} err={proc.stderr[-200:]}")

    failed = [c for c in CHECKS if not c[1]]
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    if failed:
        print("FAILED:", [c[0] for c in failed])
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
