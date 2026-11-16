# -*- coding: utf-8 -*-
"""由 ui_click_map.json 生成「游戏逻辑路径网」data/ui_network.json (v2).

节点 = 逻辑屏幕（带 OCR 签名），边 = 记忆的点击/按键动作序列。
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAP = json.loads((ROOT / "data" / "ui_click_map.json").read_text(encoding="utf-8"))
OUT = ROOT / "data" / "ui_network.json"

S = MAP["screens"]
CALIBERS = S["tradehall_ammo"]["calibers"]
CRAFT = {"craft_bullets": "工作台", "craft_pharma": "制药台", "craft_armor": "防具台"}
FACILITY = {"facility_bullets": "工作台", "facility_pharma": "制药台", "facility_armor": "防具台"}

TOP_NAV = {
    "仓库": [0.168, 0.051], "特战干员": [0.235, 0.051], "部门": [0.303, 0.051],
    "交易行": [0.371, 0.051], "特勤处": [0.439, 0.051], "改枪台": [0.507, 0.051],
}
ANCHOR = [0.526, 0.894]
PLUS = [0.845, 0.978]

nodes: dict[str, dict] = {
    "lobby": {"layer": 0, "signature": ["行前备战", "显示装备"], "min_hits": 1,
              "domain": "game",
              "note": "3D大厅：顶栏+行前备战；右下角「+」为识别锚点(0.845,0.978)；TAB↔第一人称特勤处"},
    "mode_select": {"layer": 0, "signature": ["烽火地带", "全面战场", "退出游戏"], "min_hits": 2,
                    "note": "开始游戏选择界面"},
    "specops": {"layer": 1, "signature": ["技术中心", "制药台", "防具台", "升级制造"],
                "min_hits": 2, "note": "特勤处总览（升级制造/收藏/钓鱼 tab + 设施卡片）"},
    "specops_3d": {"layer": 1, "signature": ["表情", "张货", "开始游戏"], "min_hits": 1,
                   "priority": 5,
                   "negative": ["行前备战", "交易行", "请输入想要查找的商品", "主仓库"],
                   "note": "第一人称特勤处：大厅 TAB 进入/再 TAB 返回；右下角「表情」识别锚点"},
    "tradehall_buy": {"layer": 1, "signature": ["请输入想要查找的商品"], "min_hits": 1,
                      "negative": ["全部类型", "参考价格", "仓库数量"],
                      "note": "交易行-购买"},
    "tradehall_sell": {"layer": 1, "signature": ["请选择要上架的道具"], "min_hits": 1,
                       "note": "交易行-出售（上架槽位/仓库网格）"},
    "tradehall_history": {"layer": 1, "signature": ["购买记录", "出售记录"], "min_hits": 1,
                          "note": "交易行-交易记录"},
    "tradehall_ammo": {"layer": 1, "signature": ["Magnum", "ACP", "Gauge", "BLK", "x51", "x39",
                                                "x54", "x55", "x42", "x28", "mm"],
                       "min_hits": 1, "priority": 10,
                       "require": ["购买", "出售"],
                       "negative": ["参考价格", "仓库数量", "满级"],
                       "note": "交易行-购买-弹药（口径列表或某口径商品网格；左栏 x≈0.08 为口径行）"},
    "market_item_detail": {"layer": 2, "signature": ["在售最低价", "平均单价", "挂单数"],
                           "min_hits": 2, "priority": 10,
                           "note": "购买详情页（在售最低价/挂单分布/数量/购买条）"},
    "market_sell_dialog": {"layer": 2, "signature": ["上架物品", "出售数量", "预期收入", "使用售位"],
                           "min_hits": 2, "note": "上架物品对话框（沿用历史实测坐标）"},
    "facility_bullets": {"layer": 2, "signature": ["满级"], "min_hits": 1, "priority": 15,
                         "negative": ["参考价格"], "note": "工作台设施详情浮层"},
    "facility_pharma": {"layer": 2, "signature": ["满级"], "min_hits": 1, "priority": 15,
                        "negative": ["参考价格"], "note": "制药台设施详情浮层"},
    "facility_armor": {"layer": 2, "signature": ["满级"], "min_hits": 1, "priority": 15,
                       "negative": ["参考价格"], "note": "防具台设施详情浮层"},
    "craft_bullets": {"layer": 3, "signature": ["参考价格", "仓库数量", "全部类型", "品质", "已解锁"],
                      "min_hits": 2, "priority": 20, "negative": ["在售最低价"],
                      "note": "工作台-制造页"},
    "craft_pharma": {"layer": 3, "signature": ["参考价格", "仓库数量", "全部类型", "品质", "已解锁"],
                     "min_hits": 2, "priority": 20, "negative": ["在售最低价"],
                     "note": "制药台-制造页"},
    "craft_armor": {"layer": 3, "signature": ["参考价格", "仓库数量", "全部类型", "品质", "已解锁"],
                    "min_hits": 2, "priority": 20, "negative": ["在售最低价"],
                    "note": "防具台-制造页"},
    "autofill_dialog": {"layer": 4, "signature": ["一键补齐清单"], "min_hits": 1,
                        "note": "一键补齐清单"},
    "reward_popup": {"layer": 4, "signature": ["获得奖励", "继续"], "min_hits": 1,
                     "note": "收货奖励弹窗"},
    "dept_hub": {"layer": 1, "signature": ["民部门任务", "赛季任务", "军国处"],
                 "min_hits": 2, "note": "部门页（任务tabs + 部门卡片）"},
    "exchange_hub": {"layer": 2, "signature": ["医疗部门", "后勤部门", "战术部门", "研发部门"],
                     "min_hits": 2, "note": "军需处兑换货架（分类网格）"},
    "exchange_collect": {"layer": 2, "signature": ["收集品", "材料箱", "医药箱", "特殊道具"],
                         "min_hits": 2, "note": "军需处-某部门-收集品列表（含价格/限购）"},
    "esc_menu": {"layer": 1, "signature": ["继续游戏", "退出游戏"], "min_hits": 2,
                 "note": "ESC 侧边栏（游戏内菜单）"},
}

# 口径节点（不再单独建图节点，改为 bullet_catalog 参数化）
BULLET_CATALOG: list[dict] = []
for cal in CALIBERS:
    BULLET_CATALOG.append({
        "name": cal["name"],
        "scroll_steps": int(cal.get("scroll_steps", 0)),
        "click_norm": cal["click_norm"],
        "items": [{"name": it["name"], "click_norm": it["click_norm"], "price": it.get("price")}
                  for it in cal.get("items", [])[:8]],
    })

edges: list[dict] = []


def edge(a: str, b: str, steps: list[dict], **kw) -> None:
    e = {"from": a, "to": b, "steps": steps}
    e.update(kw)
    edges.append(e)


def click(nx: float, ny: float, wait: float = 1.8) -> dict:
    return {"type": "click", "nx": round(nx, 4), "ny": round(ny, 4), "wait": wait}


def key(k: str, wait: float = 1.4) -> dict:
    return {"type": "key", "key": k, "wait": wait}


def wheel(n: int, at: list[float], wait: float = 0.9) -> dict:
    return {"type": "wheel", "n": n, "at": at, "wait": wait}


# L0 → L1
for name, xy in TOP_NAV.items():
    if name == "交易行":
        edge("lobby", "tradehall_buy", [click(*xy, 2.2)],
             expect_any=["tradehall_ammo", "tradehall_sell", "tradehall_history"],
             note="交易行可能保留上次子页，接受任意交易行子状态")
    elif name == "特勤处":
        edge("lobby", "specops", [click(*xy, 2.4)])
    elif name == "部门":
        edge("lobby", "dept_hub", [click(*xy, 2.4)])
    else:
        edge("lobby", f"nav_{name}", [click(*xy, 2.4)], nav_only=True)
edge("lobby", "specops_3d", [key("tab", 1.8)], note="TAB 进入第一人称特勤处")
edge("specops_3d", "lobby", [key("tab", 1.8)], note="再 TAB 回大厅")
edge("lobby", "mode_select", [key("esc", 1.6)])
edge("mode_select", "lobby", [click(0.11, 0.845, 3.0), click(0.11, 0.845, 3.0)],
     note="先点烽火地带卡片，再点前往游玩")

# 交易行内部
TRADES = ["tradehall_buy", "tradehall_ammo", "tradehall_sell", "tradehall_history"]
edge("tradehall_buy", "tradehall_sell", [click(0.169, 0.103, 2.0)], from_any=TRADES)
edge("tradehall_buy", "tradehall_history", [click(0.236, 0.103, 2.0)], from_any=TRADES)
edge("tradehall_sell", "tradehall_buy", [click(0.102, 0.103, 2.0)], from_any=TRADES)
edge("tradehall_history", "tradehall_buy", [click(0.102, 0.103, 2.0)], from_any=TRADES)
edge("tradehall_buy", "tradehall_ammo", [click(0.066, 0.454, 2.0)], from_any=TRADES)
edge("market_item_detail", "tradehall_ammo", [key("esc", 1.6)],
     note="详情页 ESC 回弹药网格")

# 特勤处
CARD = S["specops"]["anchors"]
for fac, tag in (("工作台", "bullets"), ("制药台", "pharma"), ("防具台", "armor")):
    if fac in CARD:
        edge("specops", f"facility_{tag}", [click(*CARD[fac], 2.2)])
    edge(f"facility_{tag}", f"craft_{tag}", [click(0.806, 0.837, 2.4)])
    edge(f"craft_{tag}", f"facility_{tag}", [key("esc", 1.6)])
    edge(f"facility_{tag}", "specops", [key("esc", 1.6)])
# 制造页主按钮语义
for tag in ("bullets", "pharma", "armor"):
    edge(f"craft_{tag}", "autofill_dialog", [click(0.877, 0.883, 2.2)],
         require_text="一键补齐", note="仅当右下按钮为一键补齐")
    edge(f"craft_{tag}", "reward_popup", [click(0.877, 0.883, 2.2)],
         require_text="收货", note="仅当右下按钮为收货/收获")
    edge("autofill_dialog", f"craft_{tag}", [key("esc", 1.6)])
    edge("reward_popup", f"craft_{tag}", [click(0.509, 0.956, 2.0)])
# 部门/军需处
edge("dept_hub", "exchange_hub", [click(0.237, 0.103, 2.2)])
edge("exchange_hub", "exchange_collect", [click(0.280, 0.739, 2.2)])
edge("exchange_collect", "exchange_hub", [key("esc", 1.6)])

net = {
    "version": "2.0",
    "generated_at": "2026-11-15T02:30:00+08:00",
    "coords": "归一化 0~1（游戏客户区 960x540）；运行时按客户区换算像素；点击必须经提权代理 live_agent",
    "anchor": {"nx": ANCHOR[0], "ny": ANCHOR[1],
               "note": "回退锚点：ESC×N 后点准星中心；大厅识别锚点=右上「+」(0.845,0.978)/行前备战"},
    "lobby_plus": {"nx": PLUS[0], "ny": PLUS[1]},
    "recovery": {
        "escape_times": 6, "post_escape_wait": 0.9,
        "lobby_tokens": ["行前备战", "显示装备"],
        "mode_page_tokens": ["烽火地带", "全面战场", "退出游戏"],
        "mode_page_continue": {"nx": 0.11, "ny": 0.845},
        "specops3d_tokens": ["表情"],
        "tab_to_lobby": True,
    },
    "domains": {
        "wegame": {"layer": -2, "note": "WeGame 启动器窗口，由 tools/game_boot.py 负责"},
        "game_client": {"layer": -1, "note": "游戏客户端加载，由 game_boot.wait_game 负责"},
        "game": {"layer": 0, "note": "游戏内 0~4 层"},
    },
    "nodes": nodes,
    "bullet_catalog": BULLET_CATALOG,
    "edges": edges,
}

OUT.write_text(json.dumps(net, ensure_ascii=False, indent=1), encoding="utf-8")
print("nodes:", len(nodes), "edges:", len(edges))
print("口径节点:", [n for n in nodes if n.startswith("ammo_")][:6], "...")
