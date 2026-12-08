# -*- coding: utf-8 -*-
"""常驻循环的命令行入口（薄壳）.

循环本体已搬到 :mod:`dfauto.resident`：GUI 的「常驻循环」按钮和这里的命令行
必须跑**同一段代码**，否则两边的对账口径迟早会走偏。本文件只负责解析参数、
算收工时刻，然后把剩下的活交给 ``run_resident``。

用法::

    python tools/custom_loop.py --once --rehearse   # 演练一轮：只对账+打印，不提交
    python tools/custom_loop.py --once              # 实跑一轮
    python tools/custom_loop.py                     # 常驻，F12 停
    python tools/custom_loop.py --until 12:00       # 跑到明天 12:00 自动收工
    python tools/dfauto_guard.py                    # 带看护的常驻（推荐无人值守）
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import resident as _res       # noqa: E402
from dfauto.resident import *             # noqa: F401,F403
from dfauto.resident import main          # noqa: E402

# 兼容层：老测试和脚本用 ``CL._craft_key`` 这类下划线名访问内部函数，
# ``import *`` 不会带出来，这里补一份（不含 dunder）。
globals().update({k: v for k, v in vars(_res).items()
                  if not k.startswith("__") and k not in globals()})

if __name__ == "__main__":
    sys.exit(main())
