"""界面填写存档：``data/ui_state.json``.

用户口径（2026-11-25）：「所有自定义窗口的填写要有存档功能，每次都在选择列表
保留上一次的配置，注意不要衍生出 bug」。

设计边界（这三条就是「不衍生 bug」的全部）：

1. **只做快照，不参与执行**。常驻循环只读 ``data/custom_layer_input.json`` 与
   ``data/custom_sell_list.json``；本模块只写 ``data/ui_state.json``，永远不碰
   那两份运行文件。存档写坏了，最多是下拉框的默认值不对，不会让循环跑错货。
2. **不自动覆盖**。启动时只把快照用于「下拉框默认值 / 数量默认值」；
   要真正把上次的输入写回运行文件，必须点界面上的「载入上次填写」（显式动作）。
   否则会出现「你改了清单，程序悄悄又给你读回旧的」这种最难受的 bug。
3. **全部吞异常**。任何读写失败都返回 False / 空字典，绝不向上抛——生成计划、
   启动循环这些主流程不能因为一份存档而卡住。

文件结构（字段都可缺，缺了就当没有）::

    {
      "saved_at": 1795538917.0,
      "targets": [{"facility": "工作台", "output": ".300 BLK TTV", "qty": 1}, ...],
      "buy_wants": {"高级燃料": "6"},
      "custom_input": { ...custom_layer_input.json 的完整内容... },
      "sell_entries": [ {...SellEntry.to_dict()...}, ... ]
    }
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = _ROOT / "data"
STATE_PATH = DATA_DIR / "ui_state.json"
LAYER_INPUT = DATA_DIR / "custom_layer_input.json"
SELL_LIST = DATA_DIR / "custom_sell_list.json"


def _read(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 文件不存在/坏了都当没有
        return default


def _write_json(path: Path, obj: Any) -> bool:
    """原子写：先写 .tmp 再 replace，避免中途断电留下半截 JSON."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
        return True
    except Exception:  # noqa: BLE001
        return False


# --------------------------------------------------------------------------- 读
def load() -> dict:
    d = _read(STATE_PATH, {})
    return d if isinstance(d, dict) else {}


def last_targets() -> dict[str, dict]:
    """``{设施中文名: {"output": 产物, "qty": 数量}}`` —— 给下拉框/数量框回填."""
    out: dict[str, dict] = {}
    for t in load().get("targets") or []:
        if not isinstance(t, dict):
            continue
        fac = str(t.get("facility") or "")
        if not fac:
            continue
        out[fac] = {"output": str(t.get("output") or ""),
                    "qty": int(t.get("qty") or 1)}
    return out


def last_buy_wants() -> dict[str, str]:
    raw = load().get("buy_wants") or {}
    return {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}


def last_custom_input() -> dict:
    d = load().get("custom_input") or {}
    return d if isinstance(d, dict) else {}


def last_sell_entries() -> list[dict]:
    raw = load().get("sell_entries") or []
    return [e for e in raw if isinstance(e, dict)] if isinstance(raw, list) else []


# --------------------------------------------------------------------------- 写
def _patch(patch: dict) -> bool:
    cur = load()
    cur.update(patch)
    cur["saved_at"] = time.time()
    return _write_json(STATE_PATH, cur)


def save_custom(*, ui: Any = None, targets: list[dict] | None = None,
                buy_wants: dict | None = None) -> bool:
    """记下「这次的制造目标 / 希望买入」。

    ``ui`` 传 ``custom_layer.LayerInput``（或它的 dict）时，会顺带存一份完整
    输入快照，供「载入上次填写」用。
    """
    patch: dict[str, Any] = {}
    if targets is not None:
        brief = []
        for t in targets:
            if not isinstance(t, dict):
                continue
            brief.append({"facility": str(t.get("facility") or ""),
                          "output": str(t.get("output") or ""),
                          "qty": int(t.get("qty") or 1)})
        patch["targets"] = brief
    if buy_wants is not None:
        patch["buy_wants"] = {str(k): str(v) for k, v in buy_wants.items()}
    if ui is not None:
        try:
            if hasattr(ui, "to_dict"):
                patch["custom_input"] = ui.to_dict()
            elif isinstance(ui, dict):
                patch["custom_input"] = ui
        except Exception:  # noqa: BLE001
            pass
    return _patch(patch) if patch else False


