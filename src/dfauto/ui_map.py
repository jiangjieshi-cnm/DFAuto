"""界面词典：按 OCR 关键词识别当前界面，并提供可点击元素的关键词表.

关键原则：
  * **以 OCR 文本为主定位手段**，像素坐标只做 fallback。
  * 关键词表可由 data/ui_map.yaml 覆盖（赛季更新时只改数据不改代码）。
"""
from __future__ import annotations

import pathlib
from dataclasses import dataclass, field

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
CONFIG_FILE = ROOT / "config" / "ui_map.yaml"


@dataclass
class Screen:
    key: str
    name: str
    keywords: list[str]                 # 命中任一即可加分
    strong: list[str] = field(default_factory=list)   # 命中即高置信
    must_not: list[str] = field(default_factory=list)
    rois: dict[str, list[float]] = field(default_factory=dict)


# ---------------------------------------------------------------- 内置界面词典
# key 命名与 flows/anchors 保持一致：
#   lobby / specops_home / production / department / market / warehouse / 三个弹窗
SCREENS: list[Screen] = [
    Screen("lobby", "大厅",
           keywords=["开始行动", "特勤处", "交易行", "部门", "干员", "战备", "仓库", "商城",
                     "行前备战", "特勤干员", "改枪台", "烽火地带"],
           strong=["行前备战"]),
    Screen("specops_home", "特勤处总览",
           keywords=["技术中心", "工作台", "制药台", "防具台", "特勤处", "升级", "空闲中", "收藏室"],
           strong=["技术中心", "防具台", "升级制造", "空闲中", "收藏室"]),
    Screen("production", "设施制造页",
           keywords=["工作台", "制药台", "防具台", "技术中心", "子弹", "制造", "材料", "生产",
                     "队列", "全部类型", "一键补齐", "中止"],
           strong=["全部类型", "一键补齐", "中止"],
           # 弹窗覆盖在制造页之上时，底层文字仍可能被 OCR 读到；强制让位给弹窗判定
           must_not=["补齐清单", "领取成功", "获得物品"]),
    Screen("facility_detail", "设施详情页（中转页）",
           # 点设施卡片后先进入这个 3D 房间预览页，右下角有绿色「制造」按钮，
           # 点它才进入配方列表（production）。关键词取该页独有文本。
           keywords=["制造", "升级", "Lv", "图纸", "满级", "生产图纸"],
           strong=["满级奖励", "生产图纸", "奖励生产"]),
    Screen("department", "部门/军需处",
           keywords=["战斗部门", "医疗部门", "后勤部门", "战术部门", "研发部门", "兑换", "限购",
                     "军需处", "部门任务", "赛季任务", "收集品", "特殊道具"],
           strong=["战斗部门", "后勤部门", "研发部门", "军需处"]),
    Screen("market", "交易行",
           # 2026-11-17 实机校验：strong 合并内容区独有文案 + 历史出售/购买页基线词。
           # 单用内容区词会让旧 fixture（sell_page_0515 / market_purchase）因 OCR 差异漏判；
           # 加入"交易行"作 strong 后，大厅仍由"行前备战"+更多 keywords 稳胜（实测 market=4 < lobby=10）。
           keywords=["求购", "上架", "挂单", "手续费", "可编程处理器", "最近购买",
                     "装备", "配件", "弹药", "钥匙", "购买", "出售",
                     "当前有1笔交易可领取", "查找商品", "在售最低价", "平均单价", "买数"],
           strong=["请输入想要查找的商品", "我的收藏", "交易记录",
                   "请选择要上架的道具", "上架数量", "交易行",
                   # 实机物品详情页（2026-11-18）：没有"交易行"顶栏文案时靠这些判定，
                   # 否则会被误判成 production，导致 _market_ensure 把页面导航走。
                   "在售最低价", "平均单价", "挂单数"]),
    Screen("warehouse", "仓库/背包",
           # 同上："仓库"在顶部导航也有；strong 取仓库内容区独有文案。
           keywords=["背包", "整理", "容量", "仓库"],
           strong=["装备价值", "门禁卡包", "显示装备"]),
    Screen("operator", "特战干员",
           # 原签名库缺失此页，导致特战干员页被误判为 lobby。
           # 取干员名/技能名等内容区独有文案；OCR 形近字（慑/摄）都纳入。
           keywords=["泰瑞", "牧羊人", "声波陷阱", "突击", "支援", "侦察",
                     "被动", "伤害", "压制"],
           strong=["声波震慑", "声波震摄", "强化型破片手雷", "减振防御"]),
    # ---- 弹窗（优先级靠 strong 权重）----
    Screen("replenish", "一键补齐清单",
           keywords=["一键补齐清单", "补齐清单", "交易行", "总价", "合计", "购买", "取消"],
           strong=["补齐清单"]),
    Screen("collect", "领取结算",
           keywords=["奖励", "获得奖励", "获得物品", "继续", "确定"],
           strong=["获得奖励", "领取成功", "获得物品"]),
    Screen("abort", "中止确认",
           keywords=["不退回", "放弃", "中止"],
           strong=["不退回"]),
    Screen("warehouse_full", "仓库已满",
           keywords=["仓库空间不足", "空间不足"],
           strong=["仓库空间不足"]),
]

