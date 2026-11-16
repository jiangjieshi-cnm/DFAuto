# -*- coding: utf-8 -*-
"""阶段 5A 验收入口（兼容早期交付命名）：委托 tools/stage5_accept.py。

阶段 5A 的验收检查已包含在统一的 stage5_accept.py（5A–5D 离线 + 5E 准备）中，
本文件仅提供 `python tools/stage5_accept_5a.py` 的稳定入口。
"""
from __future__ import annotations

import runpy
from pathlib import Path

_TARGET = Path(__file__).with_name("stage5_accept.py")
runpy.run_path(str(_TARGET), run_name="__main__")
