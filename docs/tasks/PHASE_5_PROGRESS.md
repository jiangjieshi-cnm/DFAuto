# 阶段 5 规划进度记录：监督层（L5）

> 状态：**5A–5E 离线实施完成并验收**；真实执行（游戏/GUI/总线/交易/ENFORCE）待独立实机授权。
> 历史：本文件前 9 节记录 5A–5D 规划/实施；第 10 节记录 2026-11-15 阶段 5E 离线实施。
> 权威计划：`docs/tasks/PHASE_5_PLAN.md`；最终报告：`docs/audit/DFAuto_阶段5_规划与架构审计报告.md`。

## 1. 工作日志

| 步骤 | 内容 | 结果 |
|---|---|---|
| 1 | 复读阶段 4 文档/ADR/风险/状态/路线图、审计 §7–§9 | 完成 |
| 2 | 只读清点：src/tools/tests/config/data、docs、日志/证据 | 完成 |
| 3 | 审计旧入口与生产调用链（flows/sellflow/tools/live_agent/bus） | 完成（0 生产调用 services） |
| 4 | 审计持久化/队列/看门狗/Safety/日志/planner 基础 | 完成（全部从零/部分缺陷） |
| 5 | 审计对账数据源与感知/UI Network 能力 | 完成（4/5 对象无 reader） |
| 6 | 设计 L5 架构、模块边界、数据模型、状态机、恢复、测试矩阵 | 完成（见 PLAN） |
| 7 | 写 5A–5E 实施计划、验收分级、风险、回滚、人工决策项 | 完成 |
| 8 | 写 ADR-0014~0019、风险登记、路线图/状态/README 更新 | 完成 |
| 9 | 验证未改动代码/配置/数据（哈希对比）+ 文档备份 | 完成（见 §5） |

## 2. 已确认的事实（供实施继承）

1. **生产链未接服务层**：GUI→AutomationRunner→GameSession→GameFlows；`src` 生产模块 0 处
   import `services`/`SubmitGate`；`services/compat.py` 构造器无调用者 → 阶段 5 首先是“接线”。
2. **Safety 名存实亡**：`automation.py:41` 保存 `self.safety` 后不再使用；停止靠 `_stop`、
   热键、`GameSession.stopped` 三套独立标志；预算/次数不持久化。
3. **连续失败自停失效**：`automation.py:235` 每趟清零 `_fail_count`，单任务可持续重试。
4. **无任务/操作身份与幂等**：无 task_id/operation_id；重启从 `plan.slots` 重建任务；
   `data/edge_stats.jsonl` 0 字节且无写入者。
5. **无结构化事件日志**：无 logging handler；GUI 文本日志不落盘；`flows.dump` 只有失败现场。
6. **旧提交入口**：src 内 9 个 + 工具直连 3 个 + `live_agent` 总线任意键鼠通道；均绕过
   SubmitGate；当前 config `automation.dry_run=false`（建议人工改 true，未执行）。
7. **对账**：上架 payload/买料清单等预期值存在；余额、交易记录、库存、材料无 reader；
   上架数量语义实测不可靠；`market.*` 9/33 ROI 未校准；交易记录页 0 真实帧。
8. **可复用**：`ServiceResult` 5 态、`Controller.health()`、`Perception`、UI Network 节点/边、
   `_shots` 证据、`sellflow.FormFields`、`plan.json buy_list`、`live_bus` JSONL 前例。

## 3. 已确定的设计决策（待人工审查）

| # | 决策 | ADR |
|---|---|---|
| D1 | L5 只经端口调用 L3 Services / 只读健康与感知；不直接 L0；单一任务状态源 | ADR-0014 |
| D2 | JSONL WAL（唯一事实源）+ 周期快照；fsync/CRC/hash chain/末尾修复/单写者锁/版本化 | ADR-0015 |
| D3 | 提交写前意图（INTENT→SUBMITTING）；UNKNOWN 禁止自动重放；对账后才可新 operation | ADR-0016 |
| D4 | 旧入口分阶段治理 + 提交令牌守卫 + 提交点注册表静态检查；OFF 也不放行真实提交 | ADR-0017 |
| D5 | OFF/OBSERVE/ENFORCE 三模式；默认 off；启动只降不升；故障自动降级且禁止真实提交 | ADR-0018 |
| D6 | 统一持久化 SafetyLedger：提交底层记账、reservation、跨重启不重置、单一权威 | ADR-0019 |

