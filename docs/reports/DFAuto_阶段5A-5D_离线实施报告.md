# DFAuto 阶段 5A–5D 离线实施报告（附 5E 离线准备）

> 日期：2026-11-15；范围：用户授权“5A+5B+5C+5D 一并分步离线完整实现”，5E 仅代码审计/
> 改造方案设计/离线测试准备（真实入口切换、旧链路封锁、GUI 接管**未执行**）。
> 安全边界：未启动游戏/Agent、未发送真实键鼠、未执行真实买卖/制造/兑换/领取、
> 未执行 `perf_bench.py`、未改 `config.yaml`/UI Network/ROI/模板/Agent 协议。
> 结论图例：**PASS** 有证据；**FAIL** 已验证不符合；**BLOCKED** 权限/条件不足；
> **UNKNOWN** 证据不足。**离线测试通过 ≠ 实机验证。**

## 1. 结论摘要

| 项 | 结果 |
|---|---|
| 5A 任务模型/状态机/事件日志/串行队列/Executor/Adapter/Plan→Task | **PASS（离线实现+测试）** |
| 5B JSONL WAL+快照+恢复/提交 hooks/幂等/UNKNOWN_HOLD/预算预留 | **PASS（离线实现+测试；fake backend）** |
| 5C Watchdog/停止/dump/OFF-OBSERVE-ENFORCE 模式/人工解锁 | **PASS（离线实现+测试；fake probe）** |
| 5D Reconciler（6 状态、不可读≠一致、日报、人工队列） | **PASS（离线算法/Fake 证据）** |
| 5E 代码审计/改造方案/令牌与注册表离线测试准备 | **PASS（未接线）** |
| 阶段 4 回归 | **PASS（`stage4_accept.py` 63/63、549 断言）** |
| 真实 Agent/GUI/真实提交/真实对账/真实 kill 恢复 | **BLOCKED** |
| 旧链路封锁/GUI 接管/生产真实提交 | **未实施（5E 待人工授权）** |
| 真实资产读取器（余额/交易记录/库存/材料） | **BLOCKED/UNKNOWN** |
| Windows fsync/文件锁掉电语义、watchdog 阈值真实性 | **UNKNOWN（未实测）** |

## 2. 实际实现

### 5A（新增 `src/dfauto/supervisor/`）

- `models.py`：Run/Task/Operation；TaskState/OperationState/RunState；合法迁移校验器
  （非法迁移抛 `InvalidTransition`，队列/执行器记录拒绝事件）。
- `events.py`/`journal.py`：统一 Event（schema_version/event_id/seq/timestamp/run_id/
  task_id/operation_id/event_type/module/prev+current state/result/reason_code/reason_text/
  mode/submitted/duration_ms/evidence_refs/payload）；基础 JSONL 追加与回放。
  **明确不是 5B 的 fsync/WAL/崩溃恢复**。
- `queue.py`：串行、优先级+FIFO、去重（task_id/dedupe_key）、依赖、循环依赖拒绝、容量、
  互斥资源、取消/暂停/恢复、RUNNING 不可取消、队列不变量 `validate()`。
- `converter.py`：Plan→Task 无损（数量/材料/耗时/收益/评分/完整 option 快照/预算/优先级/
  dedupe），`plan_fingerprint` 稳定。
- `adapter.py`：唯一 L5→L3 入口；只调用 `services.*.run()`；不触 Controller/GameSession/
  GameFlows/SellFlow/键鼠；不支持类型显式返回 unsupported。
- `executor.py`：串行执行、状态传播（ok/dry_run→DONE，blocked→BLOCKED，unknown→UNKNOWN_HOLD，
  failed→FAILED）、异常处理、dry-run 零提交；运行时若 adapter 报告 submitted=True 则
  `REAL_SUBMIT_BLOCKED` + UNKNOWN_HOLD（allow_real=False）；`allow_real=True` 仅测试构造。
- `runtime.py`：`SupervisorRun.create_dry_run` 强制 dry_run，不读取生产 `automation.dry_run`。

### 5B（`checkpoint.py`/`hooks.py` + services 可选 hooks）

- `JournalWAL`：append-only JSONL；每行 `event/crc32/prev_hash`；可选 **fsync（默认开）**；
  末尾半行/CRC 错→截断修复并记录；中段损坏→`CorruptionError`（不猜测修复）；
  快照原子写（temp+replace+checksum）；单实例锁（基础；陈旧锁人工处理）。
- `CheckpointStore`：Task/Operation 账本、幂等键、operation 状态、预算预留/提交/释放、
  `recover()` 回放快照+WAL 并给出恢复决策；`INTENT` 未提交→ABORTED 可安全重试；
  `SUBMITTING/SUBMITTED/UNKNOWN`→`UNKNOWN_HOLD` + `needs_human=True`，**禁止自动重放**。
