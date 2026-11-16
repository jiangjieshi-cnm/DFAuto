"""测试: 最大化/还原 游戏窗口, 对比截图尺寸与 OCR 友好度."""
import sys
import time

sys.path.insert(0, r"D:\DELL\Documents\DFAuto\src")
from dfauto import winio  # noqa: E402

OUT = r"D:\DELL\Documents\DFAuto\_shots"


def main() -> None:
    win = winio.find_game_window()
    if not win:
        print("no game")
        return
    print("before: rect=", win.rect(), "client=", win.client_size(), "fg=", win.is_foreground())
    win.foreground()
    time.sleep(0.3)
    win.maximize(True)
    time.sleep(1.5)
    print("maximized: rect=", win.rect(), "client=", win.client_size())
    img = winio.capture_window(win)
    img.save(OUT + r"\max_client.png")
    print("saved max_client.png", img.size)
    win.maximize(False)
    time.sleep(1.2)
    print("restored: rect=", win.rect(), "client=", win.client_size())
    img2 = winio.capture_window(win)
    img2.save(OUT + r"\restored_client.png")
    print("saved restored_client.png", img2.size)


if __name__ == "__main__":
    main()
