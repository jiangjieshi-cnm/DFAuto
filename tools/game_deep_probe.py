# -*- coding: utf-8 -*-
"""游戏存储层深挖（只读）：LuaConfig / 日志 / pixuicache / Dolphin pak 头.

输出 data/game_deep_probe.json，并把关键发现打到控制台。
"""
from __future__ import annotations

import binascii
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GAME = Path(r"D:\WeGameApps\rail_apps\DeltaForce(2001918)")
DF = GAME / "DeltaForce"
SAVED = DF / "Saved"
OUT = ROOT / "data"

LOG_KW = ["300 BLK", "300BLK", "TTV", "ItemId", "item_id", "ItemID", "Market", "Trade",
          "SpecOps", "Warehouse", "Craft", "Recipe", "Exchange", "Auction", "Price",
          "PriceThreshold", "WBP_", "Shop", "Deliver", "Department", "Collectible"]


def read_ini(p: Path) -> list[str]:
    if not p.exists():
        return []
    return p.read_text(encoding="utf-8", errors="ignore").splitlines()


def scan_logs() -> dict:
    res = {"files": [], "keyword_hits": {}}
    logs = sorted((SAVED / "Logs").glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
    for p in logs[:4]:
        text = p.read_text(encoding="utf-8", errors="ignore")
        res["files"].append({"name": p.name, "size": p.stat().st_size})
        for kw in LOG_KW:
            idx = 0
            cnt = 0
            samples = []
            low = text.lower()
            k = kw.lower()
            while cnt < 5:
                i = low.find(k, idx)
                if i < 0:
                    break
                line_start = text.rfind("\n", 0, i) + 1
                line_end = text.find("\n", i)
                samples.append(text[line_start:line_end][:300])
                idx = i + len(k)
                cnt += 1
            if samples:
                res["keyword_hits"].setdefault(kw, []).extend(samples)
    return res


def probe_pixui() -> list[dict]:
    out = []
    d = SAVED / "pixuicache"
    if not d.exists():
        return out
    for p in sorted(d.rglob("*")):
        if not p.is_file():
            continue
        if len(out) >= 12:
            break
        b = p.read_bytes()[:64]
        out.append({"path": str(p.relative_to(SAVED)), "size": p.stat().st_size,
                    "head_hex": binascii.hexlify(b[:24]).decode(),
                    "head_ascii": "".join(chr(c) if 32 <= c < 127 else "." for c in b[:24])})
    return out


UE_MAGIC = 0x5A6F12E1


def probe_paks() -> list[dict]:
    out = []
    targets = [SAVED / "Dolphin"]
    for d in targets:
        for p in sorted(d.rglob("*.pak")):
            if len(out) >= 12:
                break
            try:
                sz = p.stat().st_size
                with p.open("rb") as f:
                    head = f.read(32)
                    f.seek(max(0, sz - 224))
                    tail = f.read(224)
                magic = None
                for off in range(0, len(tail) - 4, 4):
                    val = int.from_bytes(tail[off:off + 4], "little")
                    if val == UE_MAGIC:
                        magic = off
                        break
                out.append({"path": str(p.relative_to(GAME)), "size": sz,
                            "head": binascii.hexlify(head).decode(),
                            "magic_off_from_tail": magic,
                            "tail_head_hex": binascii.hexlify(tail[:32]).decode()})
            except OSError as e:
                out.append({"path": str(p), "error": str(e)})
    return out


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    cfg_dir = SAVED / "Config" / "WindowsClient"
    luacfg = read_ini(cfg_dir / "LuaConfig.ini")
    (OUT / "LuaConfig.ini.copy").write_text("\n".join(luacfg), encoding="utf-8")
    hd = read_ini(cfg_dir / "UserSystemSettingHD.ini")
    logs = scan_logs()
    pix = probe_pixui()
    paks = probe_paks()

    doc = {"luaconfig_lines": len(luacfg), "hd_lines": len(hd),
           "logs": logs, "pixuicache": pix, "dolphin_paks": paks}
    (OUT / "game_deep_probe.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1),
                                             encoding="utf-8")
    print("LuaConfig.ini 行数:", len(luacfg))
    print("\n== LuaConfig 里与交易/仓库/价格相关的行 ==")
    for ln in luacfg:
        if any(k in ln for k in ("PRICE", "TRADE", "WAREHOUSE", "MARKET", "SHOP", "SELL",
                                 "BUY", "ITEM", "CRAFT", "RECIPE", "DEPARTMENT")):
            print("  ", ln[:200])
    print("\n== 日志关键词命中统计 ==")
    for kw, samples in logs["keyword_hits"].items():
        print(f"  {kw}: {len(samples)} 条  例: {samples[0][:140]}")
    print("\n== pixuicache 头 ==")
    for x in pix[:6]:
        print("  ", x["path"], x["size"], x["head_ascii"])
    print("\n== Dolphin paks ==")
    for x in paks:
        print("  ", x.get("path"), x.get("size"), "magic_off_tail=", x.get("magic_off_from_tail"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
