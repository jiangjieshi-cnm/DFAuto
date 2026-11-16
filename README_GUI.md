# DFAuto · 图形界面使用说明

> 《三角洲行动》**特勤处自动制造**辅助工具的桌面界面。
> 只做「屏幕截图 + OCR 识别 + 拟人化键鼠」，**不读内存、不注入 DLL、不改游戏文件、不操作游戏进程**。
>
> ⚠️ **风险提示**：自动化脚本违反游戏用户协议，存在封号风险。请自行评估并承担后果。
> 建议只在**窗口化**模式下使用，首次务必**干跑**观察，确认识别与计划都正确后再实跑。

---

## 1. 环境要求

| 项 | 要求 |
|---|---|
| 系统 | Windows 10/11 x64（本机 Win11 26200 已验证） |
| Python | 3.12（项目 venv：`.venv\Scripts\python.exe`） |
| 游戏 | 《三角洲行动》以**窗口化**运行（实测客户区 960×540 最佳；全屏无法截图识别） |
| 权限 | 建议管理员运行（游戏通常以管理员启动，否则键鼠 SendInput 会被 UIPI 拦截） |

首次准备（venv 已在项目中时跳过）：

```bat
cd /d D:\DELL\Documents\DFAuto
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

---

## 2. 使用步骤（按顺序）

1. **先开游戏**，并设置为**窗口化**（推荐 960×540 或 1280×720），登录到大厅/特勤处。
   - 游戏窗口标题需是「三角洲行动」；界面顶部状态条会显示 `● 三角洲行动 · 960×540 · 前台`。
2. **双击 `启动.bat`**（项目根目录）。
   - 会先弹出 UAC 请求管理员权限，点「是」；若点「否」则启动器提示后退出。
   - 启动器设置 `PYTHONPATH=src`、`PYTHONUTF8=1` 后执行 `.venv\Scripts\python.exe -m dfauto.app`。
3. **看顶部状态条**：
   - `管理员权限`：显示 `✓ 已提权` 才可实跑；显示 `✗ 非管理员` 时点右侧「以管理员重启」。
   - `游戏窗口`：显示标题/客户区尺寸/是否前台；点「刷新」可重测。
   - `行情数据`：显示数据源与更新时间；`运行模式`：干跑 / 实跑。
4. **点「更新行情」**：后台拉取 `tool.zxfps.com` 等数据源（限速，通常 10~90 秒，界面不会卡）。
   - 完成后显示如 `zxfps · 14:32:10 · 183 条`；失败会在日志里写原因（网络/数据源）。
5. **点「生成计划」**：按利润/每小时利润/保值分排序，填充「今日制造计划」表与「建议采购清单」。
   - 表格列：设施 / 产物 / 数量 / 耗时(min) / 材料成本 / 售价 / 手续费 / 利润 / 小时利润 / 保值分。
6. **先保持「干跑：开」**，点「开始自动制造 (F9)」：
   - 干跑模式下只截图识别、只写日志，**不会真的点击**，用来确认界面识别是否正确。
   - 观察右侧「运行日志」是否有「无法识别界面」「未找到文本」等错误。
7. 确认无误后点「干跑：开」切到「干跑：关（实跑）」，再点「开始自动制造 (F9)」。
8. **随时急停**：按 `F12` 或点「暂停/停止 (F12)」。急停后不会再执行任何新点击动作。
9. 结束请点「退出」，确保后台线程/热键线程全部结束。

---

## 3. 界面说明

```
┌──────────────────────────────────────────────────────────────────────┐
│ [管理员权限]      [游戏窗口]        [行情数据]        [运行模式]     │  ← 状态条
├───────────────────────────────┬──────────────────────────────────────┤
│ 今日制造计划 (Treeview)       │ 运行日志（带时间戳与级别颜色）       │
│  设施 产物 数量 耗时 … 保值分 │  [INFO] / [ OK ] / [WARN] / [ERR ]   │
│                               │                                      │
│ 建议采购清单（材料×数量+最高价）│                                     │
├───────────────────────────────┴──────────────────────────────────────┤
│ 更新行情 生成计划 开始(F9) 停止(F12) 干跑开关 数据目录 设置      退出 │
└──────────────────────────────────────────────────────────────────────┘
```

- 左右两栏中间的分隔条**可拖动**，窗口整体可缩放（最小 1280×800）。
- 日志级别颜色：`INFO` 灰白、` OK ` 绿、`WARN` 黄、`ERR ` 红、`ACT ` 蓝、`DBG ` 暗灰。
- 日志标题右侧有 3 个调试按钮：
  - **识别当前界面**：后台截图 + OCR + 分类，把 `当前界面: key(中文名) 置信度 xx | OCR: ...` 写进日志（只识别、不点击，首次校准非常有用）。
  - **录制界面样本(120s)**：后台调用 `tools/record_screens.py` 录 120 秒，只截图不发键鼠，样本存到 `data/calibration/`；录制期间请手动在游戏里切换各界面。打包版不含 `tools/`，需用源码模式录制。
  - **清空**：清空日志。
- 计划表中利润为正绿色、为负红色；表头下方空状态会提示「① 更新行情 ② 生成计划」。
- 计划/行情/窗口检测/识别/录制全部在后台线程执行，结果经队列回主线程刷新，**界面不会假死**。

### 底部按钮

| 按钮 | 作用 |
|---|---|
| 更新行情 | 后台拉取行情（主源 zxfps + moligod 补缺，约 13s；失败自动降级到快速源），更新状态条与「生成计划」的输入 |
| 生成计划 | 后台计算制造计划，填充计划表与采购清单 |
| 开始自动制造 (F9) | 惰性导入 `dfauto.automation.AutomationRunner` 并 `start()`；模块未就绪时日志明确提示 |
| 暂停/停止 (F12) | 触发 `safety.emergency_stop()` 并 `runner.stop()` |
| 干跑开关 | 干跑=只识别记录；实跑=真实点击（写回 config.yaml） |
| 打开数据目录 | 打开 `data/`（配方库、兑换表、价格库、计划报告） |
| 设置 | 打开设置对话框（见下） |
| 退出 | 停热键/停自动化/释放窗口 |

### 设置对话框（读写 `config/config.yaml`）

| 项 | 对应配置 | 说明 |
|---|---|---|
| 优先级物品 | `planner.priority_items` | 逗号分隔；命中项在计划排序中加权置顶 |
| 手续费率 | `market.fee_rate` | 0~1，例如 0.13 = 13% |
| 每小时花费上限 | `safety.max_spend_per_hour` | 哈夫币；超出时 safety 拒绝动作 |
| 本次会话上限 | `safety.max_spend_per_session` | 哈夫币 |
| 每分钟动作上限 | `automation.max_actions_per_minute` | 滑动窗口限频，防误操作/防检测 |
| 干跑模式 | `automation.dry_run` | 建议首次保持勾选 |

保存后立即生效并写回 YAML（重启后保留）。

### 全局热键

- `F9`：开始自动制造（等同上方的开始按钮）
- `F12`：急停（等同上方的停止按钮）
- 实现方式：`ctypes GetAsyncKeyState` 每 50ms 轮询，后台 daemon 线程回调；**不注册系统热键、不挂钩子**。

---

## 4. 安全护栏（`src/dfauto/safety.py`）

- **动作频率**：60 秒滑动窗口，`max_actions_per_minute`（默认 24）超限抛 `SafetyError`。
- **花费上限**：每小时 / 本次会话两道上限，超限抛 `SafetyError`。
- **急停**：`emergency_stop()` 设标志；`F12`、停止按钮、窗口关闭都会触发。
- **干跑**：默认开；干跑下自动化只识别/记录，不点击、不打钱。
- 自动化模块必须调用 `safety.check_action()/note_spend()`，否则护栏不生效（由 automation 负责）。

---

## 5. 命令行（无界面）

```bat
:: 环境自检（管理员/窗口/OCR/tkinter/依赖），0 失败退出码 0
.venv\Scripts\python.exe -m dfauto.app --selftest

