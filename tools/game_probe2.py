# -*- coding: utf-8 -*-
"""Dolphin pak 头/索引、pixuicache _head、webcache leveldb、LuaSource 名称编码 探针（只读）。"""
from __future__ import annotations

import binascii
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DF = Path(r"D:\WeGameApps\rail_apps\DeltaForce(2001918)") / "DeltaForce"
SAVED = DF / "Saved"


def dump_pak_footer() -> None:
    p = SAVED / "Dolphin" / "1.101.37119.18" / "Paks" / "1.101.37119.18.556_WindowsNoEditor_37675_P.pak"
    sz = p.stat().st_size
    b = p.read_bytes()
    print(f"pak={p.name} size={sz}")
    tail = b[-240:]
    print("tail hex:", binascii.hexlify(tail).decode())
    # 找 magic 位置
    for off in range(len(tail) - 4):
        if int.from_bytes(tail[off:off + 4], "little") == 0x5A6F12E1:
            print("magic at tail offset", off, "-> file offset", sz - len(tail) + off)
            base = sz - len(tail) + off
            ver = int.from_bytes(b[base + 4:base + 8], "little")
            ioff = int.from_bytes(b[base + 8:base + 16], "little")
            isz = int.from_bytes(b[base + 16:base + 24], "little")
            print(f"  version={ver} index_offset={ioff} index_size={isz}")
            if 0 <= ioff < sz and (ioff + isz) <= sz:
                idx = b[ioff:ioff + min(isz, 4000)]
                print("  index head hex:", binascii.hexlify(idx[:64]).decode())
                names = re.findall(rb"[\x20-\x7e]{6,}", idx)
                print("  index strings:", [n.decode()[:60] for n in names[:30]])
            break


def dump_headfile() -> None:
    d = SAVED / "pixuicache" / ".cache" / "items"
    for p in sorted(d.glob("*_head"))[:3]:
        print("\n_head:", p.name, p.stat().st_size)
        print(p.read_text(encoding="utf-8", errors="replace")[:600])


def scan_webcache() -> None:
    root = SAVED / "webcache_4692"
    kws = [b"market", b"trade", b"item", b"price", b"ttv", b"300blk", b"warehouse"]
    hits = []
    for p in root.rglob("*"):
        if not p.is_file() or p.stat().st_size > 8 * 1024 * 1024:
            continue
        try:
            data = p.read_bytes()
        except OSError:
            continue
        low = data.lower()
        for kw in kws:
            i = low.find(kw)
            if i >= 0:
                hits.append({"file": str(p.relative_to(root)), "kw": kw.decode(),
                             "snippet": data[max(0, i - 100): i + 200].decode("utf-8", "ignore")[:300]})
                break
        if len(hits) >= 30:
            break
    print("\n== webcache hits ==")
    for h in hits[:20]:
        print(f"  [{h['kw']}] {h['file']}: {h['snippet'][:200]}")


def dump_luasource() -> None:
    d = SAVED / "LuaSource"
    files = sorted(d.iterdir())[:3]
    for p in files:
        print("\nLuaSource file:", p.name)
        print("  name bytes:", binascii.hexlify(p.name.encode("utf-8", "surrogatepass"))[:120])
        data = p.read_bytes()[:64]
        print("  head hex:", binascii.hexlify(data).decode())
        print("  head ascii:", "".join(chr(c) if 32 <= c < 127 else "." for c in data))


def main() -> int:
    dump_pak_footer()
    dump_headfile()
    scan_webcache()
    dump_luasource()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