## 4. 尚未解决 / 需人工决策

见 PHASE_5_PLAN §12（授权顺序、存储选型、默认模式、旧入口最终策略、是否立即改 dry_run、
对账范围/容差、5B 是否允许可选 hooks、证据保留、守卫强制方式、实机验证时机）。

## 5. 未修改代码/配置/数据的验证

- 基线：`docs/audit/stage5_planning/baseline_hashes.json`
  - 对 `docs/audit/stage4_logs/sha256_manifest_after.txt` 中 `src/ tools/ tests/ config/ data/`
    的 0 changed / 0 added / 0 removed。
- 文档备份：`_backups/stage5_planning_pre_20261115_204158/`
  （PROJECT_STATE.json、ROADMAP、RISK_REGISTER、README 修改前副本）。
- 新增文档 hash：`docs/audit/stage5_planning/planning_manifest.txt`。
- 未运行任何测试/脚本/游戏/Agent；未执行 `tools/perf_bench.py`；未写 Agent 总线。

## 6. BLOCKED / UNKNOWN（规划阶段结论）

- **BLOCKED**：真实 Agent/GUI、真实 kill 恢复、真实自停、真实对账/标定（B1/B2/B4/B5）、
  真实“不重复提交”证据、真实旧入口拦截验证。
- **UNKNOWN**：上架数量语义、余额精度、交易记录结构/解析、库存精度、Windows fsync/文件锁
  实际语义、watchdog 阈值、旧工具真实使用历史、Agent 当前存活、总线外部写入检测能力。
- 保留阶段 3 遗留结论：每条边 ≥3 真实帧 NOT MET（6/48），不修改。

## 7. 下一步（等待人工）

1. 人工审查 PHASE_5_PLAN + ADR-0014~0019 + 最终报告。
2. 对 §4 决策项逐项确认；批准后方可开始 5A（且实施前另立授权）。
3. 在批准实施前，不做任何代码/配置改动；不启动阶段 5A/6。


---

## 8. 5A–5D 离线实施记录（2026-11-15，追加）

### 8.1 实施结果

| 子阶段 | 内容 | 状态 |
|---|---|---|
| 5A | 模型/状态机/事件日志/串行队列/Executor/ServiceAdapter/Plan→Task/dry-run 运行时 | **离线实现+测试 PASS** |
| 5B | JSONL WAL+CRC+hash chain+fsync+快照+恢复、提交 hooks、幂等、UNKNOWN_HOLD、预算预留 | **离线实现+测试 PASS**（fake backend） |
| 5C | Watchdog/停止/dump、OFF/OBSERVE/ENFORCE、只降不升、人工解锁 | **离线实现+测试 PASS**（fake probe） |
| 5D | Reconciler 6 状态/容差/不可读语义/日报/人工队列 | **离线实现+测试 PASS**（Fake 证据） |
| 5E | 代码审计/改造方案/令牌+注册表离线测试准备 | **准备完成，未接线** |

### 8.2 证据

- 新增测试 6 脚本、203 断言；阶段 4 回归 `stage4_accept.py` 63/63、549 断言。
- 一键验收：`python tools/stage5_accept.py` → `docs/audit/stage5a_logs/accept_result.json`。
- 崩溃恢复：子进程 kill 3 点；`before_submitting→ABORTED/requeue`，
  `after_submitting/after_submitted→UNKNOWN_HOLD`（不自动重放）。
- 报告：`docs/audit/DFAuto_阶段5A-5D_离线实施报告.md`。

### 8.3 未实现/未验证（保持）

- 生产链未接 Supervisor；旧入口真实提交未封锁；GUI 未接管（**5E 未实施，待独立授权**）。
- 真实 Agent/GUI/真实提交/真实 kill 恢复/真实资产对账/真实旧入口拦截：**BLOCKED**。
- Windows fsync/文件锁掉电语义、watchdog 阈值、上架数量语义、余额精度、交易记录结构、
  库存精度：**UNKNOWN**（不伪造）。