:: 生成计划并打印（planner 未就绪时会友好报错，不会抛 traceback）
.venv\Scripts\python.exe -m dfauto.app --plan

:: 版本信息
.venv\Scripts\python.exe -m dfauto.app --version

:: 指定配置文件
.venv\Scripts\python.exe -m dfauto.app --gui --config config\config.yaml
```

> 直接 `python -m dfauto.app` 默认就是启动 GUI（等同 `--gui`）。
> 从源码目录运行需先设置 `PYTHONPATH=src`；用 `启动.bat` 会自动设置。

---

## 6. 打包为 exe（PyInstaller onedir）

> PyInstaller 只装进项目 venv，**不要装到全局 Python**。

```bat
:: 1) 安装打包工具（仅构建机需要）
.venv\Scripts\python.exe -m pip install pyinstaller

:: 2) 打包（约 3~8 分钟；自动带 data/ config/ assets/ 与 OCR 模型）
.venv\Scripts\python.exe tools\build_exe.py

:: 3) 产物
dist\DFAuto\DFAuto.exe
```

- 打包完成后脚本会自动运行 `dist\DFAuto\DFAuto.exe --selftest` 验证 onnxruntime/模型/数据是否齐全。
- 需要隐藏控制台窗口：`tools\build_exe.py --windowed`（默认保留控制台便于排错）。
- 隐藏导入、排除项、图标（`assets/icon.ico` 可选）都在 `tools/build_exe.py` 顶部常量里，可直接改。
- 分发时把整个 `dist\DFAuto\` 目录一起拷走，不能只拷 exe。

---

## 7. 常见问题

| 现象 | 原因 / 解决 |
|---|---|
| 界面全是方块（豆腐块） | 系统缺少「微软雅黑 UI」；程序会自动回退 Microsoft YaHei/SimHei/Segoe UI。可在 Windows 设置安装中文字体 |
| 点开始提示「未以管理员运行」 | 游戏是管理员进程，键鼠被 UIPI 拦截。点顶部「以管理员重启」或右键 `启动.bat` → 以管理员身份运行 |
| 状态条显示找不到游戏窗口 | 游戏未启动 / 不是「三角洲行动」标题 / 全屏独占。请窗口化运行；点「刷新」重试 |
| 更新行情很久或失败 | 全量行情约 13s（zxfps 963 条 + moligod 补缺）；网络不通时自动降级到 `fetch_core` 快速源；失败原因在日志里，可重试或换数据源顺序 `market.source_order` |
| 生成计划提示「计划模块未就绪」 | `dfauto.planner` 尚未完成（开发期）；先更新行情，等模块就绪后重试 |
| 点开始提示「自动化模块未就绪」 | `dfauto.automation` 导入失败，日志会写具体异常；不影响 GUI 其它功能 |
| 干跑/实跑按钮状态与设置不一致 | 以顶部「运行模式」卡片为准；它每秒按 `safety` 实际状态刷新 |
| PyInstaller 装不上 | 检查网络/代理；或换国内源：`-m pip install pyinstaller -i https://pypi.tuna.tsinghua.edu.cn/simple`。脚本已就绪，装好后再打包即可 |
| 打包 exe 启动闪退 | 用 `tools\build_exe.py`（默认 `--console`）重打包，看控制台 traceback；或运行 `DFAuto.exe --selftest` |

---

## 8. 相关文件

```
启动.bat                启动器（UTF-8；自动提权；PYTHONPATH/PYTHONUTF8）
requirements.txt        运行依赖（与 venv 一致）
src/dfauto/gui.py       tkinter 界面（状态条/计划表/采购清单/日志/按钮/设置）
src/dfauto/app.py       入口（--gui/--plan/--selftest/--version）
src/dfauto/safety.py    风控（限频/花费上限/急停/干跑/F9-F12 全局热键）
src/dfauto/elevate.py   管理员检测与自提权
tools/build_exe.py      PyInstaller 打包脚本
docs/ARCH.md            架构与接口约定
data/                   配方库/兑换表（运行时读取）
config/config.yaml      配置（设置对话框读写）
logs/ _shots/           日志与调试截图
```

验收命令：

```bat
.venv\Scripts\python.exe -m dfauto.app --selftest
```