- `CheckpointSubmitHooks`：`before_submit` 先持久化 SUBMITTING（失败→BLOCKED，不提交）；
  `after_submit`/`after_verify` 持久化结果；同 operation 离开 INTENT 后禁止再次提交。
- `services/base.py` 最小变更：`SubmitGate/ServiceContext` 可选 `hooks`（默认 None，
  阶段 4 行为不变；真实提交路径前后调用 hooks）；dry-run 不调用。
- 崩溃测试：子进程 `os._exit(17)` 注入 3 个点（before/after SUBMITTING、after SUBMITTED），
  恢复后 before_submitting→ABORTED/requeue；after_*→UNKNOWN_HOLD/需人工；adapter 调用数保持 1
  （不自动重放）。

### 5C（`modes.py`/`watchdog.py`）

- 模式：默认 OFF；启动只降不升；非正常停止/未解锁→OBSERVE；升级 ENFORCE 需 operator+confirm+
  前置条件；故障降级；`real_submit_allowed` 需 ENFORCE+未锁定+real_enabled；持久化 JSON。
- Watchdog：心跳/任务超时/提交标记超时/verify 超时/连续失败/重复 UNKNOWN/未知页面/Agent 失联/
  窗口丢失/journal 停滞/磁盘/Safety/人工急停；分 SAFETY_CRITICAL/HUMAN_REQUIRED；
  触发即停止后续（不自动换路/重试）；`StopController` 记录事件并 dump。
- `EvidenceDumper`：summary JSON + events tail（离线、不截图/不触游戏）；可选监控线程
  （修过 Thread `_stop` 命名遮蔽问题）。

### 5D（`reconciler.py`）

- 状态：CONSISTENT/MISMATCH/DATA_MISSING/DATA_UNREADABLE/DATA_SOURCE_UNRELIABLE/UNKNOWN；
  **后四类永不算一致**；容差 exact/absolute/percent/unavailable。
- operation 对账（证据 ok/not_executed/mismatch/缺失）；资产对账（FakeEvidenceSource/
  固定观测）；`UnavailableEvidenceSource` 显式 DATA_MISSING（真实 reader BLOCKED）。
- `DailyReconciler`：JSON+MD 日报；MISMATCH→`RECON_MISMATCH`+`MANUAL_REVIEW_OPENED` 事件。
- `expected_from_operations`：从检查点 operation 账本推导可审计预期（真实资产读取未实现）。

### 5E（离线准备，未接线）

- `legacy_guard.py`：`SubmitAuthority` 令牌（ENFORCE+real_enabled 才签发；绑定 operation/
  business/action；单次/TTL；OFF/OBSERVE/降级/复用/过期/作用域→`BypassBlocked`）；
  `SubmitSiteRegistry` 登记 16 个真实提交点（src 9/工具 3/总线 4，全部 wired=False）。
- **未修改** `flows/sellflow/tools/live_agent/live_drive/live_cli/gui/automation/config`；
  旧生产文件 0 引用 supervisor/legacy_guard/require_submit_token；未做 GUI 接管/旧链路封锁。
- 方案：`docs/tasks/PHASE_5E_INTEGRATION_PLAN.md` + ADR-0021；人工门槛见该文档 §6。

## 3. 测试与证据

| 测试 | 结果 |
|---|---|
| `tests/test_supervisor_core.py` | 54 断言 PASS（模型/状态机/事件/日志/转换/队列） |
| `tests/test_supervisor_executor.py` | 26 断言 PASS（adapter/executor/runtime dry-run、零提交、串行） |
| `tests/test_supervisor_checkpoint.py` | 34 断言 PASS（WAL/修复/锁/快照/恢复/hooks/幂等/预算/3 崩溃子进程） |
| `tests/test_supervisor_watchdog_modes.py` | 37 断言 PASS（watchdog/dump/模式/解锁） |
| `tests/test_supervisor_reconciler.py` | 26 断言 PASS（6 状态/容差/日报/人工队列） |
| `tests/test_supervisor_legacy_guard.py` | 26 断言 PASS（令牌/注册表/未接线边界） |
| 新增合计 | **203 断言 PASS**（含 test_services_gate 新增 hooks 覆盖 7 断言，保持阶段4覆盖率 100%） |
| 阶段 4 全量回归 | `stage4_accept.py` **63/63、549 断言 PASS**（hooks=None 行为不变；base.py 覆盖率 100% 保持） |
| 一键验收 | `python tools/stage5_accept.py` → **102/102 checks PASS，752 断言**（`stage5a_logs/accept_result.json`） |
| 崩溃恢复 | 子进程 kill 注入 3 点；恢复决策/不重复提交证据见 `stage5a_logs` |
| 验收结论 | **PASS 102/102 checks；新增 203 + 阶段4 549 = 752 断言** |
| SHA256/回滚演练 | `stage5a_logs/sha256_manifest_{before,after}.txt`、`restore_drill.log` |

