# DFAuto POST-DEBUG 实施报告

- 项目：`D:\DELL\Documents\DFAuto`
- 时间：2026-11-17 00:52–12:45（Asia/Shanghai）
- 范围：Debug Console D1–D4 收口 + 后续阶段 3.5/4/5/6 审计 + 工程基线（Git/版本/EXE/文档）
- 边界：未启动/操作真实游戏资产；未执行真实购买/出售/制造/兑换；真实执行项保持 BLOCKED。

## 0. 批判性盘点：哪些已做、不要再重复

| 项目 | 实际状态 | 本轮处理 |
|---|---|---|
| Debug Console 设计/UI | 设计已有；UI 本轮实现 | 保留独立模块，不重写 `gui.py` |
| 阶段 4 services | `services/{buy,sell,craft,exchange}.py` 已实现，203 断言 | **不重复开发**，只验收并纠正路线图 |
| 阶段 5 supervisor | TaskQueue/Checkpoint/Watchdog/Reconciler/Ledger 已实现，353 断言 | **不重复开发**，只记录真实执行 BLOCKED |
| Test e2e mock | `test_e2e_mock` 已存在，15 步 Mock 链 | 不另造 Mock 链；只记录焦点环境 flake |
| 历史 Stage 1–5E accept | 冻结基线，曾记录环境/哈希失败 | **不重跑**，保持归档；不用它冒充当前门禁 |
| 阶段 6 economy/scheduler | 本轮已补统一行情入口、依赖注入、独立 scheduler、fixed-quote 验收 | ✅ 离线完成；真实行情/真实执行仍不冒充 |
| Git | 无仓库 | 已初始化、提交、打 tag |
| 版本号 | 包 0.1.0 / config 0.1.4 | 已统一为 0.1.4 |

> 原则：已完成功能不重写；真实资产/真实 Agent 动作没有授权/数据时标 BLOCKED。

## 1. Debug Console 验收结果

| 项 | 结果 |
|---|---|
| 数据模型/采集层测试 | **17/17 PASS** |
| GUI 冒烟（fake capture，无游戏） | **19/19 PASS** |
| 真实游戏 `--once` | PASS；state=lobby，OCR 21 行，ROI 33，960×540 |
| 真实 Console GUI smoke | **7/7 PASS**；截图 `docs/testing/debug_console/real_console.png` |
| 启动入口 | `启动DebugConsole.bat` 与 `python -m dfauto.debug_console` |
| 安全 | 无业务按钮；无 click/key/wheel；不覆盖生产 ROI/config |

Debug Console 已具备：实时截图、OCR 框/坐标、ROI 可视化、State/evidence、UNKNOWN、
日志、单次截图/识别、暂停/恢复、模板扫描、手动 ROI 内存/独立文件、保存证据。

未做：D5 真实单步/dry-run。
本轮已补主 GUI 日志栏「打开调试窗口」入口（源码模式启动独立只读进程；EXE 模式提示
使用 `启动DebugConsole.bat`），不改变 Debug Console 只读边界。

## 2. 新基线与回退锚点

- Git：**已初始化**，分支 `main`；基线提交 `7b909b8`
  `chore: establish tested DFAuto baseline with read-only Debug Console`；
  后续报告提交 `2d45421`；阶段 6 代码提交 `8d03255`
  `feat(phase6): economy boundary, deterministic scheduler chain, GUI debug entry`；
  阶段 6 验收文档提交与标签 `post-phase6-economy-20261117` 指向同一验收提交；
  另有 `post-debug-baseline-20261117`、`post-debug-engineering-20261117`。
- `.gitignore` 排除 `.venv/dist/build/_backups/_shots/logs/raw/research/`、
  EXE 构建树、数据库/计划生成物；未 push 远端。
- POST-DEBUG 最新锚点：`_backups/post_debug_20261117_005522/`
  （159 文件 / 9.2 MiB，SHA256 manifest 0 不一致）。
- Debug Console 阶段锚点保留：`_backups/debug_console_20261117_004532/`（156 文件 / 9.2 MiB）。
- 阶段 6 锚点：`_backups/phase6_economy_20261117_123924/`（13 个关键文件 + SHA256SUMS）。
- 旧锚点保留：`_backups/test_completion_round2_final_20261117_0008/`。

## 3. 阶段 3.5（真实截图回放/统一状态）实际进度

