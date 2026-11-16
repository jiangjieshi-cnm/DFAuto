# -*- coding: utf-8 -*-
"""行情源适配器层.

设计
----
* 每个源一个独立函数 ``fetch_<source>(cfg=None) -> dict[str, ItemQuote]``，
  统一遵守：超时 + UA + 重试 1 次 + 原始结果落盘 ``research/market/samples/<source>_<ts>.json``。
* ``fetch_all(cfg)`` 按 ``cfg["market"]["source_order"]`` 依次尝试，第一个成功的源作为主源；
  之后用便宜且互补的源补齐主源缺失的物品（moligod 补材料价，kkrb 补兑换材料价）。
  全部失败才抛 ``MarketUnavailable``。
* 物品名统一走 ``norm_name()``（NFKC/去空格/全角括号/等级后缀/别名），
  quotes 的 key 就是归一化后的规范名；``lookup_item()`` 支持别名与包含式模糊匹配。

数据源实测（2026-11-14，详见 docs/market_data.md）::

    zxfps   https://tool.zxfps.com/api/sjz/*   全量 ~957 件，含 24h/7d/30d 涨跌（首选）
    moligod https://moligod.com/api/market/special-ops-snapshot  AES-GCM+gzip 加密快照，
            232 条配方的产物价+材料价（含禁止交易材料的兑换折算价），无涨跌
    kkrb    https://www.kkrb.net/getOVData      四设施 Top1 配方 + 少量物品现价/曲线
    dfapi   https://dfapi.eleven.icu/getOVData  kkrb 镜像（响应慢，40s+）

价格单位：哈夫币（Havoc Coin），整数。
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
import time
import unicodedata
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from .. import config as dfconfig
from ..models import ItemQuote

# ---------------------------------------------------------------------------
# 常量 / 元信息
# ---------------------------------------------------------------------------
SOURCE_ORDER = ["zxfps", "moligod", "kkrb", "dfapi"]
SOURCES = tuple(SOURCE_ORDER)

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
CN_TZ = timezone(timedelta(hours=8))          # 国服时间一律按 UTC+8 解析

SAMPLE_DIR: Path = dfconfig.ROOT / "research" / "market" / "samples"

MOLIGOD_URL = "https://moligod.com/api/market/special-ops-snapshot"
MOLIGOD_AAD = b"special-ops-snapshot-v1"
KKRB_URL = "https://www.kkrb.net/getOVData"
DFAPI_URL = "https://dfapi.eleven.icu/getOVData"

DEFAULT_TIMEOUTS = {"zxfps": 30.0, "moligod": 40.0, "kkrb": 30.0, "dfapi": 120.0}

# 运行时状态（GUI 可直接读 sources.last_source / last_updated）
last_source: str | None = None
last_sources: dict[str, int] = {}
last_updated: float = 0.0
last_errors: dict[str, str] = {}

_CACHE: dict[str, Any] = {"key": None, "ts": 0.0, "quotes": {}, "info": {}}


class MarketUnavailable(RuntimeError):
    """所有数据源都失败时抛出；message 里包含每个源的失败原因。"""

    def __init__(self, message: str, errors: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.errors = errors or {}


class SourceError(RuntimeError):
    """单个数据源失败（网络/解密/解析）。"""


# ---------------------------------------------------------------------------
# 物品名清洗与别名
# ---------------------------------------------------------------------------
_ZW = "\u200b\u200c\u200d\ufeff"
_LEVEL_SUFFIX = re.compile(r"\((?:[1-6一二三四五六]级[^)]*)\)$")
_MISC_SUFFIX = re.compile(r"\((?:军需处兑换|全新|全新未使用|物资兑换)\)$")

# 别名 -> 规范名（key 也会做一次清洗，不区分大小写）
_ALIAS_RAW: dict[str, str] = {
    ".300BLK TTV": ".300 BLK TTV",
    ".300 BLK TTV*": ".300 BLK TTV",
    ".300BLKTTV": ".300 BLK TTV",
    "300 BLK TTV": ".300 BLK TTV",
    ".300Blackout TTV": ".300 BLK TTV",
    ".300BLK TAC-TX": ".300 BLK TAC-TX",
    "300 BLK TAC-TX": ".300 BLK TAC-TX",
    # 注意：**不要**把裸 ".300BLK" / ".300 BLK" 映射成 TAC-TX！
    # zxfps manufacture 接口对 TAC-TX/FMJ/V-Max 都返回笼统 ".300BLK"（只能用 id 区分），
    # 名称级映射会造成 TTV/TAC-TX/TIV 混淆；裸名一律保持原样（视为 ambiguous）。
    "300BLK TTV*": ".300 BLK TTV",
    # moligod 用颜色命名 .300 家族，按价格/品级对齐到 zxfps 名称
    "金.300BLK": ".300 BLK TAC-TX",        # 5 级 5,793
    "紫.300BLK": ".300 BLK FMJ",           # 4 级 1,792
    "蓝.300BLK": ".300 BLK V-Max",         # 3 级 317
    ".300BLK TIV": ".300 BLK TIV",
    ".300BLK FMJ": ".300 BLK FMJ",
    ".300BLK V-Max": ".300 BLK V-Max",
    "高级燃料(军需处兑换)": "高级燃料",
    "钛合金(军需处兑换)": "钛合金",
}


def _clean(name: Any) -> str:
    s = unicodedata.normalize("NFKC", str(name or ""))
    for ch in _ZW:
        s = s.replace(ch, "")
    s = s.replace("（", "(").replace("）", ")")
    s = re.sub(r"\s+", " ", s).strip()
    s = s.strip("*＊· ")
    # 去掉末尾等级/状态/来源后缀（可叠加，最多剥 3 层）
    for _ in range(3):
        before = s
        s = _LEVEL_SUFFIX.sub("", s)
        s = _MISC_SUFFIX.sub("", s)
        s = s.strip("*＊· ")
        if s == before:
            break
    return s or str(name or "").strip()


_ALIAS_MAP: dict[str, str] = {}


def _alias_map() -> dict[str, str]:
    if not _ALIAS_MAP:
        for alias, canon in _ALIAS_RAW.items():
            _ALIAS_MAP[_clean(alias).casefold()] = canon
    return _ALIAS_MAP


def alias_map() -> dict[str, str]:
    """返回 {清洗后小写别名: 规范名} 的副本。"""
    return dict(_alias_map())


def norm_name(name: Any) -> str:
    """统一清洗并归一化物品名。

    - NFKC（全角→半角）、去零宽字符/空白、``（）``→``()``
    - 去末尾 ``(5级)`` / ``(军需处兑换)`` / ``(全新)``
    - 命中别名表则返回规范名（如 ``.300BLK TTV`` → ``.300 BLK TTV``）
    """
    s = _clean(name)
    return _alias_map().get(s.casefold(), s)


def make_index(quotes: dict[str, ItemQuote]) -> dict[str, ItemQuote]:
    """建立 casefold 索引，供 planner 高效查找。"""
    return {str(k).casefold(): v for k, v in quotes.items()}


def lookup_item_ex(
    quotes: dict[str, ItemQuote],
    name: Any,
    index: dict[str, ItemQuote] | None = None,
) -> tuple[ItemQuote | None, str]:
    """按名称查报价，返回 ``(quote, 匹配方式)``；匹配方式 ∈ exact/norm/alias/fuzzy/none。"""
    if not quotes:
        return None, "none"
    raw = str(name or "")
    if raw in quotes:
        return quotes[raw], "exact"
    n = norm_name(raw)
    if n in quotes:
        return quotes[n], "norm"
    idx = index if index is not None else make_index(quotes)
    q = idx.get(n.casefold())
    if q is not None:
        return q, "alias"
    key = n.casefold()
    if len(key) < 3:
        return None, "none"
    best: tuple[int, ItemQuote] | None = None
    for k, cand in quotes.items():
        kk = str(k).casefold()
        if len(kk) < 3:
            continue
        if kk in key or key in kk:
            diff = abs(len(kk) - len(key))
            if diff <= 6 and (best is None or diff < best[0]):
                best = (diff, cand)
    if best is not None:
        return best[1], "fuzzy"
    return None, "none"


def lookup_item(
    quotes: dict[str, ItemQuote],
    name: Any,
    index: dict[str, ItemQuote] | None = None,
) -> ItemQuote | None:
    return lookup_item_ex(quotes, name, index)[0]


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------
def _norm_ts(v: Any) -> float:
    """把 unix 秒/毫秒/常见日期串统一成 unix 秒。"""
    if v is None:
        return time.time()
    if isinstance(v, (int, float)):
        v = float(v)
        return v / 1000.0 if v > 1e11 else v
    s = str(v).strip()
    if not s:
        return time.time()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%dT%H:%M", "%Y%m%d%H%M", "%Y/%m/%d %H:%M"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=CN_TZ).timestamp()
        except ValueError:
            pass
    try:
        return float(s)
    except ValueError:
        return time.time()


def _f(v: Any) -> float | None:
    """价格/涨跌字段转 float；空值/0 价一律视为缺失(返回 None 由调用方决定)。"""
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _int_price(v: Any) -> int:
    f = _f(v)
    return int(round(f)) if f and f > 0 else 0


def _save_sample(source: str, payload: Any, ok: bool = True, error: str | None = None) -> Path:
    """落盘原始快照：research/market/samples/<source>_<ts>.json。"""
    SAMPLE_DIR.mkdir(parents=True, exist_ok=True)
    ts = time.time()
    name = f"{source}_{time.strftime('%Y%m%d_%H%M%S', time.localtime(ts))}.json"
    path = SAMPLE_DIR / name
    try:
        body = {
            "source": source,
            "fetched_at": ts,
            "fetched_at_str": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)),
            "ok": ok,
            "error": error,
            "payload": payload,
        }
        path.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    except OSError:
        return path
    return path


def _http_get(url: str, headers: dict[str, str] | None = None, timeout: float = 30.0,
              retries: int = 1) -> tuple[bytes, dict[str, str]]:
    """带 UA / 超时 / 重试 1 次的 GET，返回 (body, headers)。"""
    hdrs = {"User-Agent": UA}
    hdrs.update(headers or {})
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=hdrs)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read()
                out_headers = {k.lower(): v for k, v in resp.headers.items()}
                return body, out_headers
        except Exception as exc:  # noqa: BLE001 - 统一转 SourceError
            last = exc
            if attempt < retries:
                time.sleep(0.8)
    raise SourceError(f"GET {url} 失败: {last!r}")


def _quotes_to_sample(quotes: dict[str, ItemQuote]) -> dict[str, Any]:
    return {
        str(k): {
            "name": q.name,
            "price": q.price,
            "ts": q.ts,
            "source": q.source,
            "change_1d": q.change_1d,
            "change_7d": q.change_7d,
            "change_30d": q.change_30d,
            "volume": q.volume,
        }
        for k, q in quotes.items()
    }


# ---------------------------------------------------------------------------
# 纯 Python AES-256-GCM（moligod wire 解密，无第三方依赖）
# 只用于 moligod 的 `aes-gcm+gzip` wire；已用 NIST 测试向量验证。
# ---------------------------------------------------------------------------
_SBOX = bytes.fromhex(
    "637c777bf26b6fc53001672bfed7ab76ca82c97dfa5947f0add4a2af9ca472c0"
    "b7fd9326363ff7cc34a5e5f171d8311504c723c31896059a071280e2eb27b275"
    "09832c1a1b6e5aa0523bd6b329e32f8453d100ed20fcb15b6acbbe394a4c58cf"
    "d0efaafb434d338545f9027f503c9fa851a3408f929d38f5bcb6da2110fff3d2"
    "cd0c13ec5f974417c4a77e3d645d197360814fdc222a908846eeb814de5e0bdb"
    "e0323a0a4906245cc2d3ac629195e479e7c8376d8dd54ea96c56f4ea657aae08"
    "ba78252e1ca6b4c6e8dd741f4bbd8b8a703eb5664803f60e613557b986c11d9e"
    "e1f8981169d98e949b1e87e9ce5528df8ca1890dbfe6426841992d0fb054bb16"
)
_RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36, 0x6C, 0xD8, 0xAB, 0x4D)
_MUL2 = bytes(((i << 1) ^ (0x11B if i & 0x80 else 0)) & 0xFF for i in range(256))
_MUL3 = bytes(_MUL2[i] ^ i for i in range(256))
_GCM_R = 0xE1000000000000000000000000000000


class _AES:
    """最小 AES 分组加密（128/192/256 位密钥）。"""

    __slots__ = ("rk",)

    def __init__(self, key: bytes) -> None:
        nk = len(key) // 4
        if nk not in (4, 6, 8):
            raise ValueError("AES key must be 16/24/32 bytes")
        nr = nk + 6
        w = [list(key[4 * i:4 * i + 4]) for i in range(nk)]
        for i in range(nk, 4 * (nr + 1)):
            t = list(w[i - 1])
            if i % nk == 0:
                t = [_SBOX[b] for b in t[1:] + t[:1]]
                t[0] ^= _RCON[i // nk - 1]
            elif nk > 6 and i % nk == 4:
                t = [_SBOX[b] for b in t]
            w.append([w[i - nk][j] ^ t[j] for j in range(4)])
        self.rk = []
        for r in range(nr + 1):
            flat: list[int] = []
            for word in w[4 * r:4 * r + 4]:
                flat.extend(word)
            self.rk.append(bytes(flat))

    def encrypt_block(self, block: bytes) -> bytes:
        rk = self.rk
        s = [block[i] ^ rk[0][i] for i in range(16)]
        for rnd in range(1, len(rk)):
            s = [
                _SBOX[s[0]], _SBOX[s[5]], _SBOX[s[10]], _SBOX[s[15]],
                _SBOX[s[4]], _SBOX[s[9]], _SBOX[s[14]], _SBOX[s[3]],
                _SBOX[s[8]], _SBOX[s[13]], _SBOX[s[2]], _SBOX[s[7]],
                _SBOX[s[12]], _SBOX[s[1]], _SBOX[s[6]], _SBOX[s[11]],
            ]
            if rnd != len(rk) - 1:
                out = [0] * 16
                for c in range(4):
                    a0, a1, a2, a3 = s[4 * c:4 * c + 4]
                    out[4 * c + 0] = _MUL2[a0] ^ _MUL3[a1] ^ a2 ^ a3
                    out[4 * c + 1] = a0 ^ _MUL2[a1] ^ _MUL3[a2] ^ a3
                    out[4 * c + 2] = a0 ^ a1 ^ _MUL2[a2] ^ _MUL3[a3]
                    out[4 * c + 3] = _MUL3[a0] ^ a1 ^ a2 ^ _MUL2[a3]
                s = out
            key = rk[rnd]
            s = [s[i] ^ key[i] for i in range(16)]
        return bytes(s)


def _gf_mul(x: int, y: int) -> int:
    z = 0
    v = y
    for i in range(128):
        if (x >> (127 - i)) & 1:
            z ^= v
        v = (v >> 1) ^ _GCM_R if v & 1 else v >> 1
    return z


def _ghash(h: int, data: bytes) -> int:
    x = 0
    for i in range(0, len(data), 16):
        block = data[i:i + 16]
        if len(block) < 16:
            block = block + b"\x00" * (16 - len(block))
        x = _gf_mul(x ^ int.from_bytes(block, "big"), h)
    return x


def _pad16(data: bytes) -> bytes:
    return data + b"\x00" * ((16 - len(data) % 16) % 16)


def aes_gcm_decrypt(key: bytes, iv: bytes, ciphertext: bytes, tag: bytes,
                    aad: bytes = b"") -> bytes:
    """AES-GCM 解密并校验认证标签；失败抛 ValueError。"""
    aes = _AES(key)
    h = int.from_bytes(aes.encrypt_block(b"\x00" * 16), "big")
    j0 = iv + b"\x00\x00\x00\x01"
    out = bytearray()
    counter = int.from_bytes(j0, "big")
    for i in range(0, len(ciphertext), 16):
        counter = (counter + 1) & ((1 << 128) - 1)
        ks = aes.encrypt_block(counter.to_bytes(16, "big"))
        out.extend(bytes(c ^ k for c, k in zip(ciphertext[i:i + 16], ks)))
    ghash_in = (_pad16(aad) + _pad16(ciphertext)
                + (len(aad) * 8).to_bytes(8, "big")
                + (len(ciphertext) * 8).to_bytes(8, "big"))
    s = _ghash(h, ghash_in)
    expect = bytes(a ^ b for a, b in zip(aes.encrypt_block(j0), s.to_bytes(16, "big")))
    if expect != tag:
        raise ValueError("GCM tag mismatch")
    return bytes(out)


# ---------------------------------------------------------------------------
# 适配器 1: zxfps（首选）
# ---------------------------------------------------------------------------
_ZFPS_CATEGORIES = ["ammo", "gun", "helmet", "armor", "chest", "bag", "consume", "collection"]


def fetch_zxfps(cfg: dict | None = None) -> dict[str, ItemQuote]:
    """tool.zxfps.com：全量物品价 + 24h/7d/30d 涨跌。复用 ``zxfps_client``。"""
    try:
        from .zxfps_client import ZxfpsClient
    except Exception as exc:  # noqa: BLE001
        raise SourceError(f"无法导入 zxfps_client: {exc!r}") from exc
    mcfg = (cfg or {}).get("market", {}) if isinstance(cfg, dict) else {}
    cats = mcfg.get("zxfps_categories") or _ZFPS_CATEGORIES
    timeout = float(mcfg.get("zxfps_timeout") or DEFAULT_TIMEOUTS["zxfps"])
    t0 = time.time()

    def _one(cat: str):
        client = ZxfpsClient(timeout=timeout, retries=2)
        client.sync_clock()
        return list(client.iter_item_list(cat, sleep=0.05))

    rows: list[dict[str, Any]] = []
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            for part in pool.map(_one, cats):
                rows.extend(part)
    except Exception as exc:  # noqa: BLE001
        raise SourceError(f"zxfps 抓取失败: {exc!r}") from exc

    now = time.time()
    quotes: dict[str, ItemQuote] = {}
    seen_ids: set[Any] = set()
    for row in rows:
        rid = row.get("id")
        if rid is not None:
            if rid in seen_ids:
                continue
            seen_ids.add(rid)
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        price = _int_price(row.get("price"))
        tradable = bool(row.get("isGet")) and bool(row.get("oid")) and price > 0
        q = ItemQuote(
            name=name,
            price=price,
            source="zxfps",
            ts=now,
            change_1d=_f(row.get("bl")),
            change_7d=_f(row.get("day_7_bl")),
            change_30d=_f(row.get("day_30_bl")),
            volume=1 if tradable else 0,
        )
        key = norm_name(name)
        old = quotes.get(key)
        if old is None or (q.price and q.price > old.price):
            quotes[key] = q
    if not quotes:
        raise SourceError("zxfps 返回空数据集")
    _save_sample("zxfps", {
        "count": len(quotes),
        "elapsed": round(time.time() - t0, 2),
        "items": _quotes_to_sample(quotes),
    })
    return quotes


# ---------------------------------------------------------------------------
# 适配器 2: moligod（AES-GCM 加密快照，配方级全价）
# ---------------------------------------------------------------------------
def decode_moligod_wire(wire: bytes, key_label: str) -> dict[str, Any]:
    """解密 moligod wire：``[0x01][12B IV][ciphertext][16B tag]``，payload = gzip(json)。"""
    if not key_label:
        raise SourceError("moligod 响应缺少 x-special-ops-key 头")
    if len(wire) <= 1 + 12 + 16 or wire[0] != 0x01:
        raise SourceError(f"moligod wire 版本/长度异常: len={len(wire)} v={wire[:1]!r}")
    key = hashlib.sha256(key_label.encode("utf-8")).digest()
    iv, body = wire[1:13], wire[13:]
    try:
        plain = aes_gcm_decrypt(key, iv, body[:-16], body[-16:], MOLIGOD_AAD)
        return json.loads(gzip.decompress(plain).decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise SourceError(f"moligod 解密失败: {exc!r}") from exc


def fetch_moligod_snapshot(cfg: dict | None = None) -> dict[str, Any]:
    """拉取并解密 moligod snapshot（原始 dict，含 232 条配方）。"""
    body, headers = _http_get(
        MOLIGOD_URL,
        headers={"accept": "application/octet-stream",
                 "user-agent": "DeltaHarvestAdvisor/1.0 (personal low-frequency client)"},
        timeout=DEFAULT_TIMEOUTS["moligod"],
        retries=1,
    )
    snap = decode_moligod_wire(body, headers.get("x-special-ops-key", ""))
    if not isinstance(snap, dict) or not snap.get("recipes"):
        raise SourceError("moligod 解密结果结构异常")
    return snap


def _moligod_quotes(snap: dict[str, Any]) -> dict[str, ItemQuote]:
    base_ts = _norm_ts(snap.get("generated_at")) if snap.get("generated_at") else time.time()
    quotes: dict[str, ItemQuote] = {}

    def put(name: Any, price: Any, last_update: Any = None) -> None:
        p = _int_price(price)
        if not name or p <= 0:
            return
        key = norm_name(name)
        if key in quotes and quotes[key].price >= p:
            return
        quotes[key] = ItemQuote(
            name=str(name).strip(),
            price=p,
            source="moligod",
            ts=_norm_ts(last_update) if last_update else base_ts,
            volume=1,
        )

    for r in snap.get("recipes") or []:
        put(r.get("output_name"), r.get("output_current_price"), r.get("output_last_update"))
    for r in snap.get("recipes") or []:
        for mat in r.get("materials") or []:
            put(mat.get("name"), mat.get("current_price"), mat.get("last_update"))
    for pl in snap.get("place_levels") or []:
        for req in pl.get("requirements") or []:
            put(req.get("name"), req.get("current_price"))
    return quotes


def fetch_moligod(cfg: dict | None = None) -> dict[str, ItemQuote]:
    """moligod 加密快照：232 条配方的产物价 + 材料价（含兑换折算价）。"""
    snap = fetch_moligod_snapshot(cfg)
    quotes = _moligod_quotes(snap)
    if not quotes:
        raise SourceError("moligod 解密后无有效价格")
    _save_sample("moligod", {
        "count": len(quotes),
        "generated_at": snap.get("generated_at"),
        "total_recipes": snap.get("total"),
        "items": _quotes_to_sample(quotes),
    })
    return quotes


# ---------------------------------------------------------------------------
# 适配器 3: kkrb（备用，Top1 配方 + 少量价格曲线）
# ---------------------------------------------------------------------------
def _parse_curve_changes(curve: dict[str, Any] | None) -> tuple[float | None, float | None, float | None]:
    """从 kkrb 的 20 分钟粒度价格曲线推算 1d/7d 涨跌（%），不足则 None。"""
    if not isinstance(curve, dict) or len(curve) < 3:
        return None, None, None
    points: list[tuple[float, float]] = []
    for label, val in curve.items():
        v = _f(val)
        if v is None or v <= 0:
            continue
        try:
            ts = datetime.strptime(str(label)[:12], "%Y%m%d%H%M").replace(tzinfo=CN_TZ).timestamp()
        except ValueError:
            continue
        points.append((ts, v))
    if len(points) < 3:
        return None, None, None
    points.sort()
    last_ts, last_price = points[-1]
    tol = 12 * 3600

    def _chg(days: int) -> float | None:
        target = last_ts - days * 86400
        lookback = [p for p in points if p[0] <= target]
        if not lookback:
            if points[0][0] > target + tol:
                return None
            ref = points[0][1]
        else:
            ref = lookback[-1][1]
        if ref <= 0:
            return None
        return round((last_price / ref - 1.0) * 100.0, 2)

    return _chg(1), _chg(7), _chg(30)


def _parse_ovdata(data: dict[str, Any], source: str, fetched_ts: float | None = None,
                  status: dict[str, str] | None = None) -> dict[str, ItemQuote]:
    """解析 kkrb / dfapi 的 getOVData data 字典 → ItemQuote 映射。"""
    fetched_ts = fetched_ts or time.time()
    quotes: dict[str, ItemQuote] = {}

    def put(name: Any, price: Any, curve: dict[str, Any] | None = None,
            ts: float | None = None) -> None:
        p = _int_price(price)
        if not name or p <= 0:
            return
        c1, c7, c30 = _parse_curve_changes(curve) if curve else (None, None, None)
        key = norm_name(name)
        if key in quotes and quotes[key].price >= p:
            return
        quotes[key] = ItemQuote(name=str(name).strip(), price=p, source=source,
                                ts=ts or fetched_ts, change_1d=c1, change_7d=c7,
                                change_30d=c30, volume=1)

    # 子弹/收集品现价 + 曲线
    for e in data.get("hapData") or []:
        if not isinstance(e, dict):
            continue
        put(e.get("objectName") or e.get("itemName"),
            e.get("currectPrice") or e.get("currentPrice"),
            e.get("prices") or e.get("priceCurve"))
    for e in data.get("smpData") or []:
        if not isinstance(e, dict):
            continue
        put(e.get("itemName"), e.get("currectPrice"), e.get("priceCurve"))
    for e in data.get("ariiData") or []:
        if not isinstance(e, dict):
            continue
        put(e.get("itemName"), e.get("currectPrice"), e.get("priceCurve"))
    # 四设施 Top1 配方：产物价 + 材料单价（材料名可能带“(军需处兑换)”后缀）
    for grp in ("spData", "sphData"):
        for _fac, entry in (data.get(grp) or {}).items():
            if not isinstance(entry, dict):
                continue
            put(entry.get("itemName"), entry.get("singlePrice"), entry.get("priceCurve"))
            for mat in entry.get("totalMaterialLists") or []:
                if isinstance(mat, dict):
                    put(mat.get("itemName"), mat.get("perPrice"))
    # dtaData：部分子弹制造配方
    for entry in data.get("dtaData") or []:
        if not isinstance(entry, dict):
            continue
        put(entry.get("itemName"), entry.get("singlePrice"), entry.get("priceCurve"))
        for mat in entry.get("totalMaterialLists") or []:
            if isinstance(mat, dict):
                put(mat.get("itemName"), mat.get("perPrice"))
    return quotes


def fetch_kkrb(cfg: dict | None = None) -> dict[str, ItemQuote]:
    """kkrb.net：四设施 Top1 配方 + 少量物品现价（备用源）。"""
    try:
        from .kkrb_client import KkrbClient
    except Exception as exc:  # noqa: BLE001
        raise SourceError(f"无法导入 kkrb_client: {exc!r}") from exc
    try:
        client = KkrbClient(timeout=DEFAULT_TIMEOUTS["kkrb"], retries=1)
        data = client.fetch_overview(force=True)
    except Exception as exc:  # noqa: BLE001
        raise SourceError(f"kkrb 抓取失败: {exc!r}") from exc
    quotes = _parse_ovdata(data or {}, "kkrb")
    if not quotes:
        raise SourceError("kkrb 无有效价格")
    _save_sample("kkrb", {"count": len(quotes), "items": _quotes_to_sample(quotes)})
    return quotes


# ---------------------------------------------------------------------------
# 适配器 4: dfapi（kkrb 镜像，兜底）
# ---------------------------------------------------------------------------
def fetch_dfapi(cfg: dict | None = None) -> dict[str, ItemQuote]:
    """dfapi.eleven.icu：kkrb 镜像兜底源（响应可能 40s+）。"""
    body, _headers = _http_get(DFAPI_URL, headers={"Accept": "application/json"},
                               timeout=DEFAULT_TIMEOUTS["dfapi"], retries=1)
    try:
        payload = json.loads(body.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise SourceError(f"dfapi 返回非 JSON: {exc!r}") from exc
    data = payload.get("data") if isinstance(payload, dict) else None
    if isinstance(payload, dict) and not data:
        data = payload
    quotes = _parse_ovdata(data or {}, "dfapi")
    if not quotes:
        raise SourceError("dfapi 无有效价格")
    _save_sample("dfapi", {"count": len(quotes), "items": _quotes_to_sample(quotes)})
    return quotes


_ADAPTERS = {
    "zxfps": fetch_zxfps,
    "moligod": fetch_moligod,
    "kkrb": fetch_kkrb,
    "dfapi": fetch_dfapi,
}


# ---------------------------------------------------------------------------
# 聚合入口
# ---------------------------------------------------------------------------
def _load_cfg(cfg: dict | None) -> dict:
    if cfg is not None:
        return cfg
    try:
        return dfconfig.load()
    except Exception:  # noqa: BLE001 - 配置失败时用默认源顺序
        return {"market": {"source_order": list(SOURCE_ORDER), "refresh_seconds": 600}}


def _record_errors(errors: dict[str, str]) -> None:
    global last_errors
    last_errors = dict(errors)


def fetch_all_detailed(cfg: dict | None = None, force: bool = False) -> tuple[dict[str, ItemQuote], dict[str, Any]]:
    """拉取全量行情，返回 ``(quotes, info)``。

    info = {"source": 主源, "sources": {源: 条数}, "updated_at": ts, "errors": {...},
            "count": n, "filled": {补源: 新增条数}}
    """
    global last_source, last_sources, last_updated
    cfg = _load_cfg(cfg)
    mcfg = cfg.get("market", {}) if isinstance(cfg, dict) else {}
    order = [s for s in (mcfg.get("source_order") or SOURCE_ORDER) if s in _ADAPTERS]
    if not order:
        order = list(SOURCE_ORDER)
    ttl = _f(mcfg.get("refresh_seconds")) or 600.0
    cache_key = tuple(order)
    if (not force and _CACHE["quotes"] and _CACHE["key"] == cache_key
            and time.time() - _CACHE["ts"] < ttl):
        return dict(_CACHE["quotes"]), dict(_CACHE["info"])

    errors: dict[str, str] = {}
    primary: str | None = None
    quotes: dict[str, ItemQuote] = {}
    for src in order:
        try:
            q = _ADAPTERS[src](cfg)
        except Exception as exc:  # noqa: BLE001
            errors[src] = f"{type(exc).__name__}: {exc}"
            continue
        if q:
            primary, quotes = src, q
            break
        errors[src] = "空结果"
    if primary is None:
        _record_errors(errors)
        raise MarketUnavailable(
            "所有行情源均失败: " + "; ".join(f"{k}: {v}" for k, v in errors.items()),
            errors,
        )

    # 用便宜且互补的源补齐缺失物品（不覆盖主源价格）
    filled: dict[str, int] = {}
    secondary = [s for s in order if s != primary and s in ("moligod", "kkrb")]
    for src in secondary:
        if src == "kkrb" and primary != "moligod":
            continue  # 主源已是全量(zxfps)时，kkrb 的少量价格无增量价值
        try:
            extra = _ADAPTERS[src](cfg)
        except Exception as exc:  # noqa: BLE001
            errors.setdefault(src, f"补源失败: {type(exc).__name__}: {exc}")
            continue
        added = 0
        for k, q in extra.items():
            if k not in quotes:
                quotes[k] = q
                added += 1
        if added:
            filled[src] = added

    now = time.time()
    last_source = primary
    last_sources = {primary: len(quotes) - sum(filled.values()), **filled}
    last_updated = now
    _record_errors(errors)
    info = {
        "source": primary,
        "sources": dict(last_sources),
        "updated_at": now,
        "count": len(quotes),
        "filled": dict(filled),
        "errors": dict(errors),
    }
    _CACHE.update(key=cache_key, ts=now, quotes=dict(quotes), info=dict(info))
    return quotes, info


def fetch_all(cfg: dict | None = None, force: bool = False) -> dict[str, ItemQuote]:
    """按 ``cfg["market"]["source_order"]`` 取全量行情；全部失败抛 ``MarketUnavailable``。"""
    quotes, _info = fetch_all_detailed(cfg, force=force)
    return quotes


def fetch_core(cfg: dict | None = None, force: bool = False) -> dict[str, ItemQuote]:
    """快速行情（<2s）：moligod + kkrb，供 GUI 按钮/游戏中核价使用。

    覆盖所有配方产物与材料；不含全量物品与涨跌历史。两个源都失败抛 ``MarketUnavailable``。
    """
    errors: dict[str, str] = {}
    quotes: dict[str, ItemQuote] = {}
    for src in ("moligod", "kkrb"):
        try:
            q = _ADAPTERS[src](cfg)
        except Exception as exc:  # noqa: BLE001
            errors[src] = f"{type(exc).__name__}: {exc}"
            continue
        added = 0
        for k, v in q.items():
            if k not in quotes:
                quotes[k] = v
                added += 1
    if not quotes:
        _record_errors(errors)
        raise MarketUnavailable("快速行情源(moligod/kkrb)均失败: "
                                + "; ".join(f"{k}: {v}" for k, v in errors.items()), errors)
    _record_errors(errors)
    return quotes


def fetch_item(name: str, cfg: dict | None = None, slow: bool = False) -> ItemQuote | None:
    """单物品核价（游戏中用）。先查缓存/快速源，``slow=True`` 时再用 zxfps 全量目录兜底。"""
    # 1) 已缓存的全量行情
    if _CACHE["quotes"]:
        q = lookup_item(_CACHE["quotes"], name)
        if q is not None:
            return q
    # 2) 快速源
    try:
        fast = fetch_core(cfg)
        q = lookup_item(fast, name)
        if q is not None:
            return q
    except MarketUnavailable:
        pass
    # 3) zxfps 全量（约 40~70s，可选）
    if slow:
        try:
            q = lookup_item(fetch_zxfps(cfg), name)
            if q is not None:
                return q
        except Exception:  # noqa: BLE001
            pass
    return None


def load_quotes_json(path: str | Path) -> dict[str, ItemQuote]:
    """从 ``research/market/samples/*.json`` 快照恢复 quotes（离线复算/测试用）。"""
    with open(path, "r", encoding="utf-8") as f:
        payload = json.load(f)
    items = payload.get("payload", {}).get("items", payload.get("items", {}))
    quotes: dict[str, ItemQuote] = {}
    if isinstance(items, dict):
        for key, val in items.items():
            if not isinstance(val, dict):
                continue
            quotes[norm_name(key)] = ItemQuote(
                name=val.get("name", key),
                price=int(val.get("price") or 0),
                source=val.get("source", "snapshot"),
                ts=float(val.get("ts") or 0) or time.time(),
                change_1d=val.get("change_1d"),
                change_7d=val.get("change_7d"),
                change_30d=val.get("change_30d"),
                volume=val.get("volume"),
            )
    return quotes


# ---------------------------------------------------------------------------
# 自检 CLI：python -m dfauto.market.sources
# ---------------------------------------------------------------------------
def main(argv: Iterable[str] | None = None) -> int:
    import argparse
    import sys
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass
    parser = argparse.ArgumentParser(description="行情源自检")
    parser.add_argument("--source", default=None, help="只测某个源: zxfps/moligod/kkrb/dfapi")
    parser.add_argument("--item", default=".300 BLK TTV", help="顺便查一个物品")
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.source:
        fn = _ADAPTERS.get(args.source)
        if not fn:
            print(f"未知源 {args.source!r}，可选: {', '.join(SOURCES)}")
            return 2
        t = time.time()
        try:
            q = fn(None)
        except Exception as exc:  # noqa: BLE001
            print(f"[{args.source}] 失败: {type(exc).__name__}: {exc}")
            return 1
        print(f"[{args.source}] OK {len(q)} 条, {time.time() - t:.2f}s")
        for name in (".300 BLK TTV", "高级燃料", "航天冷却剂", "海盗弯刀", "盒装挂耳咖啡"):
            hit = lookup_item(q, name)
            print(f"  {name}: {hit.price if hit else '缺失'}")
        return 0
    t = time.time()
    try:
        quotes, info = fetch_all_detailed(None, force=True)
    except MarketUnavailable as exc:
        print(f"全部失败: {exc}")
        return 1
    print(f"主源={info['source']} 共 {info['count']} 条, 用 {time.time() - t:.1f}s")
    print(f"  补源: {info['filled']}  错误: {info['errors']}")
    q = lookup_item(quotes, args.item)
    print(f"  {args.item}: {q.price if q else '缺失'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
