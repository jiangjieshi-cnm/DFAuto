# DFAuto 阶段 0：工程冻结与基线报告

- 执行日期：2026-11-15 14:40–14:50（Asia/Shanghai）
- 阶段目标：冻结当前工程、建立测试基线、检查安全边界、记录性能与可靠性基线（**只读，不改造**）
- 依据：`DSH_WORK_RULES.md`（本阶段同时创建）+ `docs/audit/架构审计_DFAuto_2026-11-15.md`（阶段前审计）
- 约束遵守情况（逐条）：
  - ✅ 未修改任何核心代码/业务逻辑/Agent 执行逻辑/游戏配置（`src/` 最后修改时间 13:07:23，早于本阶段开始 14:40）
  - ✅ 未启动游戏、未执行任何游戏内操作、未触发购买/上架/制造/兑换/收货
  - ✅ 未执行 `git reset/clean/checkout`（工程本来无 `.git`，也未初始化）
  - ✅ 本阶段只新增：规则文件 1 个、备份工具 1 个、报告 2 个、日志目录 1 个、备份目录 1 个

---

## 1. 工程状态

### 1.1 版本管理
| 项 | 状态 |
|---|---|
| Git 仓库 | **无**（`Test-Path .git` = False）；`git 2.49.0.windows.1` 已安装但未初始化 |
| 分支 / 最近提交 / 未提交修改 | 不适用（无仓库） |
| 本阶段对版本库的动作 | 无（未 init、未 add、未 commit、未 reset/clean/checkout） |
| 基线载体 | `_backups/stage0_20261115_144119/DFAuto_stage0_snapshot.zip`（见 §2） |

### 1.2 目录结构与体积（冻结时刻）

| 目录 | 文件数 | 体积 | 说明 |
|---|---:|---:|---|
| `_shots/` | 2671 | 1143 MB | 截图/证据/总线数据（**不打包**，见 §2.2） |
| `research/` | 1180 | 361.5 MB | 外部调研素材（不打包） |
| `.venv/` | 10818 | 341.6 MB | 虚拟环境（不打包，按 requirements 重建） |
| `dist/` | 1138 | 231.7 MB | PyInstaller 产物（不打包） |
| `build/` | 18 | 23.8 MB | 构建中间产物（不打包） |
| `raw/` | 23 | 9.0 MB | 原始采集数据（不打包） |
| `data/` | 63 | 5.2 MB | 坐标/网络/行情/模板/研究数据（**打包**） |
| `src/` | 54 | 1.1 MB | 核心代码（**打包**） |
| `tools/` | 117 | 0.5 MB | 工具脚本（**打包**，含本次新增 8 个） |
| `docs/` | 31+ | 0.5 MB | 文档（**打包**） |
| `tests/` | 14 | 0.3 MB | 测试（**打包**） |
| `logs/` | 33 | 0.2 MB | 运行日志（不打包） |
| `assets/` | 11 | 0.2 MB | UI 模板图片（**打包**） |
| `bin/` | 2 | <0.1 MB | 快捷启动脚本（**打包**） |
| `config/` | 1 | <0.1 MB | `config.yaml`（**打包**） |

### 1.3 核心模块清单（`tools/_audit_stats.py` 实测，日志：`docs/audit/stage0_logs/_audit_stats.py.log`）

| 文件 | 行数 | 文件 | 行数 |
|---|---:|---|---:|
| `__init__.py` | 14 | `models.py` | 94 |
| `ammo.py` | 238 | `ocr.py` | 194 |
| `anchors.py` | 177 | `planner.py` | 1425 |
| `app.py` | 422 | `safety.py` | 447 |
| `automation.py` | 341 | `sellflow.py` | 560 |
| `config.py` | 106 | `session.py` | 359 |
| `elevate.py` | 116 | `templates.py` | 116 |
| `fastio.py` | 307 | `ui_map.py` | 160 |
| `flows.py` | 1257 | `uinav.py` | 380 |
| `gui.py` | 1754 | `vision.py` | 101 |
| `winio.py` | 414 | `windows.py` | 232 |

合计：**src/dfauto 22 文件 / 9214 行**；tools **101 文件 / 10043 行**（含本阶段新增备份工具与阶段前审计脚本）。

### 1.4 环境与依赖版本

