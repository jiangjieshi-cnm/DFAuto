"""PyInstaller 打包脚本（onedir）-> ``dist/DFAuto/DFAuto.exe``.

用法（必须用项目 venv 的 python 运行）::

    .venv\\Scripts\\python.exe tools\\build_exe.py              # 打包 + 自检
    .venv\\Scripts\\python.exe tools\\build_exe.py --no-verify  # 只打包
    .venv\\Scripts\\python.exe tools\\build_exe.py --windowed   # 隐藏控制台窗口

要点：
  * PyInstaller 只装进项目 venv（``.venv``），**不要**装到全局 Python；
    脚本会检查 ``python -m PyInstaller`` 是否可用，缺失时给出安装命令。
  * ``--add-data data;data`` / ``config;config`` 把配方库与配置一起带上；
    打包后 ``config.ROOT`` 仍能定位到 exe 同级目录（onedir 结构）。
  * RapidOCR 的 onnx 模型文件用 ``--collect-all rapidocr_onnxruntime`` 收全；
    onnxruntime 的 DLL 由 PyInstaller hook 处理。
  * 用 ``--collect-submodules dfauto``，新增模块（planner/automation/...）无需改脚本。
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
DATA = ROOT / "data"
CONFIG = ROOT / "config"
ASSETS = ROOT / "assets"
DIST = ROOT / "dist"
BUILD = ROOT / "build"
APP_NAME = "DFAuto"
SEP = ";" if os.name == "nt" else ":"  # PyInstaller --add-data 分隔符

# 显式 hidden import：PyInstaller 静态分析不到的动态 import / OCR 后端
HIDDEN_IMPORTS = [
    "dfauto",
    "dfauto.app",
    "dfauto.gui",
    "dfauto.config",
    "dfauto.safety",
    "dfauto.elevate",
    "dfauto.models",
    "dfauto.winio",
    "dfauto.ocr",
    "dfauto.vision",
    "dfauto.ui_map",
    "dfauto.session",
    "dfauto.flows",
    "dfauto.automation",
    "dfauto.anchors",
    "dfauto.market",
    "dfauto.market.sources",
    "dfauto.market.zxfps_client",
    "dfauto.planner",
    "rapidocr_onnxruntime",
    "onnxruntime",
    "cv2",
    "numpy",
    "yaml",
    "requests",
    "mss",
    "pyautogui",
    "pydirectinput",
    "PIL",
    "PIL.ImageGrab",
    "tkinter",
    "tkinter.ttk",
    "tkinter.font",
]

# 明确排除的大块头，避免把无关库拖进包
EXCLUDES = [
    "matplotlib", "pandas", "scipy", "sympy", "torch", "tensorflow",
    "IPython", "jupyter", "pytest", "notebook", "wandb",
]


def _pyinstaller_available() -> bool:
    return importlib.util.find_spec("PyInstaller") is not None


def _venv_hint() -> str:
    return (
        f"当前 Python: {sys.executable}\n"
        "打包需要在项目 venv 中安装 PyInstaller（不要装到全局）：\n"
        f'  "{ROOT / ".venv" / "Scripts" / "python.exe"}" -m pip install pyinstaller\n'
        f'  "{ROOT / ".venv" / "Scripts" / "python.exe"}" tools\\build_exe.py'
    )


def _add_data_args() -> list[str]:
    args: list[str] = []
    if DATA.exists():
        args.append(f"--add-data={DATA}{SEP}data")
    if CONFIG.exists():
        args.append(f"--add-data={CONFIG}{SEP}config")
    if ASSETS.exists():
        args.append(f"--add-data={ASSETS}{SEP}assets")
    return args


def _copy_bundle_extras(app_dir: Path) -> None:
    """PyInstaller 6 把 --add-data 放进 ``_internal/``，而 ``config.ROOT`` 按
    ``<exe 同级>/data`` 定位；这里把 data/config/assets 复制一份到 exe 同级，
    保证打包版能读到配方库、写入 config.yaml。
    """
    internal = app_dir / "_internal"
    if not internal.is_dir():
        internal = app_dir
    for name in ("data", "config", "assets"):
        source = internal / name
        if not source.is_dir():
            continue
        target = app_dir / name
        target.mkdir(parents=True, exist_ok=True)
        copied = 0
        for item in source.iterdir():
            dst = target / item.name
            if item.is_dir():
                shutil.copytree(item, dst, dirs_exist_ok=True)
            else:
                shutil.copy2(item, dst)
            copied += 1
        print(f"[i] 已把 {name}/（{copied} 项）复制到 exe 同级：{target}")


def build(windowed: bool = False) -> Path:
    if not _pyinstaller_available():
        raise SystemExit("[x] PyInstaller 未安装。\n" + _venv_hint())

    DIST.mkdir(parents=True, exist_ok=True)
    BUILD.mkdir(parents=True, exist_ok=True)
    spec_dir = BUILD / "spec"
    spec_dir.mkdir(parents=True, exist_ok=True)

    # PyInstaller 必须接收一个入口脚本；生成一个只做 `python -m dfauto.app` 的薄壳。
    launcher = BUILD / "dfauto_launcher.py"
    launcher.write_text(
        "# -*- coding: utf-8 -*-\n"
        '"""PyInstaller 入口（由 tools/build_exe.py 自动生成）。"""\n'
        "from dfauto.app import main\n\n"
        "if __name__ == '__main__':\n"
        "    raise SystemExit(main())\n",
        encoding="utf-8",
    )

    cmd: list[str] = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        f"--name={APP_NAME}",
        f"--paths={SRC}",
        f"--distpath={DIST}",
        f"--workpath={BUILD / 'pyinstaller'}",
        f"--specpath={spec_dir}",
        "--windowed" if windowed else "--console",
        "--uac-admin",  # 强制以管理员身份运行（游戏进程 High 完整性，需同级权限发键鼠）
        "--collect-submodules=dfauto",
        "--collect-all=rapidocr_onnxruntime",
        str(launcher),
    ]
    cmd += _add_data_args()
    for name in HIDDEN_IMPORTS:
        cmd.append(f"--hidden-import={name}")
    for name in EXCLUDES:
        cmd.append(f"--exclude-module={name}")

    icon = ASSETS / "icon.ico"
    if icon.exists():
        cmd.append(f"--icon={icon}")
    else:
        print(f"[i] 未找到图标 {icon}，使用默认图标（可选：放 assets/icon.ico 后重打包）")

    print("[i] PyInstaller 命令：")
    print("    " + " ".join(cmd))
    print("[i] 开始打包（首次约 3~8 分钟，取决于磁盘与杀毒软件）…\n")
    started = time.time()
    completed = subprocess.run(cmd, cwd=str(ROOT))
    if completed.returncode != 0:
        raise SystemExit(f"[x] PyInstaller 失败，退出码 {completed.returncode}")

    exe = DIST / APP_NAME / f"{APP_NAME}.exe"
    if not exe.exists():  # 某些平台/配置无 .exe 后缀
        exe = DIST / APP_NAME / APP_NAME
    if not exe.exists():
        raise SystemExit(f"[x] 打包结束但未找到产物：{exe}")
    _copy_bundle_extras(DIST / APP_NAME)
    size_mb = sum(p.stat().st_size for p in (DIST / APP_NAME).rglob("*") if p.is_file()) / 1024 / 1024
    print(f"\n[OK] 打包完成：{exe}")
    print(f"[OK] 目录大小：{size_mb:.1f} MB · 耗时 {time.time() - started:.0f}s")
    print(f"     产物目录：{DIST / APP_NAME}")
    return exe


def verify(exe: Path, timeout: float = 180.0) -> int:
    """运行打包产物的 --selftest，验证 onnxruntime / tkinter / 数据文件是否带全。"""
    print("\n[i] 验证打包产物：--selftest …")
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        completed = subprocess.run(
            [str(exe), "--selftest"],
            cwd=str(exe.parent), env=env,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        print("[!] 打包产物自检超时（可能是杀毒软件首次扫描），请手动运行：")
        print(f'    "{exe}" --selftest')
        return 3
    except OSError as exc:
        # 打包时加了 --uac-admin 清单，非提权环境下 CreateProcess 会返回
        # WinError 740（请求的操作需要提升）——这是预期行为，不算失败。
        winerror = getattr(exc, "winerror", None)
        if winerror == 740:
            print("[i] 产物要求管理员权限（--uac-admin），当前会话非管理员，跳过自动自检。")
            print(f'    提权后手动验证："{exe}" --selftest')
            return 0
        raise
    output = (completed.stdout or "") + (completed.stderr or "")
    tail = "\n".join(output.strip().splitlines()[-30:])
    print(tail)
    if completed.returncode == 0:
        print("\n[OK] 打包产物自检通过（退出码 0）。")
    else:
        print(f"\n[!] 打包产物自检退出码 {completed.returncode}，请检查上方输出。")
    return completed.returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DFAuto PyInstaller 打包（onedir）")
    parser.add_argument("--windowed", action="store_true",
                        help="隐藏控制台窗口（默认保留控制台便于排错）")
    parser.add_argument("--no-verify", action="store_true", help="打包后不运行 --selftest 验证")
    args = parser.parse_args(argv)

    if os.name != "nt":
        print("[!] 本工具面向 Windows 打包，当前平台不是 Windows，仍继续尝试。")
    if not _pyinstaller_available():
        print("[x] PyInstaller 未安装。\n" + _venv_hint())
        return 2

    print(f"[i] 使用 Python: {sys.executable}")
    try:
        exe = build(windowed=args.windowed)
    except SystemExit as exc:
        print(str(exc))
        return 1
    if not args.no_verify:
        return verify(exe)
    print(f"[i] 已跳过自检。手动验证：\"{exe}\" --selftest")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