## 4. PASS / FAIL / BLOCKED / UNKNOWN

**PASS（离线实现且有证据）**

- 5A 全部交付；5B WAL/快照/恢复/hooks/幂等/UNKNOWN_HOLD；5C watchdog/模式/dump；
  5D 对账算法/不可读语义/日报；5E 令牌/注册表离线准备与未接线边界。
- 阶段 4 完整回归 63/63、549 断言保持。
- 运行时强制 dry_run、allow_real=False；adapter 报告真实提交会被阻断。
- 静态边界：supervisor 不导入 L0/legacy/tools；仅 adapter 导入 services；旧生产文件未接线 5E。

**FAIL（当前范围外/未实现）**

- 生产链仍走旧 GUI/automation 直连，未接 Supervisor；旧入口真实提交未被封锁（5E 未实施）。
- 真实资产读取器（余额/交易记录/库存/材料）不存在；5D 真实资产对账不可用。
- 真实提交/Safety 统一账本/GUI 接管未实现（5E 门槛）。

**BLOCKED（权限/条件不足）**

- 真实 Agent/GUI 运行、真实 kill 恢复、真实提交验证、真实对账 0 差异、真实旧入口拦截验证。
- B1/B2/B4/B5 实机项；真实交易验证；`perf_bench` 真实性能。

**UNKNOWN（证据不足）**

- Windows fsync/文件锁在掉电/杀进程场景的实际语义；陈旧锁处理；快照/目录原子性边界。
- Watchdog 阈值真实取值（当前为保守未实测假设）。
- 上架数量语义/余额 M 精度/交易记录结构/库存精度（规划审计结论保持）。
- 真实运行时真实提交次数/是否存在重复提交（离线 fake 不能证明实机）。

## 5. 修改文件

**新增**：`src/dfauto/supervisor/`（15 个模块）、`tests/test_supervisor_*.py`（6 个）、
`tests/supervisor_crash_runner.py`、`tools/stage5_accept.py`、`tools/stage5_accept_5a.py`、
`docs/audit/DFAuto_阶段5A-5D_离线实施报告.md`、`docs/tasks/PHASE_5E_INTEGRATION_PLAN.md`、
ADR-0020/0021、`docs/audit/stage5a_logs/`。

**修改**：`src/dfauto/services/base.py`（仅可选 hooks，默认 None；ADR-0020）、
`tests/test_services_gate.py`（新增 hooks 覆盖测试，保持阶段4 base.py 覆盖率 100%，不降低旧断言）、
`docs/tasks/PHASE_5_PLAN.md`（仅追加实际进度）、`docs/tasks/PHASE_5_PROGRESS.md`、
`docs/PROJECT_STATE.json`、`DFAuto_ROADMAP.md`、`docs/RISK_REGISTER.md`、`README.md`。

**未修改**：`services/` 其他文件、`flows.py`、`sellflow.py`、`automation.py`、`gui.py`、
`session.py`、`uinav.py`、`perception.py`、`config/config.yaml`、`data/`、Agent 协议、
UI Network/ROI/坐标/模板；证据见 `stage5a_logs` 哈希对比。

## 6. 风险与回滚

新增风险：R-51 services/base hooks 变更回归、R-52 测试用 allow_real 误入生产、
R-53 WAL fsync/锁语义未实测、R-54 watchdog 阈值误触发、R-55 5E 未接线旧链路仍可绕过、
R-56 对账不可读被误读（已用状态机防）。详见 `docs/RISK_REGISTER.md` §9。

回滚：实施前备份 `_backups/stage5a_pre_20261115_210534/`；删除 `src/dfauto/supervisor/`、
新增 tests/tools、恢复 `services/base.py`（备份）即可回阶段 4；hooks 默认 None 保证未删代码时
阶段 4 行为不变；阶段 4 验收可重复证明。

## 7. 进入 5B 之前需要人工决定（下一步）

> 注：5B–5D 已按本次授权实现；以下为进入 5E/真实环境前需要人工决定的事项。

1. 是否批准 5E 设计（E1–E7 顺序、GUI 接管方式、工具/总线策略、SafetyLedger）；
2. 是否立即将 `config.automation.dry_run` 置为 true（当前 false；本阶段未改）；
3. 实机验证（B1/B2、真实 kill/恢复、真实对账）的授权与责任人；
4. 是否接受“离线证明 ≠ 实机证明”，真实“不重复提交”仍需游戏侧证据；
5. WAL fsync/文件锁在目标机器上的实测/是否引入第三方向测试；
6. watchdog 阈值实机只读校准；
7. 资产读取器补齐优先级（交易记录页无真实帧、`market.*` ROI 未校准）；
8. 证据保留策略（`_shots` 约 1.2GB）与日志轮转参数确认。