| 项 | 值 |
|---|---|
| OS | Microsoft Windows 11 家庭版 中文版（32 逻辑核，实测 Load 28%） |
| Python | 3.12.4（`.venv`） |
| pip | 26.3 |
| numpy | 1.26.4 |
| opencv-python | 4.10.0.84 |
| onnxruntime | 1.19.2 |
| rapidocr-onnxruntime | 1.4.4（PP-OCRv4，CPU） |
| pillow | 10.4.0 |
| PyAutoGUI | 0.9.54 |
| PyYAML | 6.0.2 |
| requests | 2.32.3 |
| pyinstaller | 6.22.3（构建用，非运行依赖） |
| Git | 2.49.0.windows.1（工程内未建仓） |
| Agent | `tools/live_agent.py` 提权常驻，`agent_state.json`：pid **129040**，alive=true，启动于 2026-11-15 03:31:32 |

> requirements.txt 与 venv 实测版本一致（逐项核对）；另有 `mss==9.0.1`、`pydirectinput==1.0.4` 在 requirements 中但本次未在 pip list 摘要中逐项核对（属已知项，记录为 UNKNOWN-1）。

### 1.5 配置基线

`config/config.yaml`（关键值，完整文件已打包）：
```yaml
game.exe_keyword: DeltaForceClient-Win64-Shipping
game.require_admin: true
market.fee_rate: 0.13            # 硬编码，与实测 13.1%~14.5% 浮动不一致
market.sell_discount: 0.98
market.refresh_seconds: 600
automation.dry_run: false        # ⚠ 实跑模式（见 §4.2）
automation.auto_buy_materials: false
automation.max_actions_per_minute: 24
automation.action_delay_ms: [350, 1200]
automation.max_consecutive_failures: 3
automation.idle_sleep_seconds: 600
automation.respect_daily_windows: enforce
automation.trade_buy_limit: 3
safety.max_spend_per_hour: 3000000
safety.max_spend_per_session: 20000000
safety.allow_market_buy: false     # 交易行购买默认关闭
safety.allow_market_sell: false    # 交易行出售默认关闭
safety.pause_on_unknown_screen: true
```

`data/rapidocr_fast.yaml`（关键值）：`use_cls=false`、`min_height=8`、`max_side_len=2000`、
`Det.limit_side_len=736 / limit_type=min`、`intra_op_num_threads=8 / inter_op_num_threads=2`、
`thresh=0.3 / box_thresh=0.5 / unclip_ratio=1.6`。

`data/ui_network.json`：version 2.0，generated_at 2026-11-15T02:30:00，22 节点 / 43 边（详见 §5.4）。

### 1.6 冻结校验（证明核心代码未变）

- 核心文件 SHA256 快照：`docs/audit/stage0_logs/core_hashes.txt`（36 条，覆盖 `src/dfauto/**/*.py`、
  `config/config.yaml`、`requirements.txt`、`DSH_WORK_RULES.md`、`data/ui_network.json`、
  `data/ui_click_map.json`、`data/sell_page_model.json`、`data/rapidocr_fast.yaml`、`tools/live_agent.py`、`tools/live_cli.py`）。
- 本阶段开始（14:40）后全项目新增/修改文件（排除 `_shots/.venv/research/dist/build/__pycache__/_backups`）：
  `DSH_WORK_RULES.md`、`tools/backup_stage0.py`、`docs/audit/stage0_logs/*`、`logs/select_recipe_fail.txt`（测试副产物，见 §3.5）。
  **`src/` 下没有任何文件被修改**（最新修改：`sellflow.py` 13:07:23、`fastio.py` 04:23:58、`uinav.py` 03:45:02）。

---

## 2. 备份（独立可恢复快照）

