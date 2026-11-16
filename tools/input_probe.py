"""输入测试: 验证 SendInput 鼠标/键盘能否被游戏窗口接收.

用法: python tools/input_probe.py
产出: _shots/inp_*.png 与终端日志
"""
import sys
import time

sys.path.insert(0, r"D:\DELL\Documents\DFAuto\src")
from dfauto import winio  # noqa: E402
from PIL import Image  # noqa: E402

OUT = r"D:\DELL\Documents\DFAuto\_shots"


def snap(win, tag):
    img = winio.capture_window(win)
    img.save(f"{OUT}\\inp_{tag}.png")
    return img


def diff(a, b, tag):
    import numpy as np
    da = np.asarray(a.convert("RGB"), dtype=int)
    db = np.asarray(b.convert("RGB"), dtype=int)
    d = np.abs(da - db).sum(axis=2)
    ys, xs = (d > 24).nonzero()
    n = len(xs)
    print(f"  diff[{tag}] changed={n} ({100.0 * n / d.size:.2f}%)"
          + (f" bbox=({xs.min()},{ys.min()})-({xs.max()},{ys.max()})" if n else ""))


def main():
    win = winio.find_game_window()
    if not win:
        print("no game")
        return
    print("fg=", win.foreground(), "size=", win.client_size())
    time.sleep(0.4)
    before = snap(win, "before")

    # 1) 鼠标: 移到"研发部门" tab 并点击
    nx, ny = 327 / 960, 37 / 540
    x, y = win.client_to_screen(nx, ny)
    print("move to", (x, y))
    winio.move_human(x, y)
    time.sleep(0.2)
    print("  cursor after move:", winio.cursor_pos())
    winio._send(winio._mouse_input(0, 0, 0, winio.MOUSEEVENTF_LEFTDOWN))
    time.sleep(0.06)
    winio._send(winio._mouse_input(0, 0, 0, winio.MOUSEEVENTF_LEFTUP))
    time.sleep(1.0)
    after_mouse = snap(win, "after_mouse")
    diff(before, after_mouse, "mouse")

    # 2) 键盘: ESC
    print("key ESC")
    winio.key_tap("esc")
    time.sleep(1.0)
    after_key = snap(win, "after_key")
    diff(after_mouse, after_key, "key")


if __name__ == "__main__":
    main()
