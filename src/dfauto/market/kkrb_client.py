# -*- coding: utf-8 -*-
"""
kkrb_client.py — 三角洲行动一图流 kkrb.net 备用数据客户端
================================================================================

为什么需要它：zxfps 的制造接口只给“已扣材料后的收益”，**不公开配方和材料单价**；
而 kkrb 的 getOVData 接口直接返回：
  * spData.{tech|workbench|pharmacy|armory}：四个设施当前最赚产物的完整配方
        itemName / itemID / productionTime / requiredLevel / perCount(每批数量)
        totalMaterialLists[{itemName,itemID,count,perPrice,totalPrice}]
        totalMaterialValue / singlePrice / profit / yesterdayHighestPrice / priceCurve
  * sphData：同上（带 pic）
  * smpData：收集品现价 + 昨日最高/最低 + 20 分钟粒度曲线（移动电缆/镜头/航天冷却剂/盒装挂耳咖啡）
  * hapData：子弹价格曲线（20 分钟粒度）
  * dtaData：部分子弹的制造配方（5.45x39mm BT 等 5 种）
  * bdData：地图密码（与 zxfps map_pwd 完全一致）
  * ariiData：研发部门集市兑换活动
  * bcicData：容器能量表

接口逆向（2026-11-14 实测）：
  1. GET  https://www.kkrb.net/?viewpage=view%2Foverview
     取两个 Cookie：PHPSESSID、csrf_token
  2. POST https://www.kkrb.net/getOVData
     body: globalData=false   (application/x-www-form-urlencoded)
     headers: X-Requested-With: XMLHttpRequest
              X-CSRF-Token: <csrf_token>
              Referer/Origin: https://www.kkrb.net
     响应: {"code":1,"msg":"获取成功","data":{...}}   (~200 KB)
  3. 更新粒度：priceCurve 每 20 分钟一个点，最新点可能滞后 ≤20 分钟；单次 200KB，建议缓存 10 分钟。

注意：kkrb 只给“每设施 Top1 + 少量指定物品”的配方，不是全量配方库；
      全量制造收益请用 zxfps_client.fetch_craft_profit()。两者配合：
      zxfps 负责“哪个产物最赚”，kkrb 负责“这个产物需要哪些材料、材料多少钱”。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any, Dict, List, Optional

try:
    import requests
except ImportError as exc:  # pragma: no cover
    raise SystemExit("需要 requests：pip install requests") from exc

KKRB_BASE = "https://www.kkrb.net"
OVERVIEW_URL = KKRB_BASE + "/?viewpage=view%2Foverview"
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

FACILITY_KEYS = {
    "tech": "技术中心",
    "workbench": "工作台",
    "pharmacy": "制药台",
    "armory": "防具台",
}


class KkrbError(RuntimeError):
    pass


class KkrbClient:
    """kkrb.net 备用数据客户端（配方 / 材料单价 / 价格曲线）。"""

    def __init__(self, timeout: float = 30.0, retries: int = 2, user_agent: str = DEFAULT_UA,
                 cache_ttl: int = 600) -> None:
        self.timeout = timeout
        self.retries = retries
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": user_agent})
        self.cache_ttl = cache_ttl
        self._overview: Optional[Dict[str, Any]] = None
        self._overview_at = 0.0

    # -- 基础 --------------------------------------------------------------
    def _init_csrf(self) -> None:
        resp = self.session.get(OVERVIEW_URL, timeout=self.timeout)
        resp.raise_for_status()
        if not self.session.cookies.get("csrf_token"):
            raise KkrbError("kkrb 未下发 csrf_token cookie")

    def fetch_overview(self, force: bool = False) -> Dict[str, Any]:
        """拉取 getOVData 全量（约 200KB），返回 data 字典；默认缓存 10 分钟。"""
        if not force and self._overview is not None and time.time() - self._overview_at < self.cache_ttl:
            return self._overview
        last_exc: Optional[Exception] = None
        for attempt in range(self.retries + 1):
            try:
                self._init_csrf()
                csrf = self.session.cookies.get("csrf_token")
                headers = {
                    "X-Requested-With": "XMLHttpRequest",
                    "X-CSRF-Token": csrf,
                    "Referer": OVERVIEW_URL,
                    "Origin": KKRB_BASE,
                    "Content-Type": "application/x-www-form-urlencoded",
                }
                resp = self.session.post(KKRB_BASE + "/getOVData", data={"globalData": "false"},
                                         headers=headers, timeout=self.timeout)
                resp.raise_for_status()
                payload = resp.json()
                if payload.get("code") != 1:
                    raise KkrbError(f"getOVData code={payload.get('code')} msg={payload.get('msg')}")
                self._overview = payload.get("data") or {}
                self._overview_at = time.time()
                return self._overview
            except Exception as exc:
                last_exc = exc
                time.sleep(0.6 * (attempt + 1))
        raise KkrbError(f"kkrb getOVData 失败: {last_exc!r}")

    # -- 业务 --------------------------------------------------------------
    def fetch_recipes(self, facility: Optional[str] = None) -> List[Dict[str, Any]]:
        """四设施当前最赚产物的配方（材料明细 + 单件售价 + 利润 + 每批数量）。

        facility: None=全部；或 tech/workbench/pharmacy/armory；或中文名。
        返回每条包含 facility/facility_key 与 kkrb 原始字段。
        """
        data = self.fetch_overview()
        sp = data.get("spData") or {}
        out: List[Dict[str, Any]] = []
        for key, item in sp.items():
            name = FACILITY_KEYS.get(key, key)
            if facility:
                f = str(facility).strip().lower()
                if f not in (key, name.lower(), name):
                    continue
            record = dict(item)
            record["facility_key"] = key
            record["facility"] = name
            record["material_cost"] = record.get("totalMaterialValue")
            record["batch_profit"] = record.get("profit")
            out.append(record)
        return out

    def fetch_material_prices(self) -> Dict[str, Any]:
        """材料单价表：来自四个设施配方的 perPrice + smpData 当前价。

        返回 {材料名: {"perPrice": 单价, "count": 在多少个配方中出现, "source": "recipe|smpData"}}
        注意：高级燃料/钛合金这类“军需处兑换”材料没有交易行价格，
        kkrb 用兑换成本折算（如 高级燃料=93116），并标注“(军需处兑换)”。
        """
        data = self.fetch_overview()
        agg: Dict[str, Any] = {}
        for item in (data.get("spData") or {}).values():
            for mat in item.get("totalMaterialLists") or []:
                name = mat.get("itemName") or ""
                if not name:
                    continue
                entry = agg.setdefault(name, {
                    "perPrice": mat.get("perPrice"),
                    "itemID": mat.get("itemID"),
                    "appearances": 0,
                    "source": "recipe",
                })
                entry["appearances"] += 1
                if entry.get("perPrice") is None:
                    entry["perPrice"] = mat.get("perPrice")
        for item in data.get("smpData") or []:
            name = item.get("itemName") or ""
            if not name:
                continue
            agg[name] = {
                "perPrice": item.get("currectPrice"),
                "itemID": item.get("itemID"),
                "yesterday_high": item.get("yesterdayHighestPrice"),
                "yesterday_low": item.get("yesterdayLowestPrice"),
                "source": "smpData",
            }
        return agg

    def fetch_price_curve(self, name: str) -> Dict[str, Any]:
        """按名称取 20 分钟粒度价格曲线。

        name 可为物品名（含子弹/收集品/四设施产物）或 zxfps 的 id 无关；
        返回 {"name":..., "labels":[YYYYMMDDHHmm...], "values":[...], "source":...}
        """
        data = self.fetch_overview()
        target = name.strip().lower()

        def match(obj: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            nm = str(obj.get("itemName") or obj.get("objectName") or "")
            return obj if target in nm.lower() or nm.lower() in target else None

        for item in (data.get("spData") or {}).values():
            if match(item) and item.get("priceCurve"):
                curve = item["priceCurve"]
                return {"name": item.get("itemName"), "labels": list(curve.keys()),
                        "values": list(curve.values()), "source": "spData.priceCurve"}
        for key in ("hapData", "smpData"):
            for item in data.get(key) or []:
                if match(item):
                    curve = item.get("prices") or item.get("priceCurve")
                    if curve:
                        return {"name": item.get("objectName") or item.get("itemName"),
                                "labels": list(curve.keys()), "values": list(curve.values()),
                                "source": f"{key}.priceCurve"}
        raise KkrbError(f"kkrb 曲线里没有 {name!r}（只有 Top 产物/子弹/4 个收集品）")

    def fetch_ammo_prices(self) -> List[Dict[str, Any]]:
        """kkrb 的子弹价格曲线（20 分钟粒度，504 点/物品，10 个物品）。"""
        return self.fetch_overview().get("hapData") or []

    def fetch_map_pwd(self) -> Dict[str, Any]:
        """地图密码（与 zxfps map_pwd 一致，可交叉校验）。"""
        return self.fetch_overview().get("bdData") or {}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="kkrb.net 备用数据客户端（配方/材料/曲线）")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_recipe = sub.add_parser("recipes", help="四设施当前最赚产物配方")
    p_recipe.add_argument("--facility", default=None)
    sub.add_parser("materials", help="材料单价表")
    p_curve = sub.add_parser("curve", help="20 分钟价格曲线")
    p_curve.add_argument("name")
    args = parser.parse_args(argv)

    client = KkrbClient()
    if args.cmd == "recipes":
        for r in client.fetch_recipes(args.facility):
            print(f"[{r['facility']}] {r['itemName']}  "
                  f"每批 {r.get('perCount')} 件, 单件 {r.get('singlePrice')}, "
                  f"利润 {r.get('profit'):.1f}, 材料成本 {r.get('totalMaterialValue')}")
            for m in r.get("totalMaterialLists") or []:
                print(f"    - {m.get('itemName')} x{m.get('count')} @ {m.get('perPrice')} = {m.get('totalPrice')}")
    elif args.cmd == "materials":
        mats = client.fetch_material_prices()
        for name, info in sorted(mats.items(), key=lambda kv: -(kv[1].get("perPrice") or 0)):
            print(f"{name:28s} {info.get('perPrice')}  ({info.get('source')})")
    elif args.cmd == "curve":
        curve = client.fetch_price_curve(args.name)
        print(json.dumps({"name": curve["name"], "source": curve["source"],
                          "n": len(curve["labels"]),
                          "last": dict(zip(curve["labels"][-5:], curve["values"][-5:]))},
                         ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
