"""阶段 6A 回归：运行期日志初始化与真实入口退出码（不启动游戏/不发送输入）。"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfauto import config as config_mod  # noqa: E402
from dfauto.app import main as app_main  # noqa: E402
from dfauto.logging_setup import get_log_file, setup_logging  # noqa: E402

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        PASS.append(name)
    else:
        FAIL.append(f"{name} :: {detail}")


def test_logging_idempotent() -> None:
    code = r"""
import sys, tempfile
from pathlib import Path
sys.path.insert(0, r"%s")
from dfauto.logging_setup import setup_logging
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    p1 = setup_logging(log_dir=Path(tmp))
    p2 = setup_logging(log_dir=Path(tmp))
    import logging
    logging.getLogger("dfauto.test.stage6").info("stage6 logging probe")
    for h in logging.getLogger().handlers:
        h.flush()
    text = p1.read_text(encoding="utf-8")
    assert p1 == p2 and p1.exists()
    assert p1.name == "dfauto_runtime.log"
    assert "stage6 logging probe" in text
    print("OK", p1)
""" % ROOT
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    proc = subprocess.run([sys.executable, "-c", code], cwd=ROOT, text=True,
                          capture_output=True, encoding="utf-8", errors="replace",
                          env=env, timeout=120)
    check("日志接口幂等/可写", proc.returncode == 0,
          (proc.stdout + proc.stderr)[-400:])
    check("日志文件路径", "dfauto_runtime.log" in proc.stdout, proc.stdout[-200:])


def test_real_entry_exit() -> None:
    # 2026-11-18 起 dry_run 不再是硬编码 True：由 live 双开关统一决定，
    # 这里只校验「两者自洽」（dry_run 必须等于 not live_enabled）
    _cfg = config_mod.load()
    check("配置加载 dry_run 与 live 双开关自洽",
          (not bool(_cfg["automation"]["dry_run"])) is config_mod.live_enabled(_cfg),
          str({k: _cfg.get(k) for k in ("automation", "safety")})[:200])
    check("日志文件路径可用", get_log_file().name == "dfauto_runtime.log")
    rc = app_main(["--version"])  # 真实入口，--version 不启动 GUI/游戏
    check("真实入口 --version 退出码 0", rc == 0, str(rc))
    log = get_log_file()
    check("真实入口日志落盘", log.exists(), str(log))
    for h in __import__("logging").getLogger().handlers:
        h.flush()
    text = log.read_text(encoding="utf-8")
    check("启动日志含版本/配置", "DFAuto 启动" in text and "dry_run=True" in text)


def test_bad_arg_exit() -> None:
    try:
        app_main(["--no-such-stage6-arg"])
    except SystemExit as exc:
        check("非法参数由 argparse 拒绝", exc.code == 2, str(exc.code))
    else:
        check("非法参数由 argparse 拒绝", False, "未触发 SystemExit")


def main() -> int:
    test_logging_idempotent()
    test_real_entry_exit()
    test_bad_arg_exit()
    print(f"[test_stage6_runtime_logging] pass={len(PASS)} fail={len(FAIL)}")
    for f in FAIL:
        print("  FAIL:", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
