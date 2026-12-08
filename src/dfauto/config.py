"""配置加载：config/config.yaml + 默认值合并，路径统一从这里取。"""
from __future__ import annotations

import copy
import pathlib
from typing import Any

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]      # ...\DFAuto
SRC = ROOT / "src"
DATA = ROOT / "data"
CONFIG_DIR = ROOT / "config"
CONFIG_FILE = CONFIG_DIR / "config.yaml"
LOGS = ROOT / "logs"
SHOTS = ROOT / "_shots"

DEFAULTS: dict[str, Any] = {
    "app": {"name": "DFAuto", "language": "zh", "version": "0.1.4"},
    "game": {
        "window_title": "三角洲行动",
        "exe_keyword": "DeltaForceClient-Win64-Shipping",
        "require_admin": True,
        "maximize_on_start": False,
        "restore_window_on_exit": True,
        "fit_window_on_screen": True,
        "force_foreground": True,   # 每次截图前把游戏切到前台（防遮挡导致截图拍到别的窗口）
    },
    "market": {
        "source_order": ["zxfps", "moligod", "kkrb", "dfapi"],
        "refresh_seconds": 600,
        "sell_discount": 0.98,
        "fee_rate": 0.13,
    },
    "planner": {
        "priority_items": [".300 BLK TTV", ".300BLK TTV", ".300 BLK"],
        "min_profit_per_hour": 3000,
        "max_candidates": 60,
        # 实测：工作台/制药台/防具台都只有 1 个生产槽（无第二槽）
        "facility_slots": {"workbench": 1, "pharmacy": 1, "armory": 1, "tech": 1},
        "facility_levels": {"workbench": 3, "pharmacy": 3, "armory": 3, "tech": 3},
        "priority_boost": 1.35,
        "daily_window_targets": ["精英防弹背心", ".300 BLK TTV"],
        # 永久停用设施 / 设施锁 / 材料价格上限 / 低价买入窗口分析标的
        "disabled_facilities": [],
        "facility_locks": {},
        "min_batch_profit": 0,
        "material_price_caps": {},
        "material_window_targets": [],
        # 固定买入白名单：只买这些材料（产物材料 + 兑换品 + 兑换原料）。
        # 空列表 = 不限制（兼容旧配置）。
        "buy_whitelist": [],
        # 超价暂缓冷却（分钟）：材料因超过 material_price_caps 被拒后，
        # 这段时间内即使价格回落到上限内也不买，避免临界抖动反复下单。
        # 0 = 关闭冷却（测试/旧行为）。
        "cap_cooldown_minutes": 0,
    },
    "automation": {
        "dry_run": True,
        # ASSIST 半自动：仍 dry-run，但把流程停在提交点（购买/兑换的确认弹窗、
        # 上架表单、制造配方页）并保留现场，由人工点最后一下。不打开任何提交权限。
        "assist": False,
        "auto_buy_materials": False,
        "max_actions_per_minute": 24,
        "action_delay_ms": [350, 1200],
        "click_jitter_px": 2,
        "start_hotkey": "F9",
        "stop_hotkey": "F12",
        "screenshots_on_error": True,
        "max_consecutive_failures": 3,
        "craft_queue_size": 4,
        "idle_sleep_seconds": 600,
        "respect_daily_windows": "advise",   # advise=只提示 / enforce=不在窗口就延后开工
        "respect_material_windows": "advise",  # advise=只提示 / enforce=不在低价时段就延后买入
        # 交易行（可选；还需 safety.allow_market_buy/sell=true 才会生效）
        "trade_buy_limit": 3,
        "trade_sell_items": [],
        # 交易收益领取：路过交易行时每日自动领取一次成交收益（收钱动作，非买卖提交）。
        # dry_run 下只识别不点击；日期状态文件 data/market_income_claim.json 防重复。
        "claim_income_daily": True,
        # 卖前常驻动作：进入出售流程前先到仓库页触发游戏的「进入仓库自动整理」，
        # 使物品在出售页网格里位置稳定（避免模板定位漂移）。
        "warehouse_sort_before_sell": True,
    },
    # 出售计划（sellplan.py）：daily_window=每天一次按 72h 高价时段全部卖出；
    # price_threshold=每隔 N 分钟查价，达到 min_unit_price 才卖 qty 个。
    "sell_plan": {
        "enabled": False,          # 默认关闭；config.yaml 显式打开
        "refresh_seconds": 600,
        # 上次上架时仓库没找到该物品 → 冷却这么久再查（避免每轮白跑一趟交易行）
        "no_stock_ttl_minutes": 30,
        # 计划里缺逐小时窗口时，实时从 zxfps 补拉的缓存时长
        "hours_cache_minutes": 30,
        "targets": [],
    },
    "safety": {
        # 实战总开关：只有 live_trading=True 且 automation.dry_run=false 时，
        # 整条链路（GUI F9 / Supervisor / SubmitGate / 旧入口守卫）才允许真实提交。
        # 两者必须同时成立，避免只改一个键就静默打开真实交易。
        "live_trading": False,
        "max_spend_per_hour": 3_000_000,
        "max_spend_per_session": 20_000_000,
        "allow_market_sell": False,
        "allow_market_buy": False,
        # 部门兑换（军需处/医疗部门）独立授权开关；此前缺失导致闸门取值恒为 False。
        "allow_department_exchange": False,
        # 制造提交（制造/收货/一键补齐）独立授权开关。
        "allow_craft": False,
        "pause_on_unknown_screen": True,
    },
}


def live_enabled(cfg: dict[str, Any] | None) -> bool:
    """实战模式判定：``safety.live_trading`` 与 ``automation.dry_run=false`` 同时成立。

    单一开关不足以打开真实提交，避免“只改一个键就静默下单”。这是全链路唯一的
    真实/干跑判定入口：GUI、Supervisor、ServiceAdapter、SubmitGate 都读它。
    """
    cfg = cfg or {}
    safety = cfg.get("safety") or {}
    auto = cfg.get("automation") or {}
    return bool(safety.get("live_trading", False)) and not bool(auto.get("dry_run", True))


def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load(path: str | pathlib.Path | None = None) -> dict[str, Any]:
    """读取配置；文件不存在时返回默认值。"""
    p = pathlib.Path(path) if path else CONFIG_FILE
    cfg = copy.deepcopy(DEFAULTS)
    if p.exists():
        with open(p, "r", encoding="utf-8") as f:
            user = yaml.safe_load(f) or {}
        cfg = _deep_merge(cfg, user)
    return cfg


def save(cfg: dict[str, Any], path: str | pathlib.Path | None = None) -> pathlib.Path:
    p = pathlib.Path(path) if path else CONFIG_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False)
    return p


def ensure_dirs() -> None:
    for d in (DATA, CONFIG_DIR, LOGS, SHOTS):
        d.mkdir(parents=True, exist_ok=True)


def venv_python() -> pathlib.Path:
    return ROOT / ".venv" / "Scripts" / "python.exe"
