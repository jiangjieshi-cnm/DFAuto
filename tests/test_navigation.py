"""统一导航层离线测试：三态识别、精确入口、1600x900 真实截图。

用法: python tests/test_navigation.py
不启动游戏，不发送任何键鼠输入。
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.navigation import (  # noqa: E402
    LOBBY, SPECOPS_3D, SPECOPS_HUB, UNKNOWN,
    NavigationService, find_exact, recognize,
)
from dfauto.ocr import TextLine  # noqa: E402


def line(text: str, nx: float, ny: float, score: float = 0.99) -> TextLine:
    w, h = 1600, 900
    x, y = nx * w, ny * h
    return TextLine(text, score, (x - 20, y - 10, x + 20, y + 10))


TOP_ENTRY = [line(t, 0.10 + i * 0.07, 0.0509) for i, t in enumerate(
    ("仓库", "特战干员", "部门", "交易行", "特勤处", "改枪台"))]
TOP_ENTRY.append(line("行前备战", 0.10, 0.95))


class FakeSession:
    def __init__(self, lines, size=(1600, 900)):
        self.lines = lines
        self._frame = SimpleNamespace(size=size)
        self.clicks: list[tuple[float, float, str]] = []

    def read(self, force: bool = False):
        return self.lines

    def click_norm(self, nx: float, ny: float, tag: str = "") -> None:
        self.clicks.append((nx, ny, tag))

    def _emit(self, *args, **kwargs) -> None:
        pass


CHECKS: list[tuple[str, object]] = []


def check(name: str, cond: bool) -> None:
    CHECKS.append((name, bool(cond)))
    print(f"{'PASS' if cond else 'FAIL'} {name}")


def main() -> int:
    r3d = recognize([line("开始游戏", 0.506, 0.914)], width=1600, height=900)
    check("下半屏开始游戏判为 3D", r3d.state == SPECOPS_3D)

    r3d_aux = recognize([line("开始游戏", 0.506, 0.914), line("表情", 0.976, 0.909)],
                        width=1600, height=900)
    check("表情辅助证据可用", r3d_aux.state == SPECOPS_3D and r3d_aux.confidence > r3d.confidence)

    rlobby = recognize(TOP_ENTRY, width=1600, height=900)
    check("顶栏开始游戏+6正向词判为大厅", rlobby.state == LOBBY)

    rconflict = recognize([line("开始游戏", 0.506, 0.914)] + TOP_ENTRY,
                          width=1600, height=900)
    check("3D与大厅正向词冲突时判 unknown", rconflict.state == UNKNOWN)

    rhub = recognize([line("技术中心", 0.12, 0.25), line("防具台", 0.30, 0.57),
                      line("军需处", 0.30, 0.10), line("进入特勤处", 0.865, 0.831)],
                     width=1600, height=900)
    check("特勤处专属词判为 hub", rhub.state == SPECOPS_HUB and rhub.legacy == "specops_home")

    # 回归（2026-11-19 实机）：交易行页顶栏同样常驻「仓库/部门/交易行/改枪台」，
    # 不能因为 LAYER0 词命中就判成大厅，否则 _market_ensure 会反复点「交易行」并 nav_fail。
    market_lines = TOP_ENTRY + [
        line("购买", 0.11, 0.10), line("出售", 0.17, 0.10), line("交易记录", 0.26, 0.10),
        line("请输入想要查找的商品", 0.10, 0.19), line("我的收藏", 0.28, 0.18),
        line("可编程处理器", 0.28, 0.22), line("75,834", 0.26, 0.33),
    ]
    rmarket = recognize(market_lines, width=1600, height=900)
    check("交易行页（顶栏常驻）判为 market", rmarket.state == "market")

    check("精确匹配不命中进入特勤处",
          not find_exact([line("进入特勤处", 0.865, 0.831)], "特勤处", width=1600, height=900))
    check("精确匹配命中特勤处",
          bool(find_exact([line("特勤处", 0.439, 0.051)], "特勤处", width=1600, height=900)))

    # 2026-12-02 用户口径：顶栏入口只保留坐标点击，不再做 OCR 找字（原来 3 次整屏
    # OCR + invalidate 要 20-60 秒，命中率还极低）。判据改成"点没点、点在哪"。
    fake = FakeSession(TOP_ENTRY)
    nav = NavigationService(fake)
    check("大厅内顶栏走坐标点击", nav.click_top_entry("特勤处") and len(fake.clicks) == 1)
    check("坐标落在标定点",
          bool(fake.clicks) and abs(fake.clicks[0][0] - 0.4381) < 1e-6
          and abs(fake.clicks[0][1] - 0.0533) < 1e-6)

    fake3 = FakeSession([line("技术中心", 0.12, 0.25)])
    nav3 = NavigationService(fake3)
    check("不在大厅不盲点顶栏", not nav3.click_top_entry("特勤处") and not fake3.clicks)

    fake4 = FakeSession(TOP_ENTRY)
    nav4 = NavigationService(fake4)
    check("无校准坐标的入口被拒绝", not nav4.click_top_entry("仓库") and not fake4.clicks)

    shot = ROOT / "tests/fixtures/screens/specops_3d_1600x900.jpg"
    if shot.exists():
        try:
            import cv2
            from dfauto.ocr import Ocr
            img = cv2.imread(str(shot))
            lines = Ocr().read(img, scale=1.0)
            real = recognize(lines, width=img.shape[1], height=img.shape[0])
            check("1600x900 真实截图判为 3D", real.state == SPECOPS_3D)
        except Exception as exc:
            print(f"SKIP 真实截图 OCR 测试: {exc}")
    else:
        print("SKIP 真实截图不存在")

    failed = [name for name, ok in CHECKS if not ok]
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
