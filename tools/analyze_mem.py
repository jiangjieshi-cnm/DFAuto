# -*- coding: utf-8 -*-
"""分析内存转储：提取 UTF-16/ASCII 字符串、int32 数值，寻找物品结构线索."""
from __future__ import annotations

import json
import re
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DUMPS = ROOT / "data" / "mem_dumps"
TARGET_INTS = [1757, 6947, 120, 241, 2831, 2460, 300, 7467, 7000, 6000]


def u16_strings(data: bytes, minlen: int = 4) -> list[tuple[int, str]]:
    out = []
    i, n = 0, len(data)
    while i + 1 < n:
        start = i
        chars = []
        while i + 1 < n:
            c = data[i] | (data[i + 1] << 8)
            if 32 <= c < 0x4E00 or 0x4E00 <= c <= 0x9FFF:
                chars.append(chr(c))
                i += 2
            else:
                break
        if len(chars) >= minlen:
            out.append((start, "".join(chars)))
        i += 2
    return out


def ascii_strings(data: bytes, minlen: int = 5) -> list[tuple[int, str]]:
    return [(m.start(), m.group().decode("ascii", "ignore"))
            for m in re.finditer(rb"[\x20-\x7e]{%d,}" % minlen, data)]


def ints(data: bytes) -> list[tuple[int, int]]:
    out = []
    for off in range(0, len(data) - 4, 4):
        v = struct.unpack_from("<i", data, off)[0]
        if v in TARGET_INTS:
            out.append((off, v))
    return out


def main() -> int:
    for p in sorted(DUMPS.glob("*.bin")):
        data = p.read_bytes()
        print("=" * 100)
        print(f"### {p.name}  {len(data)} bytes")
        hits = ints(data)
        if hits:
            print("  int 命中:", [(hex(o), v) for o, v in hits[:40]])
        u16 = u16_strings(data)
        print(f"  UTF-16 字符串 {len(u16)} 条:")
        for off, s in u16[:40]:
            print(f"    +0x{off:04x} {s[:120]}")
        asc = ascii_strings(data)
        print(f"  ASCII 字符串 {len(asc)} 条（前 60）:")
        for off, s in asc[:60]:
            print(f"    +0x{off:04x} {s[:140]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
