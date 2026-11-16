# -*- coding: utf-8 -*-
"""检测游戏 pak 的索引是否加密（只读），为后续提取资源路径/数据表做准备."""
from __future__ import annotations

import binascii
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DF = Path(r"D:\WeGameApps\rail_apps\DeltaForce(2001918)") / "DeltaForce"
PAK_DIRS = [DF / "Content" / "Paks", DF / "PackContent" / "Paks"]

UE_MAGIC = 0x5A6F12E1


def probe(p: Path) -> dict:
    sz = p.stat().st_size
    if sz < 400:
        return {"path": p.name, "size": sz, "skip": "too small"}
    with p.open("rb") as f:
        f.seek(sz - 400)
        tail = f.read(400)
    magic_off = None
    for off in range(len(tail) - 4, -1, -4):
        if int.from_bytes(tail[off:off + 4], "little") == UE_MAGIC:
            magic_off = off
            break
    if magic_off is None:
        return {"path": p.name, "size": sz, "pak": False}
    base = sz - 400 + magic_off
    with p.open("rb") as f:
        f.seek(base)
        hdr = f.read(64)
    ver = int.from_bytes(hdr[4:8], "little")
    ioff = int.from_bytes(hdr[8:16], "little")
    isz = int.from_bytes(hdr[16:24], "little")
    enc_byte = hdr[44] if len(hdr) > 44 else None
    with p.open("rb") as f:
        f.seek(ioff if 0 <= ioff < sz else 0)
        idx = f.read(48)
    count = int.from_bytes(idx[0:4], "little")
    plausible = 0 < count < 3_000_000
    return {"path": p.name, "size": sz, "version": ver, "index_offset": ioff,
            "index_size": isz, "enc_byte": enc_byte,
            "index_head_hex": binascii.hexlify(idx[:24]).decode(),
            "plausible_count": count if plausible else None,
            "index_encrypted": not plausible}


def main() -> int:
    seen = 0
    for d in PAK_DIRS:
        for p in sorted(d.glob("*.pak")):
            if p.stat().st_size < 400:
                continue
            print(probe(p))
            seen += 1
            if seen >= 10:
                return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