# 设施专用旧 key -> 统一 production
SCREEN_ALIASES = {
    "tech": "production",
    "workbench": "production",
    "pharmacy": "production",
    "armory": "production",
    "special_ops": "specops_home",
}

FACILITY_SCREENS = {
    "tech": "tech",           # 技术中心
    "workbench": "workbench",
    "pharmacy": "pharmacy",
    "armory": "armory",
}

# 设施入口（在特勤处总览页上可点击的文本）
FACILITY_ENTRY = {
    "tech": ["技术中心"],
    "workbench": ["工作台"],
    "pharmacy": ["制药台"],
    "armory": ["防具台"],
}

# 通用按钮词表（OCR 命中即点击其中心）
BUTTONS = {
    "enter_special_ops": ["特勤处"],
    "craft": ["制造", "开始制造", "确认制造", "制作"],
    "claim": ["领取", "收取", "收获"],
    "one_click_fill": ["一键补齐"],
    "confirm": ["确认", "确定"],
    "cancel": ["取消", "返回"],
    "exchange": ["兑换", "兑换获取"],
    "buy": ["购买", "买入"],
    "sell": ["出售", "上架", "卖出"],
    "quantity_plus": ["+"],
    "max": ["最大", "全部"],
}


def load_screens(path: str | pathlib.Path | None = None) -> list[Screen]:
    """读取 config/ui_map.yaml（若存在则覆盖内置词典）."""
    p = pathlib.Path(path) if path else CONFIG_FILE
    if not p.exists():
        return SCREENS
    with open(p, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    items = data.get("screens")
    if not items:
        return SCREENS
    out: list[Screen] = []
    for it in items:
        out.append(Screen(
            key=it["key"], name=it.get("name", it["key"]),
            keywords=list(it.get("keywords", [])),
            strong=list(it.get("strong", [])),
            must_not=list(it.get("must_not", [])),
            rois={k: list(v) for k, v in (it.get("rois") or {}).items()},
        ))
    return out


def score_screen(screen: Screen, texts: list[str]) -> float:
    joined = " ".join(texts)
    if any(m in joined for m in screen.must_not):
        return -1.0
    s = 0.0
    for kw in screen.strong:
        if kw in joined:
            s += 3.0
    for kw in screen.keywords:
        if kw in joined:
            s += 1.0
    return s


def classify(texts: list[str], screens: list[Screen] | None = None) -> tuple[str, float]:
    """返回 (screen_key, score)；score<1 视为不确定."""
    screens = screens or SCREENS
    best_key, best_score = "unknown", 0.0
    for sc in screens:
        s = score_screen(sc, texts)
        if s > best_score:
            best_key, best_score = sc.key, s
    best_key = SCREEN_ALIASES.get(best_key, best_key)
    return best_key, best_score
