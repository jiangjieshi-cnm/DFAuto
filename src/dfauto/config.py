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
        "facility_slots": {"workbench": 2, "pharmacy": 2, "armory": 2, "tech": 2},
        "facility_levels": {"workbench": 3, "pharmacy": 3, "armory": 3, "tech": 3},
        "priority_boost": 1.35,
        "daily_window_targets": ["精英防弹背心"],
    },
    "automation": {
        "dry_run": True,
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
        # 交易行（可选；还需 safety.allow_market_buy/sell=true 才会生效）
        "trade_buy_limit": 3,
        "trade_sell_items": [],
    },
    "safety": {
        "max_spend_per_hour": 3_000_000,
        "max_spend_per_session": 20_000_000,
        "allow_market_sell": False,
        "allow_market_buy": False,
        "pause_on_unknown_screen": True,
    },
}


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
