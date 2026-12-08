# -*- coding: utf-8 -*-
"""计划任务专用的 GUI 启动器：单进程直接跑 ``dfauto.app``，不经 venv 转发壳。

为什么需要它（2026-12-02 04:54 实测）：
`.venv/Scripts/pythonw.exe` 是个**转发壳**，它拉起真正的解释器（miniconda
pythonw）之后自己立刻退出。计划任务看到「任务已结束」就关闭自己的作业对象，
作业里的子进程被一起带走 —— 表现就是「窗口闪一下就关」。

所以计划任务里必须**直接用真解释器**跑本文件：

    C:\\Users\\DELL\\miniconda3\\pythonw.exe D:\\DELL\\Documents\\DFAuto\\_run_app.pyw

本文件只做三件事：把 ``src`` 加进 sys.path、切到项目目录、调用 app.main()。
不带参数时 app.main() 走 cmd_gui（等同 ``python -m dfauto.app``）。

权限（2026-12-02 13:50 加）：
游戏是 High 完整性级别，本进程必须也是 High 才能发键鼠（否则 UIPI 静默丢弃），
而且 ``game.require_admin=true`` 时非管理员会**直接拒绝启动循环**。所以启动前
自检：不是管理员就用 ``runas`` 提权重启自己（只弹一次 UAC），然后退出本进程。
计划任务已经设成 Highest 时这里不会触发，等于零打扰。
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
os.chdir(ROOT)
os.environ.setdefault("PYTHONUTF8", "1")

ELEVATE_LOG = ROOT / "logs" / "elevate.log"


def _log(msg: str) -> None:
    """提权链路留痕：pythonw 没有控制台，只能写文件."""
    line = f"{time.strftime('%m-%d %H:%M:%S')} [gui] {msg}"
    try:
        ELEVATE_LOG.parent.mkdir(parents=True, exist_ok=True)
        with ELEVATE_LOG.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:  # noqa: BLE001
        pass


def _ensure_admin() -> None:
    """非管理员就 runas 重启自己；已提权/已带标记则原地继续."""
    from dfauto import elevate

    if elevate.is_admin():
        _log(f"启动 pid={os.getpid()} 已提权（{elevate.integrity_name()}）")
        return
    if "--elevated" in sys.argv:
        # 提权重启过但还是非管理员：UAC 被策略挡掉，别死循环，带警告继续跑
        _log(f"启动 pid={os.getpid()} 仍非管理员（{elevate.integrity_name()}），"
             f"继续以受限权限运行")
        return
    _log(f"启动 pid={os.getpid()} 非管理员（{elevate.integrity_name()}），请求提权重启")
    args = ["--elevated", *[a for a in sys.argv[1:] if a != "--elevated"]]
    if elevate.relaunch_elevated(args):
        _log("已拉起管理员进程，本进程退出")
        raise SystemExit(0)
    _log("提权被取消/失败，继续以受限权限运行（循环会因 require_admin 拒绝启动）")


if __name__ == "__main__":
    _ensure_admin()
    from dfauto.app import main  # noqa: E402

    raise SystemExit(main())
