# -*- coding: utf-8 -*-
"""游戏进程内存「只读」扫描（需要管理员权限运行）.

严格只读：
  - OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_LIMITED_INFORMATION)
  - VirtualQueryEx 枚举内存区，只读 ReadProcessMemory
  - 不写内存、不创建远程线程、不注入、不改句柄权限
  - 单次扫描、限时 120s / 1.5GB，结束即关闭句柄

注意：游戏带 ACE 反作弊（ACE-BASE.sys 等内核驱动）。对受保护进程做外部
内存读取有可能被反作弊记录/判定。此脚本只用于本机研究，风险自负。

用法（管理员）：
  python tools/mem_probe.py [--max-mb 1536] [--time 120]
输出：data/mem_hits.json
"""
from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "mem_hits.json"

PROCESS_VM_READ = 0x0010
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
MEM_COMMIT = 0x1000
MEM_IMAGE = 0x1000000
MEM_MAPPED = 0x40000
MEM_PRIVATE = 0x20000
PROT_READ = {0x01, 0x02, 0x04, 0x08, 0x20, 0x40, 0x80}
PROT_NOACCESS = 0x01
PROT_GUARD = 0x100


class MBI(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_void_p),
        ("AllocationBase", ctypes.c_void_p),
        ("AllocationProtect", wt.DWORD),
        ("__a1", wt.DWORD),
        ("RegionSize", ctypes.c_size_t),
        ("State", wt.DWORD),
        ("Protect", wt.DWORD),
        ("Type", wt.DWORD),
        ("__a2", wt.DWORD),
    ]


PATTERNS = [
    ("300 BLK TTV", "utf8"), ("300BLK", "utf8"), ("300 BLK", "utf8"),
    ("TAC-TX", "utf8"), ("航天冷却剂", "utf8"), ("高级燃料", "utf8"),
    ("交易行", "utf8"), ("上架", "utf8"), ("仓库数量", "utf8"),
    ("Auction", "utf8"), ("Market", "utf8"), ("SellPrice", "utf8"),
    ("ItemPrice", "utf8"), ("300 BLK TTV", "utf16"), ("交易行", "utf16"),
    ("Auction", "utf16"), ("ItemId", "utf16"),
]
ENCODED = [(p.encode("utf-8") if e == "utf8" else p.encode("utf-16-le"), p, e)
           for p, e in PATTERNS]


def find_pid() -> int | None:
    import subprocess
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True,
                         text=True, encoding="gbk", errors="ignore").stdout
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) >= 2 and "DeltaForceClient" in parts[0]:
            try:
                return int(parts[1])
            except ValueError:
                continue
    return None


def printable(b: bytes, span: int = 120) -> str:
    return "".join(chr(c) if 32 <= c < 127 else ("·" if c >= 128 else " ") for c in b[:span])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-mb", type=int, default=1536)
    ap.add_argument("--time", type=float, default=120.0)
    args = ap.parse_args()

    k32 = ctypes.windll.kernel32
    pid = find_pid()
    if not pid:
        print("未找到游戏进程")
        return 1
    print(f"target pid={pid}")
    h = k32.OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        print("OpenProcess 失败, error =", k32.GetLastError())
        return 2
    print("OpenProcess OK (只读句柄)")

    k32.VirtualQueryEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.POINTER(MBI), ctypes.c_size_t]
    k32.VirtualQueryEx.restype = ctypes.c_size_t
    k32.ReadProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                      ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    k32.ReadProcessMemory.restype = wt.BOOL

    t0 = time.time()
    addr = 0
    scanned = 0
    regions = 0
    hits: list[dict] = []
    max_bytes = args.max_mb * 1024 * 1024
    buf = ctypes.create_string_buffer(1024 * 1024 + 256)
    while addr < 0x7FFFFFFFFFFF:
        if scanned >= max_bytes or time.time() - t0 > args.time:
            break
        mbi = MBI()
        got = k32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi))
        if not got:
            break
        base = int(mbi.BaseAddress or 0)
        size = int(mbi.RegionSize)
        nxt = base + max(size, 0x1000)
        if size <= 0:
            break
        addr = nxt
        if mbi.State != MEM_COMMIT or (mbi.Protect & (PROT_GUARD | PROT_NOACCESS)):
            continue
        if not (int(mbi.Protect) & 0xEE):  # R / RW / EXEC_R / EXEC_RW / WRITECOPY 任一可读
            continue
        regions += 1
        off = 0
        region_type = ("image" if mbi.Type == MEM_IMAGE else
                       "mapped" if mbi.Type == MEM_MAPPED else
                       "private" if mbi.Type == MEM_PRIVATE else str(mbi.Type))
        while off < size and scanned < max_bytes:
            chunk = min(1024 * 1024, size - off)
            read = ctypes.c_size_t(0)
            ok = k32.ReadProcessMemory(h, ctypes.c_void_p(base + off), buf,
                                       chunk, ctypes.byref(read))
            scanned += int(read.value)
            if not ok or read.value == 0:
                break
            data = buf.raw[:read.value]
            for pat, label, enc in ENCODED:
                start = 0
                while True:
                    i = data.find(pat, start)
                    if i < 0:
                        break
                    ctx = data[max(0, i - 48): i + len(pat) + 96]
                    hits.append({
                        "pattern": label, "encoding": enc,
                        "address": hex(base + off + i),
                        "region_base": hex(base), "region_type": region_type,
                        "protect": hex(mbi.Protect),
                        "context": printable(ctx),
                    })
                    start = i + len(pat)
                    if len(hits) >= 400:
                        break
                if len(hits) >= 400:
                    break
            off += chunk
            if len(hits) >= 400:
                break
        if len(hits) >= 400:
            break
    k32.CloseHandle(h)
    doc = {"pid": pid, "scanned_mb": round(scanned / 1024 / 1024, 1),
           "regions": regions, "elapsed_s": round(time.time() - t0, 1),
           "hits": hits, "count": len(hits)}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: doc[k] for k in ("pid", "scanned_mb", "regions", "elapsed_s", "count")},
                     ensure_ascii=False))
    for hh in hits[:30]:
        print(f"  [{hh['pattern']}/{hh['encoding']}] {hh['address']} ({hh['region_type']}, {hh['protect']}) "
              f"{hh['context'][:100]}")
    print("输出:", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
