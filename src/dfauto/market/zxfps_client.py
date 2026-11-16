# -*- coding: utf-8 -*-
"""
zxfps_client.py — 三角洲行动工具站 (https://tool.zxfps.com) 数据客户端
================================================================================

逆向结论（2026-11-14 实测，详见 docs/zxfps_api.md）：
  * 站点是 Vue2 + jQuery 的“服务端渲染静态页 + 纯前端 XHR”结构，不是 Nuxt。
  * API 与页面同源，统一前缀 /api/sjz/ 。
  * 所有 API 不需要登录、不需要 Cookie，但每个请求必须带两个查询参数：
        timestamp = 当前 Unix 秒（服务器只接受“现在”，偏差约 -2s ~ +8s 内；
                    本客户端会自动用服务器 Date 头校准本机时钟并重试）
        token     = md5( str(timestamp) + md5( query + str(timestamp) ) + SALT )
    SALT = "私自使用，后果自负！我方保留起诉权利！"   (来自 /static/js/token.js 的
           jsjiami.com.v5 混淆代码，通过 Node 沙箱调用 GetPath() 抓取真实入参还原)
  * 响应 Content-Type: text/plain; charset=utf-8，body 是 UTF-8 JSON，形如
        {"code":0,"message":"成功","msg":"成功","data": ...}
    未知路径返回 HTTP 200 + 空 body（不是 404），注意判断。
  * 无 CORS 头，浏览器跨域 fetch 会被拦；服务端/本地 Python 调用正常。

主要数据对象：
  item_list    物品列表（子弹/枪/头盔/护甲/胸挂/背包/消耗品/收集品/钥匙卡），
               含 price(当前价) / bl(24h涨跌%) / day_7_price+day_7_bl / day_30_price+day_30_bl
  manufacture  特勤处四个台的制造收益：price=总收益(哈夫币/批), price_hour=每小时收益,
               period=制造小时数；四个台 t=1 技术中心 / 2 工作台 / 3 制药台 / 4 防具台
  hour / day   历史价格序列：hour=近72小时(72点)，day=7/30天
  price        单个物品的价格+涨跌摘要
  item_info    物品详情（名称/类型/重量/尺寸/描述，描述里会写“禁止交易”）

已知不可得（TODO，需要接其它数据源）：
  * TODO(recipe):      配方/材料消耗明细——zxfps 不提供；制造收益 price 已扣材料但不给明细。
  * TODO(material):    高级燃料(237)、中级/高级子弹生产零件(263/208)、燃油(292) 游戏内禁止交易，
                       无市场价、无历史；成本只能由配方反推。
  * TODO(name_map):    物品名与游戏内名称的完整映射表——目前靠 id 对齐（manufacture.name 有重名）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Dict, Iterable, List, Optional

try:
    import requests
except ImportError as exc:  # pragma: no cover
    raise SystemExit("需要 requests：pip install requests") from exc

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
BASE_URL = "https://tool.zxfps.com"
API_PREFIX = "/api/sjz"
SALT = "私自使用，后果自负！我方保留起诉权利！"
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

# 特勤处设施代号（与站点 t 参数一一对应）
FACILITIES = {
    1: "技术中心",
    2: "工作台",
    3: "制药台",
    4: "防具台",
}
FACILITY_ALIASES = {
    "技术中心": 1, "tech": 1, "技术": 1, "1": 1,
    "工作台": 2, "workbench": 2, "工作": 2, "2": 2,
    "制药台": 3, "pharmacy": 3, "制药": 3, "3": 3,
    "防具台": 4, "armor": 4, "防具": 4, "4": 4,
}

# item_list 的 a 参数取值
ITEM_CATEGORIES = {
    "ammo": "子弹",
    "gun": "武器",
    "helmet": "头盔",
    "armor": "护甲",
    "chest": "胸挂",
    "bag": "背包",
    "consume": "消耗品",
    "collection": "收集品",
    "keys": "钥匙卡",  # a= 空 + mid= 分类
}

PROJECT_ROOT = os.environ.get("DFAUTO_ROOT", r"D:\DELL\Documents\DFAuto")
CACHE_DIR = os.path.join(PROJECT_ROOT, "data", "zxfps")


def _md5(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def _now_ts() -> int:
    return int(time.time())


# ---------------------------------------------------------------------------
# 客户端
# ---------------------------------------------------------------------------
class ZxfpsError(RuntimeError):
    """接口返回 code != 0 或网络/签名失败。"""


class ZxfpsClient:
    """tool.zxfps.com 数据客户端（只用 requests）。

    典型用法::

        c = ZxfpsClient()
        ammo = c.fetch_ammo_prices()                 # 子弹实时价 + 7/30 日涨跌
        top  = c.fetch_craft_profit(2)               # 工作台各产物每小时/总利润
        p    = c.fetch_item_price(".300 BLK TAC-TX") # 单物品价格
        h    = c.fetch_price_history(".300 BLK TAC-TX", "30d")
    """

    def __init__(
        self,
        base_url: str = BASE_URL,
        timeout: float = 15.0,
        retries: int = 3,
        user_agent: str = DEFAULT_UA,
        cache_ttl: int = 300,
        verbose: bool = False,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.retries = retries
        self.user_agent = user_agent
        self.cache_ttl = cache_ttl
        self.verbose = verbose
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": user_agent, "Referer": self.base_url + "/sjz/"})
        self._clock_offset = 0.0  # server_now - local_now
        self._clock_synced_at = 0.0
        self._catalog: Optional[List[Dict[str, Any]]] = None
        self._catalog_at = 0.0

    # -- 基础设施 ----------------------------------------------------------
    def _log(self, *args: Any) -> None:
        if self.verbose:
            print("[zxfps]", *args, file=sys.stderr)

    def sync_clock(self, force: bool = False) -> float:
        """用服务器 Date 头校准本机时钟偏移，返回 offset 秒。

        站点签名时间窗极窄（实测本机比服务器慢 3s 即 403），
        所以每次失败重试前都应该重新校准。
        """
        if not force and time.time() - self._clock_synced_at < 60:
            return self._clock_offset
        try:
            resp = self.session.head(self.base_url + "/", timeout=self.timeout)
            date_hdr = resp.headers.get("Date")
            if date_hdr:
                server_dt = parsedate_to_datetime(date_hdr)
                if server_dt.tzinfo is None:
                    server_dt = server_dt.replace(tzinfo=timezone.utc)
                server_ts = server_dt.timestamp()
                self._clock_offset = server_ts - time.time()
        except Exception as exc:  # 校准失败不致命，退回本机时钟
            self._log("clock sync failed:", exc)
        self._clock_synced_at = time.time()
        return self._clock_offset

    def _sign(self, query: str) -> str:
        """生成 `?query&token=..&timestamp=..`（query 为空时特殊处理）。"""
        ts = int(time.time() + self._clock_offset)
        token = _md5(f"{ts}{_md5(f'{query}{ts}')}{SALT}")
        if query:
            return f"?{query}&token={token}&timestamp={ts}"
        return f"?token={token}&timestamp={ts}"

    @staticmethod
    def _to_query(params: Optional[Dict[str, Any]]) -> str:
        """按调用方给定顺序拼 query（顺序参与签名，必须与站点一致）。"""
        if not params:
            return ""
        parts = []
        for key, value in params.items():
            if value is None:
                continue
            parts.append(f"{key}={value}")
        return "&".join(parts)

    def _request(self, path: str, query: str = "", raw: bool = False):
        url = self.base_url + path + self._sign(query)
        last_exc: Optional[Exception] = None
        for attempt in range(self.retries + 1):
            try:
                resp = self.session.get(url, timeout=self.timeout)
                if resp.status_code == 403:  # 时间戳过期/时钟偏差
                    self._log(f"403 on {path}, resync clock and retry ({attempt + 1})")
                    self.sync_clock(force=True)
                    url = self.base_url + path + self._sign(query)
                    time.sleep(0.2 * (attempt + 1))
                    continue
                resp.raise_for_status()
                return resp if raw else resp.json()
            except Exception as exc:
                last_exc = exc
                self._log(f"request error {path}: {exc!r}")
                time.sleep(0.5 * (attempt + 1))
                url = self.base_url + path + self._sign(query)
        raise ZxfpsError(f"{path} 请求失败: {last_exc!r}")

    def _get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        payload = self._request(f"{API_PREFIX}{path}", self._to_query(params))
        if not isinstance(payload, dict) or payload.get("code") != 0:
            msg = payload.get("msg") if isinstance(payload, dict) else payload
            raise ZxfpsError(f"{path} 返回异常 code={payload.get('code') if isinstance(payload, dict) else '?'} msg={msg}")
        return payload.get("data")

    # -- 物品目录 ----------------------------------------------------------
    def iter_item_list(
        self,
        category: str,
        grade: int = -1,
        top: str = "1-2",
        max_pages: int = 80,
        sleep: float = 0.2,
    ) -> Iterable[Dict[str, Any]]:
        """分页遍历某个分类的全部物品。category 见 ITEM_CATEGORIES。"""
        if category == "keys":
            for mid in range(0, 8):
                yield from (self._get("/item_list", {"a": "", "top": top, "p": 1, "mid": mid}) or [])
            return
        page = 1
        total: Optional[int] = None
        got = 0
        while page <= max_pages:
            params = {"a": category, "top": top, "p": page, "grade": grade}
            query = self._to_query(params)
            payload = self._request(f"{API_PREFIX}/item_list", query)
            if not isinstance(payload, dict) or payload.get("code") != 0:
                raise ZxfpsError(f"item_list {category} p{page} 异常: {payload}")
            if total is None:
                total = payload.get("count") or 0
            rows = payload.get("data") or []
            for row in rows:
                row.setdefault("category", category)
                yield row
            got += len(rows)
            if not rows or got >= total:
                break
            page += 1
            time.sleep(sleep)

    def fetch_item_catalog(self, force: bool = False, categories: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        """全部可交易物品（约 1000+ 条，含 24h/7d/30d 涨跌字段）。结果在内存缓存 cache_ttl 秒。"""
        if not force and self._catalog is not None and time.time() - self._catalog_at < self.cache_ttl:
            return self._catalog
        cats = categories or ["ammo", "gun", "helmet", "armor", "chest", "bag", "consume", "collection", "keys"]
        seen: Dict[Any, Dict[str, Any]] = {}
        for cat in cats:
            for row in self.iter_item_list(cat):
                if row.get("id") is not None and row["id"] not in seen:
                    row["category"] = cat
                    seen[row["id"]] = row
        self._catalog = list(seen.values())
        self._catalog_at = time.time()
        return self._catalog

    @staticmethod
    def _match_rows(rows: List[Dict[str, Any]], keyword: str) -> List[Dict[str, Any]]:
        kw = keyword.lower()
        exact = [r for r in rows if str(r.get("name", "")).lower() == kw]
        if exact:
            return exact
        return [r for r in rows if kw in str(r.get("name", "")).lower()]

    def search_items(self, keyword: str, category: Optional[str] = None) -> List[Dict[str, Any]]:
        rows = self.fetch_item_catalog()
        if category:
            rows = [r for r in rows if r.get("category") == category]
        return self._match_rows(rows, keyword)

    def find_item(self, name: str, category: Optional[str] = None) -> Dict[str, Any]:
        hits = self.search_items(name, category)
        if not hits:
            raise ZxfpsError(f"物品不存在: {name!r}")
        if len(hits) > 1:
            self._log(f"{name!r} 命中 {len(hits)} 条，取第一条: {hits[0].get('name')} (id={hits[0].get('id')})")
        return hits[0]

    def fetch_item_info(self, item_id: int) -> Dict[str, Any]:
        """物品详情：name/m_type/grade/weight/width/length/desc（desc 会注明能否交易）。"""
        return self._get("/item_info", {"id": item_id}) or {}

    # -- 业务函数 ----------------------------------------------------------
    def fetch_ammo_prices(self) -> List[Dict[str, Any]]:
        """子弹实时价格 + 24h/7d/30d 涨跌（用于判断“价格潮汐”）。

        返回字段：id, name, grade, price, bl(24h%), day_7_price, day_7_bl,
                 day_30_price, day_30_bl, oid, pic, category
        """
        return [r for r in self.fetch_item_catalog() if r.get("category") == "ammo"]

    def fetch_price(self, item_id: int) -> Dict[str, Any]:
        """单个物品的价格摘要（比 item_list 多一个 price 字段的轻量接口）。"""
        return self._get("/price", {"id": item_id}) or {}

    def fetch_item_price(self, name: str) -> Dict[str, Any]:
        """按名称（中文/英文/物品 id）取当前价 + 7/30 日涨跌。

        返回额外字段 tradable：
          * False -> 游戏内“禁止交易”(isGet=0/oid=0)，price 恒为 0，没有真实市场价格，
            该物品无法在交易行买到，其成本只能由配方反推（本 API 不提供配方）。
        """
        item = self.find_item(str(name))
        data = dict(item)
        try:  # 用 /price 覆盖，保证拿到最新值
            data.update(self.fetch_price(int(item["id"])))
        except ZxfpsError:
            pass
        data["tradable"] = bool(data.get("isGet")) and bool(data.get("oid")) and (data.get("price") or 0) > 0
        return data

    def fetch_craft_profit(self, facility: Any = 1) -> List[Dict[str, Any]]:
        """特勤处某台的全部制造产物收益，按每小时收益降序。

        facility: 1/2/3/4 或 "技术中心"/"工作台"/"制药台"/"防具台"
        返回字段：id, name, grade, price(总收益/批), price_hour(每小时收益),
                 period(制造小时), oid, pic, primaryClass, secondClass, secondClassCN
        注意：price 已由站点扣过材料成本，本站不公开配方与材料明细（见 docs）。
        """
        t = FACILITY_ALIASES.get(str(facility).strip().lower(), None)
        if t is None:
            t = FACILITY_ALIASES.get(str(facility).strip())
        if t is None:
            raise ZxfpsError(f"未知设施: {facility!r}（可用 1-4 或 技术中心/工作台/制药台/防具台）")
        rows = self._get("/manufacture", {"t": t}) or []
        rows.sort(key=lambda r: (r.get("price_hour") or 0), reverse=True)
        for row in rows:
            row["facility"] = FACILITIES[t]
            row["facility_t"] = t
        return rows

    def fetch_all_craft_profit(self) -> Dict[str, List[Dict[str, Any]]]:
        """四个台的制造收益一次拉全。"""
        return {FACILITIES[t]: self.fetch_craft_profit(t) for t in FACILITIES}

    def fetch_price_history(self, item: Any, kind: str = "30d") -> Dict[str, List[Any]]:
        """历史价格序列。

        item: 物品名或物品 id
        kind: "72h" -> 近72小时；"7d"/"30d" -> 近7/30天
        返回 {"labels": [...], "values": [...]}
        """
        item_id = item
        if isinstance(item, str):
            item_id = self.find_item(item)["id"]
        kind = kind.lower()
        if kind in ("72h", "hour", "3d"):
            params = {"id": int(item_id)}
            path = "/hour"
        elif kind in ("7d", "day7", "7"):
            params = {"id": int(item_id), "day": 7}
            path = "/day"
        elif kind in ("30d", "day30", "30"):
            params = {"id": int(item_id), "day": 30}
            path = "/day"
        else:
            raise ZxfpsError(f"不支持的历史周期: {kind!r}（72h/7d/30d）")
        payload = self._request(f"{API_PREFIX}{path}", self._to_query(params))
        # 不可交易物品（isGet=0 / 禁止交易）没有历史数据：code=400 且 data=[]
        if not isinstance(payload, dict) or payload.get("code") != 0:
            code = payload.get("code") if isinstance(payload, dict) else None
            return {"labels": [], "values": [], "available": False, "code": code}
        data = payload.get("data") or {}
        values = data.get("b") or []
        return {"labels": data.get("a") or [], "values": values, "available": bool(values)}

    def fetch_tops(self, category: str = "ammo", period: str = "7-1", num: int = 5) -> List[Dict[str, Any]]:
        """涨跌榜 Top5。period: ''|1|7-1|7-2|30-1|30-2（1=当日，7/30 天，-1/-2=跌/涨）。"""
        return self._get("/item_top", {"num": num, "a": category, "top": period, "grade": -1}) or []

    def fetch_ammo_pack(self) -> Dict[str, List[Dict[str, Any]]]:
        """子弹自选包收益：{包名: [{id,name,price,num,sy_price,bl,...}]}。"""
        return self._get("/ammo_pack") or {}

    def fetch_ammo_day(self, grade: int = -1, mid: int = 0) -> List[Dict[str, Any]]:
        """子弹低价补货预测（按小时分组）。"""
        return self._get("/ammo_day", {"mid": mid, "grade": grade}) or []

    def fetch_ammo_zr_yc(self, grade: int = -1) -> List[Dict[str, Any]]:
        """昨日倒子弹最高收益。"""
        return self._get("/ammo_zr_yc", {"grade": grade}) or []

    def fetch_keys_day(self, mid: int = 0) -> List[Dict[str, Any]]:
        """钥匙卡低价补货预测（按小时分组）。"""
        return self._get("/keys_day", {"mid": mid}) or []

    def fetch_keys_day_yc(self, mid: int = 0) -> List[Dict[str, Any]]:
        """【明日】钥匙卡价格预测。"""
        return self._get("/keys_day_yc", {"mid": mid}) or []

    def fetch_map_pwd(self) -> Dict[str, Any]:
        """今日地图密码：{"a": ["4256","2026-11-14"], ...}（a-f 六张图）。"""
        return self._get("/map_pwd") or {}

    def fetch_jzv3(self, what: str = "tj", lv: int = 0) -> Any:
        """卡战备系统数据。what: tj(统计)/pj(配件)/gunList(枪)/zb(装备,需 lv)。"""
        if what == "zb":
            return self._get("/jzv3_zb", {"lv": lv})
        return self._get(f"/jzv3_{what}") or {}

    # -- 明确不可得的能力（TODO） -----------------------------------------
    def fetch_recipe(self, item_id: int) -> Dict[str, Any]:
        """TODO(recipe): 取制造配方/材料消耗。

        zxfps 全站接口已逐一探测（item_list/item_info/price/hour/day/manufacture/
        item_top/jzv3_*/item_jz_list），**没有任何接口返回配方或材料明细**；
        制造接口只给“已扣材料后的总收益/每小时收益”。
        需要另行接入游戏数据挖掘或社区配方表（如 orzice 停更仓库的静态数据）。
        """
        raise ZxfpsError(
            "zxfps 不提供制造配方接口（TODO: 接入游戏数据/社区配方表）；"
            "只能使用 fetch_craft_profit() 返回的已扣材料收益"
        )

    def fetch_material_cost(self, item_id: int) -> Dict[str, Any]:
        """TODO(material): 取材料单价。

        高级燃料(237)、中级子弹生产零件(263)、高级子弹生产零件(208)、燃油(292)
        在游戏内禁止交易，接口返回 price=0 / isGet=0 / oid=0，无任何行情；
        其余材料可直接用 fetch_item_price() 取价。
        """
        raise ZxfpsError(
            "该材料在游戏内禁止交易，zxfps 无价格（TODO: 用配方反推或接外部材料成本表）"
        )


# ---------------------------------------------------------------------------
# 便捷函数（模块级）
# ---------------------------------------------------------------------------
_default_client: Optional[ZxfpsClient] = None


def get_client() -> ZxfpsClient:
    global _default_client
    if _default_client is None:
        _default_client = ZxfpsClient()
    return _default_client


def fetch_ammo_prices() -> List[Dict[str, Any]]:
    """子弹实时价 + 涨跌（模块级快捷函数）。"""
    return get_client().fetch_ammo_prices()


def fetch_craft_profit(facility: Any = 1) -> List[Dict[str, Any]]:
    """特勤处制造收益（模块级快捷函数）。"""
    return get_client().fetch_craft_profit(facility)


def fetch_item_price(name: str) -> Dict[str, Any]:
    """单物品价格（模块级快捷函数）。"""
    return get_client().fetch_item_price(name)


def fetch_price_history(name: Any, kind: str = "30d") -> Dict[str, List[Any]]:
    """历史价格（模块级快捷函数）。"""
    return get_client().fetch_price_history(name, kind)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _print_table(rows: List[Dict[str, Any]], columns: List[tuple], limit: int = 20) -> None:
    if not rows:
        print("(空)")
        return
    widths = []
    for _, title in columns:
        widths.append(max(len(title), 12))
    header = "  ".join(title.ljust(w) for (_, title), w in zip(columns, widths))
    print(header)
    print("-" * len(header))
    for row in rows[:limit]:
        cells = []
        for key, _ in columns:
            value = row.get(key, "")
            if isinstance(value, float):
                value = f"{value:.2f}"
            cells.append(str(value).ljust(widths[len(cells)]))
        print("  ".join(cells))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="tool.zxfps.com 数据客户端")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_ammo = sub.add_parser("ammo", help="子弹价格与涨跌")
    p_ammo.add_argument("--top", type=int, default=20, help="显示条数")

    p_craft = sub.add_parser("craft", help="特勤处制造收益")
    p_craft.add_argument("facility", help="1/2/3/4 或 技术中心/工作台/制药台/防具台")
    p_craft.add_argument("--top", type=int, default=20)

    p_price = sub.add_parser("price", help="按名称查价")
    p_price.add_argument("name")

    p_hist = sub.add_parser("history", help="历史价格序列")
    p_hist.add_argument("name")
    p_hist.add_argument("--kind", default="30d", choices=["72h", "7d", "30d"])

    p_map = sub.add_parser("map", help="今日地图密码")

    args = parser.parse_args(argv)
    client = ZxfpsClient(verbose=True)
    client.sync_clock()

    if args.cmd == "ammo":
        rows = sorted(client.fetch_ammo_prices(), key=lambda r: r.get("bl") or 0, reverse=True)
        _print_table(rows, [("id", "id"), ("name", "名称"), ("grade", "级"), ("price", "现价"),
                            ("bl", "24h%"), ("day_7_bl", "7d%"), ("day_30_bl", "30d%")], args.top)
    elif args.cmd == "craft":
        rows = client.fetch_craft_profit(args.facility)
        _print_table(rows, [("id", "id"), ("name", "产物"), ("grade", "级"), ("period", "小时"),
                            ("price_hour", "时利"), ("price", "总利")], args.top)
    elif args.cmd == "price":
        data = client.fetch_item_price(args.name)
        print(json.dumps({k: data.get(k) for k in ("id", "name", "price", "bl", "day_7_price", "day_7_bl",
                                                   "day_30_price", "day_30_bl", "category")},
                         ensure_ascii=False, indent=2))
    elif args.cmd == "history":
        data = client.fetch_price_history(args.name, args.kind)
        print(json.dumps(data, ensure_ascii=False))
    elif args.cmd == "map":
        print(json.dumps(client.fetch_map_pwd(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
