"""深度诊断: 输入注入为何不生效 (进程完整性 / 前台窗口 / ACE) .

用法: python tools/diag_input.py
"""
import ctypes
import ctypes.wintypes as wt
import sys
import time

sys.path.insert(0, r"D:\DELL\Documents\DFAuto\src")
from dfauto import winio  # noqa: E402

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
u32 = ctypes.WinDLL("user32", use_last_error=True)
adv = ctypes.WinDLL("advapi32", use_last_error=True)

TOKEN_QUERY = 0x0008
TokenIntegrityLevel = 25


def integrity_of(pid: int) -> str:
    h = k32.OpenProcess(0x1000, False, pid)
    if not h:
        return "OpenProcess失败"
    try:
        tok = wt.HANDLE()
        if not adv.OpenProcessToken(h, TOKEN_QUERY, ctypes.byref(tok)):
            return "OpenProcessToken失败"
        try:
            size = wt.DWORD(0)
            adv.GetTokenInformation(tok, TokenIntegrityLevel, None, 0, ctypes.byref(size))
            buf = ctypes.create_string_buffer(size.value)
            if not adv.GetTokenInformation(tok, TokenIntegrityLevel, buf, size.value, ctypes.byref(size)):
                return "GetTokenInformation失败"
            sid_ptr = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
            strbuf = ctypes.c_void_p()
            adv.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
            adv.ConvertSidToStringSidW.restype = wt.BOOL
            if not adv.ConvertSidToStringSidW(ctypes.c_void_p(sid_ptr), ctypes.byref(strbuf)):
                return "ConvertSid失败"
            sid = ctypes.wstring_at(strbuf.value)
            k32.LocalFree(strbuf)
            return sid
        finally:
            k32.CloseHandle(tok)
    finally:
        k32.CloseHandle(h)


def probe(tag: str) -> None:
    print(f"--- {tag} ---")
    print(" cursor before:", winio.cursor_pos())
    ok = u32.SetCursorPos(500, 400)
    print(" SetCursorPos(500,400) ->", bool(ok), "err=", ctypes.get_last_error())
    time.sleep(0.1)
    print(" cursor after :", winio.cursor_pos())
    winio.move_to(700, 450)
    time.sleep(0.1)
    print(" after SendInput move:", winio.cursor_pos())


def main() -> None:
    me = k32.GetCurrentProcessId()
    game = winio.find_game_window()
    print("our pid", me, "integrity", integrity_of(me))
    if game:
        print("game pid", game.pid, "integrity", integrity_of(game.pid), "title", repr(game.title))
    edge = None
    for w in winio.iter_windows():
        if "DeepSeek" in w.title:
            edge = w
            break
    if edge:
        print("browser window:", edge.hwnd, edge.title)

    if game and game.foreground():
        probe("GAME 前台")
    if edge:
        print("foreground browser ->", edge.foreground())
        time.sleep(0.3)
        probe("BROWSER 前台")
    else:
        print("browser window not found")


if __name__ == "__main__":
    main()
