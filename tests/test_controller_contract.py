"""Controller 协议契约 + 导航试点（阶段 1）.

目的：证明 Fake / FastAgent / LegacySession 三种后端在统一协议下行为一致
（capture 返回 BGR 客户区 ndarray；click/key/wheel 可调用；health/metrics 结构一致），
并用 Navigator.locate() 的**纯离线**试点验证 Controller 抽象没有改变导航识别逻辑
（准入建议 §11 的纵向试点：使用固定文本行夹具，不启动游戏/真实 Agent）。

用法: python tests/test_controller_contract.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.controller import (  # noqa: E402
    Controller, FakeBus, FakeController, FastAgentController, LegacySessionController,
)
from dfauto.controller.fast import FastAgentController as FastCtl  # noqa: E402
from dfauto.uinav import Navigator  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if (detail and not ok) else ""))


# ---------------------------------------------------------------- 三个后端
def make_fast(tmp: Path) -> FastCtl:
    bus = FakeBus()
    img = np.full((40, 60, 3), 9, dtype=np.uint8)
    cv2 = __import__("cv2")
    cap_path = tmp / "cap.png"

    def _screen_cap(rec):
        cv2.imwrite(str(cap_path), img)
        return {"ok": True, "shot": str(cap_path)}

    bus.respond("screen_cap", responder=_screen_cap)
    bus.respond("status", {"ok": True, "game": {"client": [0, 0, 60, 40], "foreground": True}})
    for cmd in ("screen_click", "key", "wheel"):
        bus.respond(cmd, {"ok": True})
    return FastAgentController(bus, window_probe=lambda: {"alive": True, "foreground": True,
                                                         "client": (0, 0, 60, 40)})


class _FakeWin:
    hwnd = 1

    def is_foreground(self) -> bool:
        return True

    def foreground(self) -> bool:
        return True

    def is_alive(self) -> bool:
        return True


class _FakeSession:
    dry_run = False
    win = _FakeWin()

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def shot(self):
        from types import SimpleNamespace
        return SimpleNamespace(img=np.full((40, 60, 3), 7, dtype=np.uint8))

    def click_norm(self, nx, ny):
        self.calls.append(("click", nx, ny))

    def press(self, key):
        self.calls.append(("press", key))

    def scroll(self, notches, at):
        self.calls.append(("scroll", notches, at))

    def ensure_window(self) -> bool:
        return True


CHECK_KEYS = {"backend", "ok", "agent_alive", "window_ok", "foreground", "last_error"}
METRIC_KEYS = {"captures", "clicks", "keys", "wheels", "errors", "backend"}


def main() -> int:
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        backends = {
            "fake": FakeController(frames=[np.full((40, 60, 3), 5, dtype=np.uint8)]),
            "fast": make_fast(tmp),
            "legacy": LegacySessionController(_FakeSession()),
        }

        for name, ctl in backends.items():
            check(f"[{name}] 实现 Controller 协议", isinstance(ctl, Controller))
            img = ctl.capture()
            check(f"[{name}] capture 返回 BGR ndarray",
                  isinstance(img, np.ndarray) and img.ndim == 3 and img.shape[2] == 3, str(getattr(img, "shape", None)))
            try:
                ctl.click(0.4, 0.6, wait=0.0)
                ctl.key("esc", wait=0.0)
                ctl.wheel(-3, (0.5, 0.5))
                ok = True
                detail = ""
            except Exception as exc:  # noqa: BLE001
                ok, detail = False, repr(exc)
            check(f"[{name}] click/key/wheel 可调用", ok, detail)
            h = ctl.health()
            check(f"[{name}] health 结构一致", CHECK_KEYS <= set(h), str(set(h)))
            m = ctl.metrics()
            check(f"[{name}] metrics 结构一致", METRIC_KEYS <= set(m), str(set(m)))
            check(f"[{name}] metrics 计数随调用增长",
                  m["captures"] >= 1 and m["clicks"] >= 1 and m["keys"] >= 1 and m["wheels"] >= 1,
                  str({k: m.get(k) for k in METRIC_KEYS}))

    # ---------------------------------------------------------------- 导航试点（离线）
    net = json.loads((ROOT / "data" / "ui_network.json").read_text(encoding="utf-8"))
    anchor = net.get("anchor", {})

    class FakeNavIO:
        def __init__(self) -> None:
            self.frames: list[list[dict]] = []

        def cap(self, tag: str = "nav"):
            return (self.frames.pop(0) if self.frames else []), ""

    def lines(*texts: str) -> list[dict]:
        return [{"text": t, "score": 0.9, "x": 0.5, "y": 0.5} for t in texts]

    io = FakeNavIO()
    nav = Navigator(io=io, verbose=False)
    check("Navigator 接受非 AgentIO 的 io（抽象接缝）", isinstance(nav.io, FakeNavIO))

    io.frames = [lines("行前备战", "显示装备")]
    name, hits = nav.locate()
    check("试点：大厅识别", name == "lobby", f"{name} hits={hits}")
    io.frames = [lines("技术中心", "制药台", "防具台")]
    name, hits = nav.locate()
    check("试点：特勤处识别", name == "specops", f"{name} hits={hits}")
    io.frames = [lines("上架数量")]
    name, hits = nav.locate()
    check("试点：交易行上架页识别", name == "tradehall_sell", f"{name} hits={hits}")
    io.frames = [[]]
    check("试点：空画面无法定位", nav.locate() == (None, 0))

    failed = [c for c in CHECKS if not c[1]]
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    if failed:
        print("FAILED:", [c[0] for c in failed])
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
