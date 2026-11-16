"""探测: 游戏窗口几何 + 截屏速度 + (可选) 点击测试.

用法:
    python tools/probe_game.py            # 只截图
    python tools/probe_game.py click x y  # 归一化坐标点击后截图
"""
import sys
import time

sys.path.insert(0, r"D:\DELL\Documents\DFAuto\src")

from dfauto import winio  # noqa: E402

OUT = r"D:\DELL\Documents\DFAuto\_shots"


def main() -> None:
    win = winio.find_game_window()
    if not win:
        print("GAME WINDOW NOT FOUND")
        return
    print("hwnd=%s pid=%s title=%r exe=%r" % (win.hwnd, win.pid, win.title, win.exe))
    print("window_rect=", win.rect())
    print("client_rect=", win.client_rect(), "size=", win.client_size())
    print("foreground=", win.is_foreground(), "alive=", win.is_alive())
    print("screen=", winio.virtual_screen())

    win.foreground()
    time.sleep(0.5)
    print("foreground_after=", win.is_foreground(), "cursor=", winio.cursor_pos())

    t0 = time.perf_counter()
    for i in range(5):
        img = winio.capture_window(win)
    dt = (time.perf_counter() - t0) / 5
    print("capture size=%s avg=%.1f ms" % (img.size, dt * 1000))
    img.save(OUT + r"\client.png")
    print("saved client.png")

    if len(sys.argv) >= 4 and sys.argv[1] == "click":
        nx, ny = float(sys.argv[2]), float(sys.argv[3])
        x, y = win.client_to_screen(nx, ny)
        print("click normalized=(%.4f,%.4f) -> screen=(%d,%d)" % (nx, ny, x, y))
        winio.click_at(x, y)
        time.sleep(0.8)
        winio.capture_window(win).save(OUT + r"\client_after_click.png")
        print("saved client_after_click.png")


if __name__ == "__main__":
    main()
