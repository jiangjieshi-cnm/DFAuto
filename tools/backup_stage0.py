# -*- coding: utf-8 -*-
"""阶段 0：工程快照备份（只读源文件，只写 _backups/）。

- 打包：源码/工具/配置/数据/文档/测试/资源/根文本文件 → zip
- 排除：.venv、_shots、research、dist、build、logs、raw、__pycache__（体积/可重建，见 BACKUP_INFO）
- 生成：MANIFEST_SHA256.txt（逐文件哈希）、inventory.txt（目录体积）、BACKUP_INFO.md（恢复步骤）
- 校验：zip 条目数 + 抽样解压比对 SHA256
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STAMP = datetime.now().strftime("%Y%m%d_%H%M%S")
BK = ROOT / "_backups" / f"stage0_{STAMP}"

INCLUDE_DIRS = ["src", "tools", "config", "data", "docs", "tests", "assets", "bin"]
INCLUDE_ROOT_GLOBS = ["*.md", "*.txt", "*.bat", "requirements.txt", ".w_test"]
EXCLUDE_DIRS = [".venv", "_shots", "research", "dist", "build", "logs", "raw",
                "__pycache__", ".git", ".pytest_cache", "_backups"]
EXCLUDE_SUFFIX = {".pyc", ".pyo", ".pdb", ".tmp"}
# _shots 只记录清单，不打包（证据目录，1.1GB）
SHOTS_INVENTORY = True


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def collect() -> list[Path]:
    files: list[Path] = []
    for d in INCLUDE_DIRS:
        base = ROOT / d
        if not base.exists():
            continue
        for p in base.rglob("*"):
            if not p.is_file():
                continue
            rel_parts = set(p.relative_to(ROOT).parts)
            if rel_parts & set(EXCLUDE_DIRS):
                continue
            if p.suffix.lower() in EXCLUDE_SUFFIX:
                continue
            files.append(p)
    for pat in INCLUDE_ROOT_GLOBS:
        for p in ROOT.glob(pat):
            if p.is_file():
                files.append(p)
    return sorted(set(files))


def main() -> int:
    if BK.exists():
        print(f"备份目录已存在，拒绝覆盖：{BK}")
        return 2
    BK.mkdir(parents=True, exist_ok=False)
    files = collect()
    print(f"待备份文件: {len(files)}")
    total = 0
    zip_path = BK / "DFAuto_stage0_snapshot.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in files:
            rel = p.relative_to(ROOT)
            z.write(p, arcname=str(rel))
            total += p.stat().st_size
    # MANIFEST
    man = BK / "MANIFEST_SHA256.txt"
    with man.open("w", encoding="utf-8", newline="\n") as f:
        for p in files:
            rel = p.relative_to(ROOT)
            f.write(f"{sha256(p)}  {rel.as_posix()}\n")
    # inventory
    inv = BK / "inventory.txt"
    exclude_set = set(EXCLUDE_DIRS)
    with inv.open("w", encoding="utf-8", newline="\n") as f:
        f.write(f"# DFAuto 工程快照 {STAMP}\n")
        f.write(f"# 打包文件数={len(files)} 打包原始大小={total/1024/1024:.2f} MB zip={zip_path.stat().st_size/1024/1024:.2f} MB\n\n")
        for d in sorted(ROOT.iterdir()):
            if not d.is_dir() or d.name in (exclude_set - {"__pycache__"}):
                continue
            agg = {"n": 0, "size": 0}
            for p in d.rglob("*"):
                if p.is_file() and "__pycache__" not in p.parts:
                    agg["n"] += 1
                    agg["size"] += p.stat().st_size
            f.write(f"{d.name:14s} files={agg['n']:6d}  {agg['size']/1024/1024:10.2f} MB\n")
        f.write("\n# 排除目录（不打包，恢复时按说明重建/保留）\n")
        for e in EXCLUDE_DIRS:
            f.write(f"  {e}\n")
        if SHOTS_INVENTORY:
            shots = ROOT / "_shots"
            if shots.exists():
                f.write("\n# _shots 子目录清单（证据目录，仅记录不打包）\n")
                for sub in sorted(shots.iterdir()):
                    if sub.is_dir():
                        n = sum(1 for _ in sub.rglob("*") if _.is_file())
                        sz = sum(_.stat().st_size for _ in sub.rglob("*") if _.is_file())
                        f.write(f"  {sub.name:24s} files={n:5d}  {sz/1024/1024:9.2f} MB\n")
    # BACKUP_INFO / 恢复步骤
    info = BK / "BACKUP_INFO.md"
    info.write_text(f"""# DFAuto 阶段 0 工程快照