- 资产读取器（余额/交易记录/库存/材料）不存在；5D 真实资产对账不可用（BLOCKED）。

### 8.4 修改边界

- 仅新增 supervisor/测试/验收工具/文档；修改 `services/base.py`（可选 hooks，默认 None，
  ADR-0020）与文档/状态；未改 config/旧入口/GUI/数据/网络/Agent 协议。

### 8.5 下一步（待人工）

1. 审查 5A–5D 报告与 5E 集成方案；批准后才可实施 5E（真实入口切换/旧链路封锁/GUI 接管）。
2. 是否将 `automation.dry_run` 改为 true（当前 false，未改）。
3. 实机验证（B1/B2、真实恢复/对账）授权与责任人。
4. 5E 实施后仍需独立实机验收；离线测试不等于实机通过。


## 9. 5A–5D 最终离线验收（2026-11-15）

- 命令：`python tools/stage5_accept.py`
- 结果：**PASS 102/102 checks；新增测试 203 断言 + 阶段4 回归 549 断言 = 752**。
- 阶段4 回归：`stage4_accept.py` 63/63；`services/base.py` 行覆盖 100%（新增 hooks 测试补齐，
  未降低旧标准）；其他 services 文件/旧实现/config/数据未变。
- 崩溃恢复：子进程 `os._exit(17)` 3 个注入点；before_submitting→ABORTED/requeue；
  after_submitting/after_submitted→UNKNOWN_HOLD（不自动重放）。
- 证据：`docs/audit/stage5a_logs/accept_result.json`、`tests.log`、`sha256_manifest_*.txt`、
  `restore_drill.log`、`regression_stage4.log`。
- 5E：仅离线准备（未接线）；真实 Agent/GUI/真实提交/真实对账仍 BLOCKED。


---

## 10. 阶段 5E 离线实施完成（2026-11-15）

### 10.1 结果

| 子阶段 | 内容 | 状态 |
|---|---|---|
| E0 | 备份/300 文件基线/config dry_run=true 验证/回滚方案 | PASS |
| E3 | 唯一 `submit_guard.py`；16 提交点全部 wired；令牌绑定/单次/TTL/模式降级拒绝 | PASS |
| E4 | 工具真实提交默认拒绝，无 CLI 旁路 | PASS |
| E5 | Agent 总线动作默认拒绝，只读白名单 | PASS |
| E6 | 统一 `SafetyLedger`：预算/次数/权限/预留/结算/UNKNOWN_HOLD/重启 | PASS |
| E1/E2 | `SupervisorRuntime` 唯一执行入口；GUI F9 接管；旧 runner 退出 F9 | PASS |
| E7 | GUI 模式/锁定/UNKNOWN_HOLD/证据展示；默认 OFF；解锁需确认 | PASS |
| 回归 | 阶段3 48/48、阶段4 66/66、5A–5D 102/102 | PASS |

### 10.2 关键安全事实

- `config/config.yaml` 的 `automation.dry_run: true`；`real_enabled` 恒 False；未打开真实 ENFORCE。
- GUI F9 仅 dry-run；工具/总线真实动作默认拒绝；旧提交点守卫先于点击。
- 未启动游戏、未发真实总线命令、未真实键鼠/交易、未执行 perf_bench。

### 10.3 新增测试

- `tests/test_stage5e_submit_guard.py` 93 断言
- `tests/test_stage5e_safety_ledger.py` 30 断言
- `tests/test_stage5e_runtime_gui.py` 27 断言
- 合计 150 断言 + 5A–5D 752 回归断言。

### 10.4 证据

- `docs/audit/DFAuto_阶段5E_完整实施报告.md`
- `docs/audit/stage5e_logs/accept_result.json`
- `docs/audit/stage5e_logs/submit_site_wiring.md`、`permission_matrix.md`、`rollback_drill.md`、`old_new_chain_comparison.md`
- ADR-0022
- `tools/stage5e_accept.py`

### 10.5 未完成

- BLOCKED：真实游戏/GUI 实机、真实 Agent 总线、真实 kill 恢复、真实资产对账、真实买卖/制造/兑换/领取/上架、真实 ENFORCE。
- UNKNOWN：watchdog 真实阈值、fsync 掉电语义、真实资产读取口径。
- 阶段 6 未开始。