def save_sell(entries: list[Any]) -> bool:
    """记下这次的售卖清单（``SellEntry`` 或 dict 都行）."""
    out: list[dict] = []
    for e in entries or []:
        try:
            out.append(e.to_dict() if hasattr(e, "to_dict") else dict(e))
        except Exception:  # noqa: BLE001
            continue
    return _patch({"sell_entries": out})


# --------------------------------------------------------------------------- 显式恢复
def restore_custom_input() -> str:
    """把快照写回 ``custom_layer_input.json``（只在用户点按钮时调用）.

    返回空串=成功，否则返回一句人话原因。
    """
    snap = last_custom_input()
    if not snap:
        return "还没有存档：先生成一次计划"
    if not isinstance(snap.get("targets"), list):
        return "存档内容不完整（缺 targets）"
    # 2026-11-25 实机踩到：存档里「目标为空」时照样覆盖了运行文件，
    # 结果是「点载入 → 你的填写被清成 0 个目标 → 界面又报没有目标」，
    # 看起来就像「填了 1 被读成 0」。空目标存档没有恢复价值，直接拒绝，
    # 一个字都不写运行文件。
    if not snap.get("targets"):
        return ("存档里没有制造目标（上次生成时没选目标），"
                "不覆盖当前运行文件；请重新选目标后点「生成」")
    # 只写回「运行文件」，不动 ui_state 自身
    if not _write_json(LAYER_INPUT, snap):
        return "写入 custom_layer_input.json 失败（文件被占用？）"
    return ""


def restore_sell_list() -> str:
    entries = last_sell_entries()
    if not entries:
        return "还没有存档：先生成一次售卖清单"
    payload = {
        "generated_at": time.time(),
        "coord_note": ("横排=从左到右的列(1-9)；竖排=从上到下的行。"
                       "主仓库当前47行/最终51行、拓展箱8行/极限16行，超出一屏(8行)需滚动定位。"),
        "container_note": "1-9 为从上往下数的拓展箱次序（拓展箱9为预留位，界面暂未出现）",
        "entries": entries,
    }
    if not _write_json(SELL_LIST, payload):
        return "写入 custom_sell_list.json 失败（文件被占用？）"
    return ""


def auto_restore(*, allow_newer_running: bool = False) -> str:
    """程序启动时自动把上次的完整填写写回运行文件（用户口径 Q4=B）.

    返回 ``""`` 表示「没有存档，什么都没做」；否则返回一句给人看的说明。

    为什么不是无条件覆盖：运行文件（``custom_layer_input.json``）可能在这之后
    被另一条路径改过（手动编辑、旧版程序、循环生成的计划）。如果运行文件比存档
    **还新**，说明有人动过它——这时覆盖就是把用户的改动抹掉。
    默认这种情形保留运行文件，只回一句提示。

    ``allow_newer_running=True`` 时无视这条保护（用于「我就是要恢复上次」）。
    """
    snap = last_custom_input()
    if not snap:
        return ""
    if not allow_newer_running:
        try:
            saved_at = float(load().get("saved_at") or 0)
            if saved_at > 0 and LAYER_INPUT.exists():
                if LAYER_INPUT.stat().st_mtime > saved_at + 2:
                    return ("运行文件比存档新（可能被手动改过），保留运行文件、"
                            "未自动载入；要强制恢复请点「载入上次填写」")
        except Exception:  # noqa: BLE001
            pass
    why = restore_custom_input()
    if why:
        return why
    tgt = len(snap.get("targets") or [])
    return f"已自动载入上次填写（{tgt} 个制造目标 + 兑换/持有量）"


def summary() -> str:
    """一行话，给界面状态栏用."""
    d = load()
    ts = float(d.get("saved_at") or 0)
    when = time.strftime("%m-%d %H:%M", time.localtime(ts)) if ts else "无"
    return (f"上次填写 {when}｜目标 {len(d.get('targets') or [])} 个｜"
            f"售卖 {len(d.get('sell_entries') or [])} 条")