**部分完成，真实覆盖不足。**

- UI Network：26 节点 / 51 边，0 悬空/0 孤儿/0 不可达；`test_network_v3` 19/19、
  `test_nav_replay` 19/19 通过。
- fixture：导航回放 26 帧、视觉 6 屏；ROI 33（24 校准 / 9 未校准）。
- 真实 960×540：大厅及三设施标题/3 帧稳定已验证；真实 1920×1080 **BLOCKED**（本次未改分辨率）。
- “每条边 ≥3 真实帧”仍未达标（历史 6/48），不得把 synthetic/Mock 计入真实覆盖。
- 真实帧↔预期状态表尚未自动生成完整覆盖表。

## 4. 阶段 4：业务层收敛

**已实现，不重复开发。**

实际代码：

- `src/dfauto/services/{buy,sell,craft,exchange}.py` 存在，统一入口 `get_service`；
- `services/base.py` 统一 `ServiceResult` 5 态、`SubmitGate` 提交前/单次提交/提交后验证；
- `services/compat.py` 保留旧 `flows/sellflow` 适配；
- 测试：`test_services_buy_sell` 63、`test_services_compat` 38、
  `test_services_craft_exchange` 57、`test_services_gate` 45，共 **203 断言**，全部通过。

结论：阶段 4 离线已完成（真实提交 BLOCKED）；本轮**未改** services，仅把路线图
阶段 4 从“未开始”纠正为“✅ 离线完成并验收”。

## 5. 阶段 5：监督层

**已实现，不重复开发。**

- `supervisor/`：TaskQueue、Checkpoint/WAL、Watchdog、Reconciler、SafetyLedger、
  SubmitGuard、events/journal、runtime、converter 等均存在；
- 测试：`test_supervisor_*`、`test_stage5e_*` 共 **353 断言**通过；
- 覆盖：任务状态机、WAL/快照/恢复、幂等、预算、watchdog、对账、提交守卫；
- 未完成：真实 kill 恢复、真实资产对账、真实 ENFORCE/Agent 动作，均 BLOCKED。

## 6. 阶段 6：经济层纯化与调度

**✅ 离线完成并验收；真实行情联网/真实资产执行未验证。**

专项记录：[`DFAuto_PHASE6_ECONOMY_SCHEDULER.md`](DFAuto_PHASE6_ECONOMY_SCHEDULER.md)。

本轮实际新增/修改：

- `src/dfauto/economy/market.py`：统一行情入口 `fetch_market(cfg, fast, force, fetcher)`，
  返回 `MarketSnapshot`；支持注入 fetcher（`MarketSnapshot` 或旧 `(quotes, info)`）；
  `load_fixture()` 读取固定 quotes；`__init__.py` 导出。
- `src/dfauto/scheduler.py`：独立 `TaskBatch` + `build_task_batch(plan, run_id, task_id_factory)`；
  `create_runtime_for_plan(...)` 只创建 dry-run `SupervisorRuntime`，不绕过 ServiceAdapter/
  SubmitGate。
- `planner.generate_plan(..., market_loader=...)`：默认走 `economy.market.fetch_market`；
  固定 fixture/测试可注入 loader，完全不联网。原 `generate_plan` 对
  `fetch_core/fetch_all_detailed` 的直接依赖已移除。
- `planner.build_plan(..., window_client=...)` / `generate_plan(..., window_client=...)`：
  每日窗口分析的 zxfps 客户端可注入；仅当 `daily_window_targets` 非空且未注入时才默认取客户端。
- `tests/fixtures/post_debug/quotes.json`：固定 quotes fixture（合成数据，不代表真实覆盖）。
- `tests/test_economy_scheduler.py`：**23/23 PASS**，覆盖 fixture→纯计划→确定性指纹、
  固定任务 ID、TaskQueue→ServiceAdapter→FakeBuy/FakeCraftBackend→checkpoint；
  dry-run 零真实提交；注入 window client 不退回联网。
- `tests/test_gui_debug_entry.py`：**13/13 PASS**，覆盖主 GUI 按钮绑定、子进程启动契约、
  EXE 模式提示；不弹真实 GUI、不发输入。

边界：`fetch_market` 未注入时默认仍联网（保持原行为）；`_attach_daily_windows` 在配置
targets 时仍可能联网；这两点已显式可注入，但未做“强制离线”开关。真实行情可达性、真实
资产/真实 Agent 动作仍未验证，不因离线测试通过而宣称完成。

