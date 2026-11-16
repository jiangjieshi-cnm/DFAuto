# -*- coding: utf-8 -*-
"""只读探测：能否以只读权限打开游戏进程（PROCESS_VM_READ），并尝试小范围读取.

严格只读：OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_LIMITED_INFORMATION)，
只做 VirtualQueryEx + ReadProcessMemory，不写、不创建线程、不改权限。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_VM_READ = 0x0010
ERROR_ACCESS_DENIED = 5
MEM_COMMIT = 0x1000
PAGE_READABLE = {0x02, 0x04, 0x20, 0x40, 0x80}  # R, RW, EXEC_R, EXEC_RW, WRITECOPY


class MEMORY_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_void_p),
        ("AllocationBase", ctypes.c_void_p),
        ("AllocationProtect", wt.DWORD),
        ("__alignment1", wt.DWORD),
        ("RegionSize", ctypes.c_size_t),
        ("State", wt.DWORD),
        ("Protect", wt.DWORD),
        ("Type", wt.DWORD),
        ("__alignment2", wt.DWORD),
    ]


def find_pid(names: list[str]) -> int | None:
    import subprocess
    out = subprocess.run(["tasklist", "/FO", "CSV"], capture_output=True, text=True,
                         encoding="gbk", errors="ignore").stdout
    for line in out.splitlines()[1:]:
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) >= 2 and any(n.lower() in parts[0].lower() for n in names):
            return int(parts[1])
    return None


def main() -> int:
    pid = find_pid(["DeltaForceClient"])
    if not pid:
        print("未找到游戏进程")
        return 1
    k32 = ctypes.windll.kernel32
    print("target pid:", pid)
    h = k32.OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        print("OpenProcess 失败, error =", k32.GetLastError())
        return 2
    print("OpenProcess OK, handle =", h)
    k32.CloseHandle(h)
    print("已关闭句柄（仅只读探测）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