- 快照时间：{datetime.now().isoformat(timespec='seconds')}
- 快照目录：`{BK}`
- 压缩包：`DFAuto_stage0_snapshot.zip`（{zip_path.stat().st_size/1024/1024:.2f} MB，{len(files)} 个文件）
- 逐文件哈希：`MANIFEST_SHA256.txt`；目录体积/排除清单：`inventory.txt`
- 版本管理：**工程当前无 .git**（未初始化），本快照是唯一可恢复基线；未执行任何 git reset/clean/checkout。

## 打包范围
`src/ tools/ config/ data/ docs/ tests/ assets/ bin/` + 根目录 `*.md *.txt *.bat requirements.txt .w_test`

## 排除清单及理由
| 排除项 | 体积 | 理由 |
|---|---:|---|
| `.venv/` | 341.6 MB | 可由 `requirements.txt` + Python 3.12.4 重建；不打包 |
| `_shots/` | 1143 MB | 截图/证据目录，体积过大；只记录子目录清单（inventory.txt） |
| `research/` | 361.5 MB | 外部调研素材/截图，可重新获取；不打包 |
| `dist/`、`build/` | 255.5 MB | PyInstaller 产物，可重建 |
| `logs/` | 0.2 MB | 运行日志，保留原地即可 |
| `raw/` | 9 MB | 原始采集数据，保留原地 |
| `__pycache__/` | — | 编译缓存 |

## 恢复步骤
1. 停掉所有 DFAuto 相关 python 进程（尤其是提权 agent `tools/live_agent.py`），避免文件占用。
2. 在任意目录解压：
   `Expand-Archive -Path "D:\\DELL\\Documents\\DFAuto\\_backups\\stage0_{STAMP}\\DFAuto_stage0_snapshot.zip" -DestinationPath "D:\\restore\\DFAuto_stage0" -Force`
3. 需要覆盖回工作区时（**先确认，避免覆盖新成果**）：把解压出的 `src/ tools/ config/ data/ docs/ tests/ assets/ bin/` 与根文件复制回 `D:\\DELL\\Documents\\DFAuto`。
4. 重建虚拟环境：`python -m venv .venv && .venv\\Scripts\\python.exe -m pip install -r requirements.txt`
5. 校验完整性（可选）：
   `python -c "import hashlib,pathlib,sys; [print(h, p) for h,p in ...]"` 或逐一对照 `MANIFEST_SHA256.txt`。
6. `_shots/` 与 `research/` 未打包：若需恢复证据，保留原目录或另行备份。

## 校验结果
见 `VERIFY.txt`（zip 条目数与抽样哈希比对）。
""", encoding="utf-8", newline="\n")
    # 校验
    verify = BK / "VERIFY.txt"
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
        bad = z.testzip()
    samples = [files[0], files[len(files) // 2], files[-1]]
    lines = [f"zip 条目数={len(names)}（预期 {len(files)}）", f"testzip={bad!r}"]
    with tempfile.TemporaryDirectory() as td:
        with zipfile.ZipFile(zip_path) as z:
            for p in samples:
                rel = p.relative_to(ROOT).as_posix()
                z.extract(rel, td)
                got = sha256(Path(td) / rel)
                want = sha256(p)
                lines.append(f"sample {rel}: {'OK' if got == want else 'MISMATCH'} {got[:16]}")
    verify.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print("BACKUP:", BK)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