## 7. 端到端集成

- 新增离线链路测试 `test_economy_scheduler`（23/23）：
  `quotes fixture → planner.generate_plan(market_loader) → build_plan →
  plan_to_tasks/build_task_batch → TaskQueue → ServiceAdapter(dry_run) →
  FakeBuyBackend/FakeCraftBackend → checkpoint/WAL`。
  断言：两次运行计划指纹一致、任务 ID 可复现、任务全部 DONE、零真实提交、checkpoint 落盘、
  batch 与 run 指纹关联。
- `test_e2e_mock`：15/15 PASS（Mock 窗口；flow 级截图→OCR→动作→状态流转）。
- 仍未覆盖：上述链路中的 Controller/Perception 段没有用 `FakeController` 冒充接入
  ServiceAdapter；`FakeController` 的协议/契约由 `test_fake_controller` 等独立覆盖。
  若要做“同一链含 Controller/Perception”，需要新增混合适配层，不能把 fake 业务后端
  冒充成 Controller 验证；本轮不伪造该结论。

## 8. 工程化收尾

| 项 | 状态 |
|---|---|
| Git | ✅ 初始化，`main` + commit + tag；未 push |
| 版本统一 | ✅ `src/dfauto/__init__.py` 0.1.4 与 config 0.1.4 一致 |
| EXE | 已有 `docs/testing/exe_after_debug/dist/DFAuto/DFAuto.exe`（旧构建，**未含本轮阶段 6 变更**）；SHA256 `A4C69FA635BADDA0F078C7B5B189CDF343B7B2080E0DC648A27FAFAC14BE2388`；7,791,244 bytes；3 个 ONNX 模型；需重建 |
| `--version/--selftest` | 源码 0；EXE `--version` 0、`--selftest` 0 失败（从临时工作目录） |
| Debug Console 启动 | `启动DebugConsole.bat` / `python -m dfauto.debug_console` |
| README | 已加 Debug Console 使用段 |
| 测试报告 | 测试收尾报告 + Debug Console 开发报告；本轮新测试 **49 个脚本（有效 49/49，1182 断言）** |
| 发布前清单 | 尚未建立正式发布 gate；EXE 属开发版 |

## 9. 测试与中断恢复核查

- 连续中断后检查：无 `.git` 旧状态；Debug Console 源/测试/文档完整；
- `test_supervisor_legacy_guard` 曾因 Debug Console docstring 出现 “supervisor” 被静态
  依赖检查误报，已改为中性措辞；本轮因新增 `scheduler.py` 直接编排 Supervisor，显式加入
  5E 入口白名单，重跑 **26/26 PASS**。
- 新增脚本：`test_economy_scheduler` **23/23**、`test_gui_debug_entry` **13/13**；
  `test_planner` **12/12** 无回归；Debug Console 专项 `17/17` + `19/19`。
- 全量单轮：**49/49 脚本 PASS，1182 断言**（`test_e2e_mock` 245.4s，未再 flake）；
  汇总 `docs/testing/logs/offline_suite_summary.json`（2026-11-17T12:44:52+08:00）。
- Mock 输入未触真实游戏；真实资产/真实 Agent 动作仍未执行。

## 10. 未完成 / BLOCKED / 下一阶段建议

- 真实 1920×1080、真实 Agent 动作、真实资产操作、kill/对账：**BLOCKED**。
- 阶段 6 economy/scheduler：**离线完成并验收**（`economy.market`、planner 注入、
  `scheduler.TaskBatch`、fixed-quote 链路、主 GUI 调试入口）；真实行情联网默认行为保留，
  未做强制离线开关，真实执行仍未验证。
- 阶段 4/5 不再重复开发；只做真实环境补验。
- 当前 EXE 未包含本轮 `gui.py/planner.py/economy/scheduler` 变更，需重建后再发布。
- 下一阶段优先级：
  1. 1920×1080 真实采集（需人工改分辨率）；
  2. EXE 重建 + `--version/--selftest` 复验 + 发布清单；
  3. Git 远端/分支策略；保留 tag 回退；
  4. 真实行情/真实 Agent 动作在授权环境下的分步验证。

> 本报告只记录实际代码和测试证据；阶段 4/5/6 标“离线完成”，真实执行标 BLOCKED。
