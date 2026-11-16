# -*- coding: utf-8 -*-
"""只读提取 Saved/LuaSource 的 Lua 5.3 字节码里的字符串常量.

Lua 字节码中的字符串常量是明文（ASCII 与 UTF-8 中文），可直接检索关键词，
无需解密/反编译即可了解 UI 逻辑里用到的字段名、接口名、文案。
输出 data/lua_strings.jsonl（每个文件的字符串常量列表）与 data/lua_keyword_hits.md
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DF = Path(r"D:\WeGameApps\rail_apps\DeltaForce(2001918)") / "DeltaForce"
SRC = DF / "Saved" / "LuaSource"
OUT = ROOT / "data"

# ASCII 可打印串 或 UTF-8 中文串
PAT = re.compile(rb"(?:[\x20-\x7e]{3,}|(?:[\xe4-\xe9][\x80-\xbf]{2})+)")
KW = ["交易行", "上架", "出售", "购买", "价格", "参考价", "市场价格", "手续费", "售位",
      "预计收入", "预期收入", "特勤处", "制造", "工作台", "制药台", "防具台", "军工",
      "兑换", "仓库", "部门", "医疗", "收集品", "子弹", "弹药", "口径", "TAC", "TTV",
      "Market", "Trade", "Auction", "Sell", "Buy", "Price", "Warehouse", "Craft",
      "Recipe", "Item", "Deliver", "Department", "SpecOps", "Maker", "Barter",
      "Exchange", "Fee", "Slot", "Stack"]


def decode_name(raw: bytes) -> str:
    """文件名是单字节→UTF-8 的二次编码，先还原成字节序列看看规律."""
    try:
        s = raw.decode("utf-8", "ignore")
    except Exception:  # noqa: BLE001
        return raw.hex()
    return s


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    files = [p for p in SRC.iterdir() if p.is_file()]
    out_lines = []
    kw_hits: dict[str, list[dict]] = {}
    for p in files:
        data = p.read_bytes()
        strs = []
        for m in PAT.finditer(data):
            try:
                s = m.group().decode("utf-8", "ignore")
            except Exception:  # noqa: BLE001
                continue
            if len(s) >= 3 and not re.fullmatch(r"[\x00-\x1f]+", s):
                strs.append(s)
        rec = {"file": p.name, "size": len(data), "strings": strs}
        out_lines.append(rec)
        blob = "\n".join(strs)
        for kw in KW:
            if kw in blob:
                samples = [s for s in strs if kw in s][:6]
                kw_hits.setdefault(kw, []).append({"file": p.name, "samples": samples})
    (OUT / "lua_strings.jsonl").write_text(
        "\n".join(json.dumps(x, ensure_ascii=False) for x in out_lines), encoding="utf-8")

    lines = ["# LuaSource 字节码字符串常量命中（只读）", "",
             f"- 文件数：{len(files)}；字符串总数：{sum(len(x['strings']) for x in out_lines)}", ""]
    for kw, hits in sorted(kw_hits.items(), key=lambda x: -len(x[1])):
        lines.append(f"## {kw}（出现在 {len(hits)} 个文件）")
        for h in hits[:6]:
            lines.append(f"- 文件 size={h['file']}")
            for s in h["samples"][:4]:
                lines.append(f"    - `{s[:160]}`")
        lines.append("")
    (OUT / "lua_keyword_hits.md").write_text("\n".join(lines), encoding="utf-8")
    print("Lua 文件:", len(files), "字符串总数:", sum(len(x["strings"]) for x in out_lines))
    print("命中关键词:", {k: len(v) for k, v in sorted(kw_hits.items(), key=lambda x: -len(x[1]))})
    print("输出:", OUT / "lua_keyword_hits.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
