"""环境自检：一条命令确认"能不能跑"。

用法:
    python tools/verify_env.py

检查项：
  1. Python / 关键依赖版本
  2. 是否以管理员运行（自动化键鼠的必要条件）
  3. 游戏窗口是否找到、客户区尺寸、是否完全在屏幕内
  4. 截屏 + OCR 是否可用（并给出耗时）
  5. 行情接口是否可用（zxfps）
  6. 计划器 / GUI 模块是否就绪
  7. 配置与数据文件是否齐全
"""
from __future__ import annotations

import importlib
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

OK = "[OK]  "
WARN = "[WARN]"
FAIL = "[FAIL]"


def line(tag: str, msg: str) -> None:
    print(f"{tag} {msg}")


def check_python() -> None:
    line(OK if sys.version_info >= (3, 10) else FAIL, f"Python {sys.version.split()[0]} ({sys.executable})")
    for mod, want in [("numpy", None), ("cv2", None), ("onnxruntime", None),
                      ("rapidocr_onnxruntime", None), ("PIL", None), ("yaml", None), ("requests", None)]:
        try:
            m = importlib.import_module(mod)
            ver = getattr(m, "__version__", "?")
            line(OK, f"{mod} {ver}")
        except Exception as exc:  # noqa: BLE001
            line(FAIL, f"{mod} 导入失败: {exc}")


def check_admin() -> None:
    try:
        import ctypes
        is_admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        is_admin = False
    if is_admin:
        line(OK, "管理员权限：是（可以发送键鼠）")
    else:
        line(WARN, "管理员权限：否 —— 截图/行情/计划可用，但自动化点击会被 Windows UIPI 拦截！"
                   " 请用 启动.bat 以管理员重启")


def check_window() -> None:
    from dfauto import winio

    win = winio.find_game_window()
    if not win:
        line(FAIL, "未找到游戏窗口《三角洲行动》——请先打开游戏（窗口化）")
        return
    vx, vy, vw, vh = winio.virtual_screen()
    l, t, r, b = win.rect()
    line(OK, f"游戏窗口：{win.title!r} pid={win.pid} 客户区={win.client_size()} 前台={win.is_foreground()}")
    if r > vx + vw or b > vy + vh:
        line(WARN, f"窗口超出屏幕（{l},{t},{r},{b} vs 屏幕 {vw}x{vh}）：右侧截图会是黑边、点击可能错位，"
                   f"请把游戏窗口往左上拖动")
    else:
        line(OK, "窗口完全在屏幕内")
    if win.client_size()[0] < 800:
        line(WARN, f"客户区较窄（{win.client_size()}），960x540 实测可用；若识别差可放大窗口到 1600x900")


def check_capture_ocr() -> None:
    from dfauto.ocr import Ocr
    from dfauto import winio

    win = winio.find_game_window()
    if not win:
        line(WARN, "跳过截图/OCR（无游戏窗口）")
        return
    t0 = time.perf_counter()
    img = winio.capture_window_np(win)
    t1 = time.perf_counter()
    line(OK, f"截屏 {img.shape[1]}x{img.shape[0]} 耗时 {(t1 - t0) * 1000:.0f} ms")
    try:
        ocr = Ocr()
        t2 = time.perf_counter()
        lines = ocr.read(img)
        t3 = time.perf_counter()
        line(OK, f"OCR 命中 {len(lines)} 行，耗时 {(t3 - t2) * 1000:.0f} ms（首次含模型加载）")
        if lines:
            sample = " / ".join(ln.text for ln in lines[:6])
            line(OK, f"识别样例：{sample}")
    except Exception as exc:  # noqa: BLE001
        line(FAIL, f"OCR 失败: {exc}")


def check_market() -> None:
    try:
        from dfauto.market import zxfps_client as z
        t0 = time.perf_counter()
        rows = z.fetch_craft_profit(2)
        line(OK, f"zxfps 行情可用：工作台制造条目 {len(rows)} 条，耗时 {(time.perf_counter() - t0):.1f}s")
        top = max(rows, key=lambda r: r.get("price_hour") or 0)
        line(OK, f"当前工作台时利第一：{top.get('name')} {top.get('price_hour'):,}/h")
    except Exception as exc:  # noqa: BLE001
        line(WARN, f"zxfps 行情不可用（{type(exc).__name__}: {exc}）；可改用备用源 moligod/kkrb")


def check_modules() -> None:
    for mod, name in [("dfauto.planner", "计划器"), ("dfauto.market", "行情层"),
                      ("dfauto.automation", "自动化"), ("dfauto.flows", "游戏流程"),
                      ("dfauto.gui", "GUI"), ("dfauto.session", "会话")]:
        try:
            importlib.import_module(mod)
            line(OK, f"{name}（{mod}）就绪")
        except Exception as exc:  # noqa: BLE001
            line(WARN, f"{name}（{mod}）不可用：{type(exc).__name__}: {exc}")


def check_files() -> None:
    for rel in ["config/config.yaml", "data/recipes.json", "data/exchanges.json",
                "src/dfauto/anchors.py", "src/dfauto/ui_map.py", "启动.bat"]:
        p = ROOT / rel
        line(OK if p.exists() else FAIL, f"文件 {rel} {'存在' if p.exists() else '缺失'}")


def main() -> int:
    print("=" * 70)
    print(f"DFAuto 环境自检  {time.strftime('%Y-%m-%d %H:%M:%S')}  根目录 {ROOT}")
    print("=" * 70)
    check_python()
    print("-" * 70)
    check_admin()
    print("-" * 70)
    check_window()
    print("-" * 70)
    check_capture_ocr()
    print("-" * 70)
    check_market()
    print("-" * 70)
    check_modules()
    print("-" * 70)
    check_files()
    print("=" * 70)
    print("提示：首次使用请保持『干跑』，确认日志识别正常后再实跑。风险自负，详见 docs/使用说明.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
