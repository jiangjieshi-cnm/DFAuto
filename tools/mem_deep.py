# -*- coding: utf-8 -*-
"""内存只读深挖（管理员）：扩展关键词扫描 + 关键命中点附近内存转储.

严格只读：OpenProcess(VM_READ) + VirtualQueryEx + ReadProcessMemory，不写、不注入。
输出：
  data/mem_hits_deep.json
  data/mem_dumps/<pattern>_<addr>.bin  （命中点 ±16KB 原始内存）
"""
from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data"

PROCESS_VM_READ = 0x0010
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
MEM_COMMIT = 0x1000
PROT_NOACCESS = 0x01
PROT_GUARD = 0x100

PATTERNS = [
    ("300 BLK TTV", "utf8"), ("300 BLK TTV", "utf16"),
    ("WBP_Auction", "utf16"), ("WBP_Auction", "utf8"),
    ("WBP_Shop", "utf8"), ("WBP_Inventory", "utf8"),
    ("Lua_Inventory", "utf8"), ("Lua_", "utf8"),
    ("AuctionServer", "utf8"), ("SourcingAuctionProvider", "utf8"),
    ("QueryQuotes", "utf8"), ("ComparePrice", "utf8"),
    ("GetTotalSellPrice", "utf8"), ("SellPrice", "utf8"),
    ("ItemId", "utf8"), ("ItemId", "utf16"),
    ("参考价格", "utf16"), ("手续费", "utf16"), ("售位", "utf16"),
    ("上架物品", "utf16"), ("仓库数量", "utf16"), ("一键补齐", "utf16"),
    ("交易行", "utf16"), ("特勤处", "utf16"),
    ("300BLK", "utf16"), ("TAC-TX", "utf16"),
]
ENCODED = [(p.encode("utf-8") if e == "utf8" else p.encode("utf-16-le"), p, e)
           for p, e in PATTERNS]
DUMP_TARGETS = ["300 BLK TTV", "WBP_Auction", "SourcingAuctionProvider", "参考价格", "AuctionServer"]


class MBI(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
        ("AllocationProtect", wt.DWORD), ("__a1", wt.DWORD),
        ("RegionSize", ctypes.c_size_t), ("State", wt.DWORD),
        ("Protect", wt.DWORD), ("Type", wt.DWORD), ("__a2", wt.DWORD),
    ]


def find_pid() -> int | None:
    import subprocess
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True,
                         text=True, encoding="gbk", errors="ignore").stdout
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) >= 2 and "DeltaForceClient" in parts[0]:
            return int(parts[1])
    return None


def printable(b: bytes, span: int = 160) -> str:
    return "".join(chr(c) if 32 <= c < 127 else ("·" if c >= 128 else " ") for c in b[:span])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-mb", type=int, default=2048)
    ap.add_argument("--time", type=float, default=180.0)
    args = ap.parse_args()
    k32 = ctypes.windll.kernel32
    pid = find_pid()
    if not pid:
        print("未找到游戏进程")
        return 1
    h = k32.OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        print("OpenProcess 失败, error =", k32.GetLastError())
        return 2
    print(f"pid={pid} OpenProcess OK")
    k32.VirtualQueryEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.POINTER(MBI), ctypes.c_size_t]
    k32.VirtualQueryEx.restype = ctypes.c_size_t
    k32.ReadProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                      ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    k32.ReadProcessMemory.restype = wt.BOOL

    t0 = time.time()
    addr = 0
    scanned = 0
    hits: list[dict] = []
    max_bytes = args.max_mb * 1024 * 1024
    buf = ctypes.create_string_buffer(1024 * 1024 + 256)
    while addr < 0x7FFFFFFFFFFF and scanned < max_bytes and time.time() - t0 < args.time:
        mbi = MBI()
        if not k32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)):
            break
        base, size = int(mbi.BaseAddress or 0), int(mbi.RegionSize)
        if size <= 0:
            break
        addr = base + max(size, 0x1000)
        if mbi.State != MEM_COMMIT or (mbi.Protect & (PROT_GUARD | PROT_NOACCESS)):
            continue
        if not (int(mbi.Protect) & 0xEE):
            continue
        off = 0
        while off < size and scanned < max_bytes and len(hits) < 3000:
            chunk = min(1024 * 1024, size - off)
            read = ctypes.c_size_t(0)
            if not k32.ReadProcessMemory(h, ctypes.c_void_p(base + off), buf, chunk,
                                         ctypes.byref(read)) or not read.value:
                break
            scanned += int(read.value)
            data = buf.raw[:read.value]
            for pat, label, enc in ENCODED:
                start = 0
                while len(hits) < 3000:
                    i = data.find(pat, start)
                    if i < 0:
                        break
                    hits.append({
                        "pattern": label, "encoding": enc,
                        "address": base + off + i,
                        "ctx": printable(data[max(0, i - 64): i + len(pat) + 120]),
                    })
                    start = i + len(pat)
            off += chunk
    print(f"scan done: {scanned/1024/1024:.0f}MB {time.time()-t0:.1f}s hits={len(hits)}")

    # 关键命中点附近转储
    dump_dir = OUT / "mem_dumps"
    dump_dir.mkdir(parents=True, exist_ok=True)
    dumps = []
    for tgt in DUMP_TARGETS:
        first = next((x for x in hits if x["pattern"] == tgt), None)
        if not first:
            continue
        center = first["address"]
        start = max(0, center - 0x4000)
        data = ctypes.create_string_buffer(0x8000)
        read = ctypes.c_size_t(0)
        ok = k32.ReadProcessMemory(h, ctypes.c_void_p(start), data, 0x8000, ctypes.byref(read))
        if ok and read.value:
            name = f"{tgt.replace(' ', '_')}_{center:x}.bin"
            (dump_dir / name).write_bytes(data.raw[:read.value])
            dumps.append({"pattern": tgt, "address": hex(center), "file": str(dump_dir / name),
                          "size": int(read.value)})
    k32.CloseHandle(h)
    doc = {"pid": pid, "scanned_mb": round(scanned / 1024 / 1024, 1),
           "elapsed_s": round(time.time() - t0, 1), "count": len(hits),
           "hits": hits, "dumps": dumps}
    (OUT / "mem_hits_deep.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1),
                                            encoding="utf-8")
    print("dumps:", dumps)
    print("输出:", OUT / "mem_hits_deep.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