### 2.1 位置与内容
- 目录：`D:\DELL\Documents\DFAuto\_backups\stage0_20261115_144119\`
- 文件：
  | 文件 | 大小 | 说明 |
  |---|---:|---|
  | `DFAuto_stage0_snapshot.zip` | **2,394,624 B（2.39 MB）** | 253 个文件，DEFLATE 压缩 |
  | `MANIFEST_SHA256.txt` | 22,837 B | 逐文件 SHA256（253 行） |
  | `inventory.txt` | 2,692 B | 目录体积、排除清单、`_shots` 子目录清单 |
  | `BACKUP_INFO.md` | 2,099 B | 打包范围、排除理由、恢复步骤 |
  | `VERIFY.txt` | 184 B | zip 完整性 + 抽样哈希校验 |

- 打包范围：`src/ tools/ config/ data/ docs/ tests/ assets/ bin/` + 根目录 `*.md *.txt *.bat requirements.txt .w_test`。

### 2.2 排除清单及理由
| 排除项 | 体积 | 理由 |
|---|---:|---|
| `.venv/` | 341.6 MB | 可由 `requirements.txt` + Python 3.12.4 重建 |
| `_shots/` | 1143 MB | 证据/截图目录，体积过大；`inventory.txt` 记录了子目录文件数与体积 |
| `research/` | 361.5 MB | 外部调研素材，可重新获取 |
| `dist/`、`build/` | 255.5 MB | 构建产物，可重建 |
| `logs/`、`raw/` | 9.2 MB | 运行日志/原始采集，保留原地 |
| `__pycache__/` | — | 编译缓存 |

### 2.3 校验结果（`VERIFY.txt`）
```
zip 条目数=253（预期 253）
testzip=None
sample .w_test: OK
sample src/dfauto/market/sources.py: OK
sample 启动.bat: OK
```

### 2.4 恢复步骤
1. 停止所有 DFAuto 相关进程（尤其是提权 agent），避免文件占用；
2. `Expand-Archive -Path "D:\DELL\Documents\DFAuto\_backups\stage0_20261115_144119\DFAuto_stage0_snapshot.zip" -DestinationPath "D:\restore\DFAuto_stage0" -Force`
3. 确认后覆盖回工作区（先对比，避免覆盖新成果）；
4. 重建 venv：`python -m venv .venv` + `pip install -r requirements.txt`；
5. 完整性校验：对照 `MANIFEST_SHA256.txt`；
6. `_shots/`、`research/` 未打包，需保留原目录或另行备份。

### 2.5 回滚验证方式
- 恢复后对 `src/dfauto/**/*.py` 等 36 个核心文件重新计算 SHA256，与 `core_hashes.txt` 对比，应全部一致；
- 运行 §3 的 A/B 测试（预期 70 断言通过）与 `tools/_audit_graph.py`（预期结构统计与基线一致）。

---

## 3. 测试基线

### 3.1 测试清单与分类

| # | 测试脚本 | 类别 | 本阶段执行 | 结果 | 日志 |
|---|---|---|---|---|---|
| 1 | `tests/test_ammo.py` | A/B（纯逻辑，无外部操作） | ✅ | **26/26 passed**，exit 0 | `docs/audit/stage0_logs/test_ammo.py.log` |
| 2 | `tests/test_windows.py` | A/B（假 client，不联网） | ✅ | **7/7 passed**，exit 0 | `.../test_windows.py.log` |
| 3 | `tests/test_planner.py` | A/B（假 quotes + 内存价格库） | ✅ | **12/12 passed**，exit 0 | `.../test_planner.py.log` |
| 4 | `tests/test_store.py` | A/B（SQLite 内存库） | ✅ | **6/6 passed**，exit 0 | `.../test_store.py.log` |
| 5 | `tests/test_templates.py` | A/B（合成画布模板匹配） | ✅ | **5/5 passed**，exit 0 | `.../test_templates.py.log` |
| 6 | `tests/test_flows_static.py` | B（真实截图离线 OCR/分类） | ✅ | **7/7 passed**，exit 0 | `.../test_flows_static.py.log` |
| 7 | `tests/test_real_screens.py` | B（真实截图离线，不发送键鼠） | ✅ | **7/7 passed**，exit 0 | `.../test_real_screens.py.log` |
| 8 | `tests/test_e2e_mock.py` + `tests/mock_game.py` | **C**（启动 Tk Mock 窗口 + 可能真实 SendInput + 临时 monkeypatch `winio.find_game_window`） | ❌ 未执行 | —（按规则：副作用不能完全确认安全则不执行） | — |
| 9 | `tests/_probe_win.log` | 历史日志 | 不适用 | 仅作历史证据 | `tests/_probe_win.log` |

**合计本次执行 7 个脚本、70 条断言全部通过**（历史 2026-11-15 14:26 曾执行前 4 个得 47 条通过；本次新增 planner/store/templates 三个，共 70）。

### 3.2 未执行测试及理由（C 类）
`tests/test_e2e_mock.py` 虽不操作真实游戏，但：
- 会创建 Tk 窗口（`mock_game.py:1127`）；
- 探测/使用真实 `SendInput`（`test_e2e_mock.py:109-141`），可能移动真实光标/前台窗口；
- 运行期把 `winio.find_game_window` 临时改为 `None`（`test_e2e_mock.py:157`），对同进程外无影响，但属全局 monkeypatch；
- 属于"Agent/本地窗口交互类"，按 `DSH_WORK_RULES.md` §8 与阶段 0 约束，**未经确认不执行**。
→ 建议阶段 1 前由用户在场时单独安排（可加 `--mock-only` 开关验证）。

### 3.3 历史测试结果与证据（不可当作本次结果）
| 证据文件 | 内容 | 性质 |
|---|---|---|
| `_shots/buy_coolant_20261115_033311.log` | 买冷却剂流程 ✓×5 | 历史实机（旧栈） |
| `_shots/console_run2.txt` | 运行输出 ✓×5 | 历史实机 |
| `_shots/nav_demo_console.txt` | 导航 1✓/13✗（`lobby→tradehall_buy` 连续失败） | 历史实机（uinav） |
| `_shots/ui_go_demo.log` | 导航 13✓/16✗ | 历史实机（uinav） |
| `_shots/*fail*.png` | 28 张失败现场截图（12:11–13:49） | 历史实机 |
| `logs/select_recipe_fail.txt` 等 | 旧 flows 失败 dump（含 OCR 文本） | 历史实机 |

### 3.4 测试副作用记录
- 离线测试运行会写 `logs/`（本次产生/更新 `logs/select_recipe_fail.txt`，来自 `flows.py:601` 的 `dump()`，
  由 `test_real_screens.py` 触发）——**只写本地日志文件，无游戏操作**；
- 运行测试会在 `tests/__pycache__/` 生成 `.pyc`（已存在，非本次新增目录）。

### 3.5 测试覆盖缺口（对阶段 1 有直接影响）
- **无 pytest / unittest / CI**：测试均为"自带 assert + main"的独立脚本，需手动逐个跑；
- `uinav.py`、`fastio.py`、`sellflow.py`、`tools/live_agent.py`、`tools/live_cli.py` **零自动化测试**；
- `gui.py`、`automation.py`、`safety.py` 零覆盖（阶段前审计结论一致）；
- 导航网络 `data/ui_network.json` 无结构校验测试（本次只能用 `tools/_audit_graph.py` 临时校验）；
- 文件总线协议（JSONL 序号/轮询/归档）无测试。

---

## 4. Safety 实际保护情况（静态追踪 + 安全离线验证，未改任何代码）

### 4.1 事实链（每条带证据）
1. `gui.py:436` 创建 `self.safety = Safety.from_config(self.cfg)`；
2. `gui.py:1426` 把 `safety=self.safety` 传给 `AutomationRunner`；
3. `automation.py:37/41` 仅 `self.safety = safety` 保存，**全文件再无 `self.safety` 使用**（grep 证据）；
4. `Safety.acquire()`（`safety.py:229`）是 `check_action/note_spend` 的唯一组合入口，但**全项目 0 调用**
   （仅定义与自检脚本 `safety.py:429-439` 使用）；
5. `check_action/note_action/check_spend/note_spend/summary_line` 均**只在 safety.py 内部定义或自检中调用**（grep 结果：调用点全部位于 safety.py 自身）；
6. 实际限频/延迟在**另一条链**：`session.py:175-206`（`_rate_ok`/`_delay`，读 `cfg.automation.max_actions_per_minute` 与 `action_delay_ms`）；
7. 急停实际生效路径：`gui.py:1464` `safety.emergency_stop()` + `runner.stop()` → `automation.py:67` 置位 `_stop`/`session.stopped`，
   主循环 `automation.py:176` 每轮检查 → **急停有效，但不是通过 Safety 门控**；
8. `dry_run` 实际路径：`automation.py:143-146` 读 `cfg["automation"]["dry_run"]`（当前 **false**）→ `GameSession(dry_run=False)`
   → `session.py:199/225/242/271/287` 处 dry-run 分支**不触发**，点击/按键真实下发；
9. GUI 探针类按钮显式 `dry_run=True`（`gui.py:1195`），与自动化主循环不同。

### 4.2 操作类型保护矩阵（阶段 0 冻结结论）

| 操作类型 | 当前保护机制 | 是否实际生效 | 风险等级 | 缺失保护 |
|---|---|---|---|---|
| 交易行购买 | `flows.market_buy(allow=False)` 默认关闭 + 单价/总价上限 + 确认弹窗总价二次核对 + 等"购买成功"（`flows.py:1109-1185`） | **部分**：`automation._maybe_trade` 用 `cfg.safety.allow_market_buy`（当前 false）→ 不执行；直接调用 tools 脚本时绕过 | 中 | 无 Safety 花费累计（`note_spend` 未接入）；tools 直连入口无白名单 |
| 交易行出售/上架 | `flows.market_sell(allow=False)` 默认关闭 + 单价>0 + 最低价校验 + 价格回读 + 等"上架成功"（`flows.py:1187-1257`）；新栈 `sellflow.submit_listing(confirm=False)` 抛 `PermissionError` | **部分**：旧栈默认关闭；`tools/sell_ttv.py`、`sell_verify_one.py` 有独立真实提交路径（仅有价格阈值/人工授权，无 Safety） | 中高 | 无统一"提交闸门"；成功判据"上架成功"文本在实测 UI 中不可靠（应看左栏卡片） |
| 工作台制造 | `craft_one(allow_buy=False)` 材料购买受 `allow_buy` 控制；`automation` 传 `auto_buy_materials`（false） | **部分**：制造本身**无 allow 参数**，只要计划有任务就会点制造；`dry_run=false` 时真实提交 | 高 | 制造无授权开关；`craft_one` 失败后任务保留→下轮重试（重复提交风险） |
| 收货/领取 | `claim_all()` / `claim_from_production()` 无任何授权参数或 Safety 检查（`flows.py:755-773, 882+`） | ❌ 不生效 | 中 | 无闸门；由主循环在 `specops_home` 自动执行 |
| 部门兑换/购买 | `buy_department_item()` 无授权参数（仅 `max_total` 预算），点击后仅 `sleep(1.3)` 即返回 `"bought"`，无成功校验（`flows.py:837-879`） | ❌ 不生效 | 高 | 无授权、无结果验证、无重试保护 |
| 中止制造 | `_match_action` 识别到 `abort` 按钮时，`craft_one` 会"跳过/收货"，但 `click_action(expect="craft")` 兜底可能点到中止区域 | ⚠ 间接 | 中高 | 无"中止"白名单/二次确认 |
| 交易行/页面导航点击 | 无 Safety 介入；仅 `session._rate_ok` 限频（默认 24 次/分） | 部分（限频生效） | 低中 | 限频是唯一全局约束；无"动作总数/时长"预算 |

### 4.3 绕过 Safety 的直接执行入口（结构性问题）
| 入口 | 证据 | 说明 |
|---|---|---|
| `gui.py:1395-1414` 启动自动化 | 仅检查窗口/计划存在，**无确认对话框**；`dry_run` 取配置（false） | 一次点击即进入实跑模式 |
| `tools/buy_coolant.py` | 真实购买第 168-169 行点击购买条；阈值 358,000 | 不读 Safety，也不读 `allow_market_buy` |
| `tools/sell_ttv.py` | 真实上架；`--min-price` 闸门 + `--dry-run` 参数 | 不读 Safety |
| `tools/sell_verify_one.py` | 真实上架（流程内硬编码提交）；仅 `expected_income>0` 与全选校验 | 不读 Safety |
| agent 原语 | `screen_click`/`click`/`key`/`wheel` 由任一客户端直接调用 | 无操作白名单/预算；agent 只做单动作，不做决策 |
| `app.py` / GUI 探针 | `GameSession(dry_run=True)` 显式干跑 | 安全（但属"第二套入口"） |

### 4.4 重复提交风险分析
| 场景 | 代码事实 | 风险 |
|---|---|---|
| 制造提交后校验失败 | `flows.craft_one` 点击后 `_verify_started()` 失败 → `dump("craft_unconfirmed")` → 返回 `"failed"`（`flows.py:731-753`）；`automation.py:209-234` 任务**不移除** → 下一轮重试 | **中高**：若制造已开始但界面未刷新，下一轮可能再次点击制造；有 `abort` 检测可降低但非保证 |
| 交易行购买提交后未确认 | 等"购买成功"6s 失败 → `failed`，函数内不重试；`automation` 遇 `!= bought` 即 `break` | 中：不会自动重复，但"已成交但未确认"时人工重试可能重复买 |
| 交易行上架提交后未确认 | 等"上架成功"6s 失败 → `failed`；不重试 | 中：同上；且实测成功判据应是"左栏新卡片"而非文本 |
| 收货 | `claim_from_production` 失败仅 `esc` 返回 False；主循环下轮再收 | 低（收货幂等性较高），但无"已领取"确认 |
| 部门购买 | 点击后无验证直接返回 `"bought"` | 中高：可能重复兑换/超预算 |
| 新栈 sellflow | `submit_listing(confirm=False)` 抛异常；`batch_sell(confirm=False)` 只演练 | 低（设计正确） |

### 4.5 Safety 结论
- **Safety 对象存在、但未进入任何真实动作路径**；当前实际保护 = `session` 限频 + 各业务流程自带的局部阈值/开关 + 主循环连续失败自停（`automation.py:316-341`）。
- `config.yaml dry_run: false` **意味着旧 GUI 一旦启动自动化就是实跑**（含制造/收货/领取，其中制造与收货无授权开关）。
- `tools/` 脚本是独立真实操作入口，**完全不受 Safety 约束**。
- 阶段 1 不应顺手修 Safety（避免扩大范围），但阶段 2/4 必须把 Safety 接到动作路径（见准入建议 §8）。

---

## 5. 性能与可靠性基线

### 5.1 本次实测（离线、无游戏；测量脚本与日志见 `docs/audit/stage0_logs/`）

| 指标 | min | med | max | 脚本/说明 |
|---|---:|---:|---:|---|
| OCR 整帧 959×540（fast 配置，无缓存） | 1421 ms | **1423 ms** | 4198 ms | `_audit_perception.py` |
| OCR ROI 网格 0.63–0.99×0.16–0.95 scale2 | 493 ms | **495 ms** | 1671 ms | 同上 |
| OCR ROI 小面板 0.53–0.80×0.26–0.69 scale3.2 | 471 ms | **478 ms** | 1492 ms | 同上 |
| OCR ROI 表头 0.62–0.98×0.13–0.19 scale3 | 1307 ms | **1315 ms** | 1352 ms | 同上（宽 ROI，性价比低） |
| OCR ROI 顶栏 全宽×0.14 scale2 | 1846 ms | **1857 ms** | 3944 ms | 同上 |
| 模板匹配（17×21 灰模板，全帧） | 15 ms | **22 ms** | 28 ms | 同上 |
| 模板匹配（网格 ROI） | 4 ms | **4 ms** | 6 ms | 同上 |
| 帧差（全帧 absdiff） | 17 ms | **17 ms** | 18 ms | 同上 |
| ImageGrab 全屏（1920×1080） | — | **32.6 ms** | — | `_audit_io_bench.py` |
| PNG 保存全屏 | — | **163.3 ms** | — | 同上（截图链路最大单项） |
| PNG 保存 960×540 区域 | — | **52.6 ms** | — | 同上 |
| PNG 解码（cv2.imread 全屏） | — | **35.3 ms** | — | 同上 |
| `_next_id()`（读 1089 条命令） | — | **4.0 ms** | — | 同上 |
| 客户端结果轮询单次全量解析（1089 行） | — | **24.4 ms** | — | 同上（`live_cli.py:68-85`，每次轮询全量解析） |

### 5.2 历史数据（非本次复测，仅作参考）
| 指标 | 值 | 来源 |
|---|---|---|
| `FastAgentIO.shot()` | 406–414 ms（n=4） | `docs/perf_notes.md`（阶段前） |
| `FastAgentIO.click()` | 580–700 ms | 同上 |
| agent `status` | 147 ms | 同上 |
| 旧 agent `cap` | 8.3–9.4 s | 同上 |
| 旧点击（含截图+OCR校验） | 5.8–7.0 s | 同上 |
| 已知缓存污染 | 旧脚本对同帧重复计时会命中 `fastio.ocr` md5 缓存（`fastio.py:175-192`） | 阶段前审计 §5.3 |

### 5.3 阶段 1 的目标值（建议，非实测）
- Controller 统一后：`capture` P50 ≤ 250 ms（当前 shot 410ms，其中 PNG 保存/轮询可优化）；
- 单次页面识别（ROI）P50 ≤ 600 ms（当前 ROI 478–495ms 已接近；整帧 1423ms 应避免）；
- 模板定位 P50 ≤ 50 ms（当前 22ms）；
- 不允许用缩短固定 sleep 换性能（见 DSH_WORK_RULES §4）。

### 5.4 UI 网络基线（`tools/_audit_graph.py` / `_audit_network.py` 日志）
- 节点 22 / 边 43；悬空边 3（E00→nav_仓库、E01→nav_特战干员、E05→nav_改枪台）；
- 孤儿节点 2（esc_menu、market_sell_dialog）；从 lobby 可达 19/22；
- 边字段：`expect_any` 1/43、`from_any` 5/43、`require_text` 6/43；`timeout/retry/on_fail/on_error/weight/cost/max_times` 全 0/43；
- 节点字段：`roi` 0/22、`require` 1/22、`negative` 10/22、`priority` 9/22、`anchors` 2/22。

### 5.5 可靠性基线（已知失败案例）
| 案例 | 证据 | 结论 |
|---|---|---|
| `lobby→tradehall_buy` 连续失败 | `_shots/nav_demo_console.txt`（1✓/13✗）、`_shots/ui_go_demo.log`（13✓/16✗） | 边缺失败出口；识别可能误判（"实际 lobby/specops_3d"） |
| 设施/配方流程失败 | `_shots/*open_facility_*_fail.png`、`*select_recipe_fail*`、`_shots/failure.png`（28 张） | 旧 flows 全帧识别+固定等待不稳定 |
| 交易行成功判据 | 13:08 实测：上架成功后**无"上架成功"文本**，只有左栏新卡片 | `flows.market_sell` 等待"上架成功"会误判失败（应改用卡片判据） |
| 识别失败静默兜底 | `flows.py` 多处 `click_norm` 固定锚点兜底 | 可能点错位置 |

### 5.6 存储与总线基线
| 项 | 当前值 |
|---|---|
| `_shots` 总大小 / 文件数 | **1143 MB / 2671 个** |
| `_shots/live_bus/shots` | **2184 张** |
| `commands.jsonl` | 1089 行 / 116.5 KB |
| `results.jsonl` | 1089 行 / 1149.6 KB（客户端每次轮询全量解析） |
| 归档 | `archive_*` 3 组（手工归档；无自动轮转） |
| Agent 进程 | pid 129040（提权常驻），启动 03:31，累计 CPU 23263s |

### 5.7 已知业务流程阻塞（阶段 1 前状态）
- 新栈 agent **无文本输入命令**（`type_text` 缺失）；旧栈 `session.type_ascii` 已有（`session.py:279`）；
- 交易行「上架数量 X/15」语义未知（挂 5 张卡片仍显示 4/15）；
- 容器分类条 8 图标仅识别 5 个 tooltip；
- 数量徽标 OCR 未验证；3 件堆叠全选未验证（只在 2 件验证过）；
- 制造「一键补齐清单」确认/取消按钮坐标未采集；
- TTV 库存去向未知（04:36 有 5 堆 241 发，04:49 后弹药容器消失）；
- 制造批次 #1（约 12:03 完成）之后是否已收货/开第二批：**UNKNOWN**（本阶段禁止上机，未检查）。

---

## 6. 已知问题清单（阶段 0 冻结版）

| ID | 类别 | 描述 | 证据 | 影响 | 建议阶段 |
|---|---|---|---|---|---|
| K1 | 安全 | Safety 未接入动作路径 | `automation.py:41`；`safety.py:229` 0 调用 | 花费/限频/急停门控失效 | 2/4 |
| K2 | 安全 | `dry_run:false` 实跑；制造/收货/部门无授权开关 | `config.yaml:43`；`flows.py:685,755,837` | 误操作/资产损失 | 立即（配置层，待用户决定） |
| K3 | 安全 | `tools/` 存在真实操作入口，不受 Safety 约束 | `tools/buy_coolant.py:168`、`sell_ttv.py`、`sell_verify_one.py` | 结构风险 | 4 |
| K4 | 安全 | 制造提交后校验失败→任务重试（重复提交风险） | `flows.py:731-753` + `automation.py:209-234` | 重复制造 | 4 |
| K5 | 可靠性 | UI 网络边无 timeout/retry/失败出口；3 悬空边/2 孤儿 | `data/ui_network.json` + `_audit_graph.py` | 导航失败不可局部恢复 | 3 |
| K6 | 性能 | uinav 双整帧 OCR（agent+客户端） | `uinav.py:45-60`、`live_agent.py:77-79` | 每次 locate 5–9s | 1/2 |
| K7 | 性能 | 全帧 OCR 默认路径；22/22 节点无 ROI | `session.py:145-151`、`uinav.py:102-125` | 单次识别 1.4–3.5s | 2 |
| K8 | 性能 | 总线全量轮询/解析 + PNG 保存 | `live_cli.py:68-85`、`_audit_io_bench` | 410ms/命令且随行数增长 | 3 |
| K9 | 维护 | 两套并行栈（旧 GUI/新工具） | 阶段前审计 §2/§3 | 重复实现、测试缺口 | 1–4 |
| K10 | 维护 | 无 pytest/CI；uinav/fastio/sellflow/agent 零测试 | `tests/` 现状 | 改动不可验证 | 0/1 |
| K11 | 数据 | 配置 `fee_rate: 0.13` 与实测 13.1–14.5% 不符 | `config.yaml:16`、阶段前审计 §5 | 利润测算偏差 | 4 |
| K12 | 数据 | 数据库列/文案漂移：`上架数量` 语义、分类条映射不全 | 阶段前审计 §10 | 自动售卖判据风险 | 3/4 |
| K13 | 运维 | `_shots` 1.14GB、无自动轮转/清理 | §5.6 | 磁盘增长 | 3 |
| K14 | 测试 | e2e_mock 属 C 类未执行 | `test_e2e_mock.py:109-157` | 集成路径未验证 | 用户在场时 |

---

## 7. UNKNOWN / BLOCKED 清单

| ID | 项 | 原因 |
|---|---|---|
| U1 | `mss==9.0.1`、`pydirectinput==1.0.4` 是否与 venv 一致 | 本次 pip list 摘要未逐项列出（requirements 有） |
| U2 | agent 侧真实截图分解（游戏前台） | 本阶段禁止上机；ImageGrab/PNG 数据来自桌面环境 |
| U3 | 11-15 12:03 制造批次是否已收货/开第二批 | 禁止上机检查 |
| U4 | TTV 241 发去向 | 需用户确认或上机查（禁止本阶段上机） |
| U5 | 「上架数量」语义、分类条完整映射、徽标 OCR、3 件堆叠全选 | 阶段前审计遗留 |
| U6 | `test_e2e_mock` 的运行副作用边界 | 未执行（C 类），需用户在场 |
| U7 | 旧 `logs/` 历史 dump 是否包含敏感信息 | 未逐条审阅，仅记录存在 |

---

## 8. 本阶段新增文件与合规声明

### 8.1 新增文件
| 文件 | 用途 |
|---|---|
| `DSH_WORK_RULES.md` | 长期开发规则（用户要求的交付物） |
| `tools/backup_stage0.py` | 阶段 0 快照备份脚本（只读源文件，只写 `_backups/`） |
| `docs/audit/DFAuto_阶段0_工程冻结报告.md` | 本报告 |
| `docs/audit/DFAuto_阶段0_阶段1准入建议.md` | 阶段 1 准入建议 |
| `docs/audit/stage0_logs/`（13 个日志：7 个测试日志 + 5 个审计测量日志 + `core_hashes.txt`） | 测试与测量原始输出、`core_hashes.txt` |
| `_backups/stage0_20261115_144119/`（5 个文件） | 工程快照（zip 2.39MB + manifest + info） |

### 8.2 合规声明
- 未修改 `src/`、`tools/` 既有脚本、`config/`、`data/`、`tools/live_agent.py`；
- 未启动游戏/WeGame，未连接游戏窗口，未发送任何游戏内键鼠；
- 未执行购买/上架/制造/兑换/收货/中止；
- 测试均为 A/B 类（离线）；C 类（e2e_mock）未执行；D 类不存在。

---

## 9. 验收自检（对照任务书）

| 验收项 | 结果 | 证据 |
|---|---|---|
| `DSH_WORK_RULES.md` 已创建、内容完整 | ✅ | §8.1，8689 B |
| 工程状态已冻结并可恢复 | ✅ | `_backups/stage0_20261115_144119/`（253 文件 zip + manifest + verify） |
| 核心代码与业务行为未变化 | ✅ | `core_hashes.txt`；14:40 后修改清单；`src/` 最新 mtime 13:07 |
| 未启动游戏/未游戏内操作 | ✅ | §8.2 |
| 测试结果区分通过/失败/未执行 | ✅ | §3.1（7 通过 / 1 未执行） |
| Safety 真实调用情况查明 | ✅ | §4（未被调用，证据齐全） |
| 阶段 1 范围/验收/回滚明确 | ✅ | `DFAuto_阶段0_阶段1准入建议.md` |
