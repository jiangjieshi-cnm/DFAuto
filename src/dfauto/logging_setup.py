"""阶段 6A：运行期日志初始化（文件 + 控制台，幂等）。

只做标准库 logging 配置，不改变业务行为：
* 文件：``logs/dfauto_runtime.log``（2MB × 3 轮转，UTF-8）；
* 控制台：仅在存在 stderr 时添加（pythonw/打包 GUI 无控制台时不报错）；
* 重复调用不重复添加 handler。
"""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import config as config_mod

__all__ = ["setup_logging", "get_log_file"]

_ATTR = "_dfauto_runtime_handler"
_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def get_log_file() -> Path:
    return config_mod.LOGS / "dfauto_runtime.log"


def setup_logging(level: int = logging.INFO, log_dir: Path | None = None) -> Path:
    """初始化根日志；返回日志文件路径。失败时抛异常，由调用方决定是否继续。"""
    log_dir = Path(log_dir) if log_dir is not None else config_mod.LOGS
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / "dfauto_runtime.log"
    root = logging.getLogger()
    existing = getattr(root, _ATTR, None)
    if existing is not None:
        return Path(getattr(existing, "baseFilename", path))
    formatter = logging.Formatter(_FORMAT)
    handler = RotatingFileHandler(path, maxBytes=2_000_000, backupCount=3,
                                  encoding="utf-8", delay=True)
    handler.setFormatter(formatter)
    handler.setLevel(level)
    setattr(handler, "_dfauto", True)
    root.addHandler(handler)
    setattr(root, _ATTR, handler)
    if sys.stderr is not None:
        console = logging.StreamHandler(stream=sys.stderr)
        console.setFormatter(formatter)
        console.setLevel(level)
        setattr(console, "_dfauto", True)
        root.addHandler(console)
        setattr(root, "_dfauto_console", console)
    if root.level == logging.NOTSET or root.level > level:
        root.setLevel(level)
    logging.getLogger("dfauto").info("日志初始化: %s", path)
    return path
