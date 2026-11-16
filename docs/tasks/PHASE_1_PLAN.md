# PHASE_1_PLAN.md — 阶段 1（Controller 抽象）完整实施计划

- 版本：v1.0（2026-11-15，阶段 1 启动时）
- 正式依据：`docs/audit/架构审计_DFAuto_2026-11-15.md` §9 阶段 1（`:577-582`）
- 范围依据：`docs/audit/DFAuto_阶段0_阶段1准入建议.md` §1/§4/§6/§8/§9
- 进度跟踪：`docs/tasks/PHASE_1_PROGRESS.md`
- 完成后报告：`docs/audit/DFAuto_阶段1_完整实施报告.md`

## 1. 阶段目标

在**不改变业务行为、不重写旧 GUI** 的前提下，把 L0 执行层收口为统一 `Controller` 协议：

- `FastAgentController`（提权 Agent 后端）、`LegacySessionController`（旧 GameSession 适配）、
  `FakeController`（离线替身）三种实现共用同一协议；
- `FastAgentIO` / `uinav.AgentIO` 正式适配协议（保留旧公共 API）；
- `src` 不再反向依赖 `tools`；
- `health()` 能区分 Agent 存活 / 连接异常 / 不可用；
- 建立可持续的 Agent 工程协作体系（协议/计划/进度/ADR/状态/风险文件）。

## 2. 子任务与依赖

| # | 子任务 | 依赖 | 状态 |
|---|---|---|---|
| M1 | 总线收口 + Controller 协议 + Fake + 测试（上一任务完成） | 阶段 0 | ✅ 已完成（119 断言） |
| S1 | 文档/协作体系：运行协议、计划、进度、ADR、状态、风险、索引 | M1 | 本次完成 |
| S2 | `controller/fast.py`：FastAgentController（screen_cap/screen_click/key/wheel/foreground/health/metrics） | M1 | 本次完成 |
| S3 | `controller/legacy.py`：LegacySessionController（GameSession 适配；不改旧栈） | M1 | 本次完成 |
| S4 | `FastAgentIO` 委托 Controller；`uinav.AgentIO` 协议适配；统一语义 | S2/S3 | 本次完成 |
| S5 | 测试体系：Fast/Legacy/契约/兼容 + 导航离线试点；M1 119 断言保持 | S2~S4 | 本次完成 |
| S6 | 一键验收脚本 + 性能代理 + SHA256 + 恢复演练 | S5 | 本次完成 |
| S7 | 更新路线图/状态/风险/完整实施报告 | S6 | 本次完成 |

## 3. 修改范围

**新增**：
- `src/dfauto/controller/fast.py`、`src/dfauto/controller/legacy.py`
- `tests/test_fast_controller.py`、`tests/test_legacy_controller.py`、
  `tests/test_controller_contract.py`、`tests/test_adapter_compat.py`
- `tools/stage1_accept.py`、`tools/stage1_perf.py`
- 治理文档：`docs/AGENT_OPERATING_PROTOCOL.md`、`docs/tasks/PHASE_1_PLAN.md`、
  `docs/tasks/PHASE_1_PROGRESS.md`、`docs/decisions/ADR-000*.md`、
  `docs/PROJECT_STATE.json`、`docs/RISK_REGISTER.md`
- 阶段证据：`docs/audit/stage1_logs/*`

**修改**：
- `src/dfauto/controller/{__init__,bus,fake}.py`（导出/只读状态/测试响应器）
- `src/dfauto/fastio.py`（L0 委托 Controller，公共签名不变）
- `src/dfauto/uinav.py`（AgentIO 增加协议方法）
- `tests/test_fake_controller.py`（导出边界随阶段 1 更新）
- `DFAuto_ROADMAP.md`、`DSH_WORK_RULES.md`、`README_开发日志.txt`（索引/进度）

**禁止**（阶段 1）：
- 改 `flows/gui/planner/session/automation/safety/anchors/ui_map` 等业务模块；
- 改 `tools/live_agent.py`、Agent 命令集合、JSONL 总线协议；
- 改 `config/config.yaml`（尤其 `dry_run`）、`data/ui_network.json`、业务坐标/阈值；
- 启动游戏/任何游戏内真实操作/真实资产操作/真实 Agent 输入命令；
- 阶段 1.5 总线协议优化、阶段 2 Perception 改造。

## 4. 验收标准（审计 §9 阶段 1 + 本次补充）

1. 现有 tools 与 legacy GUI 仍可运行（A/B 类：导入 smoke、py_compile、`live_cli --help`；真实运行标 BLOCKED 人工验证）；
2. `src` 无 `from live_cli` / `import live_cli` 反向依赖，`sys.path` 不注入 `tools`；
3. 截图/点击延迟不劣于改造前基线（离线代理：命令序列不变、Python 侧开销 ≤2ms；真实延迟 BLOCKED）；
4. `Controller.health()` 能报告 Agent 存活状态（离线模拟 + 真实环境**只读**检查）；
5. M1 119 断言全部通过（70 旧 + 22 bus + 27 fake；fake 导出边界随阶段更新且断言数不减）；
6. 新增测试全部通过；关键接口具备 Fake/离线测试能力；旧接口兼容有测试证据；
7. 修改前后重要文件有 SHA256 记录；完成单文件恢复演练；
8. 不得删除/弱化测试。

## 5. 风险与应对（详见 `docs/RISK_REGISTER.md`）

| 风险 | 应对 |
|---|---|
| fastio 重构改变时序/签名 | 委托而非重写；签名快照断言；命令序列测试；M1+旧回归全跑 |
| 旧 GUI/flows 依赖 Session 细节 | LegacySessionController 只包装不改 Session；GUI/flows 零修改（哈希验证） |
| health() 在无 Agent/无游戏时误报 | 只读检查 + 三态字段（agent_alive/window_ok/ok）+ 离线模拟测试 |
| 真实 Agent/GUI 验证不可安全执行 | 标 BLOCKED，提供人工验证步骤，绝不伪称通过 |
| 测试被弱化 | 断言数下限写进验收脚本，低于下限即 FAIL |
| 文档重复/失真 | 每份文件唯一职责；状态只在 PROJECT_STATE/进度表中维护 |

## 6. 回滚方案

1. 代码：删除 `controller/fast.py`、`controller/legacy.py` 与 4 个新测试；
   从 `_backups/stage1_pre_20261115_160609/` 恢复 `fastio.py`、`uinav.py`、
   `controller/{__init__,bus,fake}.py`、`tests/test_fake_controller.py`（SHA256 校验）；
2. 文档：删除本阶段新增文档；`DFAuto_ROADMAP.md`/`DSH_WORK_RULES.md`/`README` 从备份恢复；
3. 验收：重跑 `python tools/stage1_accept.py`（回滚后应恢复为 M1 状态验收，70+49 断言通过）；
4. 兜底：阶段 0 快照 `_backups/stage0_20261115_144119/DFAuto_stage0_snapshot.zip`。

## 7. 测试计划

- 13 个脚本：7 旧回归（70）+ 2 M1（49）+ 4 新（86）= **205 断言**；
- 一次性验收命令：`python tools/stage1_accept.py`（含依赖边界/图结构/编译/CLI/哈希/性能）；
- C 类（真实 Agent status/screen_cap）与 D 类（legacy GUI 实跑、游戏内验证）：BLOCKED，人工步骤见实施报告。
