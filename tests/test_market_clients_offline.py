"""Market HTTP 客户端离线测试：签名/查询/缓存/错误映射/配方转换（零网络）."""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto.market import kkrb_client as K  # noqa: E402
from dfauto.market import zxfps_client as Z  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: object, detail: str = "") -> None:
    ok = bool(cond)
    CHECKS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))


class Resp:
    status_code = 200
    headers = {}

    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload

    def raise_for_status(self):
        return None


class ZSession:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def get(self, url, timeout=None):
        self.calls.append(url)
        return Resp(self.payload)

    def head(self, url, timeout=None):
        return Resp({})


class KCookie(dict):
    pass


class KSession:
    def __init__(self, overview):
        self.overview = overview
        self.cookies = KCookie({"csrf_token": "tok"})
        self.get_calls = 0
        self.post_calls = 0

    def get(self, url, timeout=None):
        self.get_calls += 1
        return Resp({})

    def post(self, url, data=None, headers=None, timeout=None):
        self.post_calls += 1
        return Resp({"code": 1, "msg": "ok", "data": self.overview})


def main() -> int:
    # ---- zxfps pure helpers
    check("zxfps md5 稳定", Z._md5("abc") == "900150983cd24fb0d6963f7d28e17f72")
    check("zxfps 查询顺序/跳过 None",
          Z.ZxfpsClient._to_query({"a": 1, "b": None, "c": "x"}) == "a=1&c=x")
    check("zxfps 设施别名", Z.FACILITY_ALIASES["pharmacy"] == 3 and
          Z.FACILITY_ALIASES["技术中心"] == 1)
    c = Z.ZxfpsClient()
    c._clock_offset = 0.0
    c._clock_synced_at = time.time()
    import unittest.mock as mock
    with mock.patch.object(Z.time, "time", return_value=1700000000):
        sig = c._sign("a=1")
    check("zxfps 签名含 token/timestamp", "token=" in sig and "timestamp=1700000000" in sig, sig)
    check("zxfps 空查询签名", c._sign("").startswith("?token="))

    c.session = ZSession({"code": 0, "data": {"ok": 1}})
    check("zxfps _get 返回 data", c._get("/x") == {"ok": 1})
    c.session = ZSession({"code": 7, "msg": "bad"})
    try:
        c._get("/x")
        bad = False
    except Z.ZxfpsError:
        bad = True
    check("zxfps code!=0 抛 ZxfpsError", bad)

    # ---- kkrb transformations
    check("kkrb 设施键", K.FACILITY_KEYS["armory"] == "防具台")
    k = K.KkrbClient()
    k._overview = {
        "spData": {
            "pharmacy": {"itemName": "战地医疗箱", "profit": 100,
                          "totalMaterialValue": 50,
                          "totalMaterialLists": [{"itemName": "材料A", "perPrice": 10,
                                                  "itemID": 1}]},
            "armory": {"itemName": "防弹背心", "profit": 80,
                       "totalMaterialLists": []},
        },
        "smpData": [{"itemName": "材料A", "currectPrice": 11, "itemID": 1}],
    }
    k._overview_at = time.time()
    recipes = k.fetch_recipes("pharmacy")
    check("kkrb fetch_recipes 过滤", len(recipes) == 1 and
          recipes[0]["facility"] == "制药台", str(recipes))
    mats = k.fetch_material_prices()
    check("kkrb 材料价格合并", mats.get("材料A", {}).get("perPrice") == 11, str(mats))
    k._overview["spData"]["pharmacy"]["priceCurve"] = {"202611162300": 123}
    curve = k.fetch_price_curve("战地医疗箱")
    check("kkrb spData 曲线转换", curve.get("values") == [123], str(curve))
    try:
        k.fetch_price_curve("不存在")
        no_curve = False
    except K.KkrbError:
        no_curve = True
    check("kkrb 缺失曲线报错", no_curve)

    k2 = K.KkrbClient()
    k2.session = KSession(k._overview)
    got = k2.fetch_overview(force=True)
    check("kkrb fetch_overview CSRF + POST", got["spData"]["pharmacy"]["itemName"] == "战地医疗箱")
    check("kkrb overview 缓存命中", k2.fetch_overview() is got)
    k3 = K.KkrbClient()
    k3.session = KSession({"x": 1})
    k3.session.cookies.clear()
    try:
        k3.fetch_overview(force=True)
        no_csrf = False
    except K.KkrbError:
        no_csrf = True
    check("kkrb 缺 csrf 报错", no_csrf)

    failed = [c for c in CHECKS if not c[1]]
    print(f"[test_market_clients_offline] {len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
