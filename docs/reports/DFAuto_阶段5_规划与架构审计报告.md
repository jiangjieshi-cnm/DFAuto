# DFAuto 阶段 5 规划与架构审计报告

> 日期：2026-11-15；范围：监督层（L5）规划与架构审计（**未实施**）。
> 依据：`DFAuto_ROADMAP.md` 阶段 5、审计报告 §9 阶段 5、阶段 4 交付/ADR-0012/0013、人工授权
> （仅审计/规划/文档，不实施代码）。
> 安全边界：未启动游戏、未启动真实 Agent、未发送键鼠、未执行真实买卖/制造/兑换/领取、
> 未执行 `tools/perf_bench.py`、未修改 `src/tools/tests/config/data`。
> 结论图例：**PASS** 有实际证据；**FAIL** 已证实不符合；**BLOCKED** 权限/条件不足；
> **UNKNOWN** 证据不足、不猜测。**设计方案不等于已实现。**

## 1. 规划完成情况（PASS）

- 已完成：阶段 4 遗留复读；旧入口/生产调用链审计；持久化/队列/看门狗/Safety/日志基础审计；
  对账数据源与感知/UI Network 能力审计；L5 架构、数据模型、状态机、崩溃恢复、测试矩阵、
  5A–5E 实施计划、验收分级、风险、回滚、人工决策项。
- 交付：`docs/tasks/PHASE_5_PLAN.md`、`PHASE_5_PROGRESS.md`、ADR-0014~0019、本报告、
  `docs/audit/stage5_planning/`；更新 RISK/ROADMAP/PROJECT_STATE/README（仅文档）。
- **未写任何监督层代码**；`src/dfauto/supervisor/` 不存在。

## 2. 当前架构审计发现（摘要）

**PASS（事实）**
- 生产链为 GUI→AutomationRunner→GameSession→GameFlows；**完全未经过阶段 4 services/SubmitGate**；
  `src` 生产模块 0 处 import services（grep 证据）。
- 旧真实提交面：src 内 9 个（flows 7 + sellflow 2）+ 工具直连 3 个 + 总线任意键鼠通道
  （`live_agent/live_drive/live_cli/screen_click`）；提交点清单见 PHASE_5_PLAN §6.1。
- 无 task_id/operation_id/幂等；无任务/操作持久化；`data/edge_stats.jsonl` 0 字节；
  重启从 `plan.slots` 重建任务；`_shots` 约 2671 文件≈1.2GB 无轮转。
- 现有 `Plan/CraftOption/MaterialNeed`、`ServiceResult` 5 态、`Controller.health()`、
  `Perception`/UI Network、`sellflow.FormFields`、`plan.json` 可作为阶段 5 基础。

**FAIL（当前实现不满足阶段 5 要求）**
- 服务层无生产调用者；Safety 保存后未使用（`automation.py:41`），无持久化；
- 连续失败自停失效（`automation.py:235` 每趟清零）；
- 无 Checkpoint/事件日志/任务 ID/UNKNOWN 保护/对账 reader；
- config `automation.dry_run: false`（当前处于实跑，建议人工改 true——**未执行**）。

**BLOCKED / UNKNOWN**
- 真实 Agent/GUI/kill 恢复/真实对账/标定 → BLOCKED；
- 上架数量语义、余额精度、交易记录结构、库存精度、fsync/锁语义、watchdog 阈值 → UNKNOWN。

## 3. 推荐架构（PASS：设计）

L5 `src/dfauto/supervisor/`（规划）：`models/events/journal/store/queue/executor/adapter/hooks/
watchdog/reconciler/safety_ledger/modes/ports/runtime_adapters`。L5 **不直接调用 L0 Controller**、
不调用 legacy，只经 `ServiceAdapter→L3 Services`；只读健康/感知经端口注入；单一任务状态源为
journal；唯一 Safety 为 `SafetyLedger`。依赖/导入边界用静态测试强制（ADR-0014）。

## 4. 任务状态机（PASS：设计）

Task：`PENDING→QUEUED→READY→RUNNING→(DONE/FAILED/BLOCKED/CANCELLED/UNKNOWN_HOLD/PAUSED)`。
Operation：`INTENT→SUBMITTING→SUBMITTED→(VERIFIED_OK/VERIFIED_FAILED/UNKNOWN)`，
`INTENT` 后未写 SUBMITTING 可 `ABORTED`（证明未提交）；UNKNOWN 只能经对账/人工结案为
`VERIFIED_OK` 或 `NOT_EXECUTED_RESOLVED`（新 operation 才可重试）。所有迁移先写 journal。
详见 PHASE_5_PLAN §4.2/§4.3。

## 5. 重复提交防护（PASS：设计；实机验证 BLOCKED）

- 稳定身份：run/task/operation（ULID）+ `idempotency_key`；
- 写前意图：INTENT(fsync)→reservation(fsync)→SUBMITTING(fsync)→单次 submit→结果/验证(fsync)；
- **SUBMITTING 后一律 UNKNOWN_HOLD，禁止自动重放**；只允许只读 re-verify/对账；
- 证明未执行 + 人工批准 → 新 operation_id；同 operation_id 二次提交被状态机/UNIQUE 拒绝；
- 事务边界如实说明：本地 journal 与游戏服务器无原子事务，系统只保证“无记录不提交、未确认不重复”，
  不承诺一定成功（ADR-0016）。
- 离线可用 fake submit 调用次数=1 验证；**真实“不重复提交”证据仍 BLOCKED**。

## 6. Checkpoint 恢复机制（PASS：设计）

JSONL WAL（唯一事实源）+ 周期快照；关键事件 fsync；CRC+hash chain；末尾半行截断备份、中段损坏
拒绝自动恢复（RECOVERY_HOLD）；快照原子替换；单写者文件锁；schema 版本迁移；恢复后重新校验
Safety/mode/budget，非正常停止强制 hold。三个崩溃场景（提交前/提交中/提交成功未持久化）与
恢复流程见 PHASE_5_PLAN §4.3；8 个持久化问题在 ADR-0015 回答。

## 7. Watchdog 停止机制（PASS：设计；阈值 UNKNOWN）

监控：心跳/任务超时/提交超时/verify 超时/连续失败/重复 UNKNOWN/Agent 失联/窗口丢失/感知异常/
journal 延迟/磁盘/Safety/人工急停。分类：SAFETY_CRITICAL / HUMAN_REQUIRED / RECOVERABLE；
触发后**停止后续操作、不自动换路/重试**；dump 证据；RUN 停止状态；人工 unlock 后恢复。
阈值默认保守且标注“未实测”（PHASE_5_PLAN §5.3），实施后需实机只读校准。

## 8. Reconciler 对账方案（PASS：设计；真实数据 BLOCKED）

两层：operation 对账（UNKNOWN 收口）+ 资产对账（上架/余额/交易记录/库存/材料）。
状态：CONSISTENT/MISMATCH/DATA_MISSING/DATA_UNREADABLE/DATA_SOURCE_UNRELIABLE/UNKNOWN；
**后四类不得当一致**。数据源现状：上架 payload/买料清单等预期值 PASS；余额/交易记录/库存/材料
无 reader → BLOCKED；上架数量语义不可靠 → UNKNOWN；交易记录页 0 真实帧、`market.*` 9/33 ROI
未校准。5D 先实现框架 + FakeEvidenceSource + 离线 fixture；真实读取器需人工采帧/标定（B4/B5），
在此之前不得声称资产对账已实现。“每日 0 差异”目标保留，实机验收 R4 仍 BLOCKED。

## 9. 旧入口治理方案（PASS：设计；实施未授权）

- 不删除旧实现（ADR-0013）；旧业务方法降级为 compat 原语；生产唯一入口 = L3 Services。
- 分阶段：G0 冻结（规划）→G1 接线（5A/5B）→G2 ENFORCE 不启动旧 runner（5C）→
  G3 在旧提交点加 `require_submit_token` 守卫（5E）→G4 deprecated/退役评估（阶段 6 前）。
- 5E 工具直连提交默认拒绝；总线通道生产禁用/监控；`legacy_real_allowed=false`。
- 防复发：`SubmitSiteRegistry` + 静态扫描 + 导入边界测试 + 评审清单；未注册提交点即验收失败。

## 10. 阶段 5 子阶段划分（PASS：计划）

| 子阶段 | 内容 | 真实操作 |
|---|---|---|
| 5A | 统一任务模型/状态机/事件日志/串行队列（dry-run 优先） | 无 |
| 5B | Checkpoint/JSONL、提交 hooks、幂等、UNKNOWN 恢复 | 无 |
| 5C | Watchdog、停止/dump、OFF/OBSERVE/ENFORCE、解锁 | 无（健康只读/fake） |
| 5D | Reconciler（operation + 资产框架，真实读数另立） | 无 |
| 5E | 旧入口守卫、Safety 统一记账、GUI/自动化集成、最终验收 | 无（真实仍 BLOCKED） |

依赖顺序与逐段回滚见 PHASE_5_PLAN §8；5A–5D 不涉及真实 Agent/游戏；5E 改动旧提交点/GUI，
需单独授权，且不授权真实游戏操作。

## 11. 每个子阶段验收标准（离线）

- 5A：dry-run 全流程事件可回放、队列串行/去重/取消/暂停、0 真实提交 fake 断言、
  阶段 4 回归不变。
- 5B：3 个崩溃场景恢复正确；fake submit 跨恢复总数=1；UNKNOWN 不重放；同 operation 二次提交
  被拒；阶段 4 `stage4_accept.py` 63/63 保持。
- 5C：超时/连续失败/失联/窗口丢失/急停/dump；模式不自动升级；重启仍停止。
- 5D：对账 6 状态分类正确；不可读不算一致；MISMATCH 生成人工队列；日报可生成；真实读数
  仍如实 BLOCKED。
- 5E：旧入口/工具/总线绕过被阻断（静态+fake 守卫）；Safety 跨重启不重置；ENFORCE offline
  全流程通过；阶段 1–4 全回归；真实提交仍 BLOCKED。

## 12. 需要人工决定的事项

见 PHASE_5_PLAN §12：授权顺序；JSONL WAL+快照 vs SQLite；默认模式；旧入口最终策略；
是否立即改 `automation.dry_run=true`；对账范围/容差与 reader 补齐；5B 是否允许 services
可选 hooks；证据保留；守卫是否默认强制；B1/B2/R2/R3/R4 实机验证时机与责任人。

## 13. BLOCKED / UNKNOWN（保持）

- **BLOCKED**：真实 Agent、Legacy GUI、真实 kill 恢复、真实自停、真实对账（余额/交易记录/
  库存/材料 reader 缺失 + B4/B5 标定）、真实旧入口拦截、真实性能。
- **UNKNOWN**：上架数量语义、余额精度、交易记录结构、库存精度、Windows fsync/文件锁语义、
  watchdog 阈值、旧工具真实使用历史、Agent 当前存活、总线外部写入检测。
- 阶段 3 遗留（每边 ≥3 真实帧 6/48、占位节点等）保持原状，不修改。

## 14. 修改文件清单（仅文档）

新增：`docs/tasks/PHASE_5_PLAN.md`、`docs/tasks/PHASE_5_PROGRESS.md`、
`docs/decisions/ADR-0014~0019`（6 个）、本报告、
`docs/audit/stage5_planning/{static_audit.md,baseline_hashes.json,planning_manifest.txt,
backup_info.txt}`（清单以磁盘为准）。
修改：`docs/RISK_REGISTER.md`、`DFAuto_ROADMAP.md`、`docs/PROJECT_STATE.json`、`README.md`。
**未修改**：`src/`、`tools/`、`tests/`、`config/config.yaml`、`data/`、Agent 协议、UI Network；
零改动证明见 `stage5_planning/baseline_hashes.json`（对阶段 4 manifest 0 changed/added/removed）。

## 15. 文档备份与回滚

- 修改前副本：`_backups/stage5_planning_pre_20261115_204158/`（PROJECT_STATE/ROADMAP/RISK/README）。
- 规划文档清单+sha256：`docs/audit/stage5_planning/planning_manifest.txt`。
- 回滚：用上述备份覆盖 4 个被修改文档；删除新增规划/ADR 文档即可；代码/配置/数据本就未变。
- 实施阶段（未来）回滚：见 PHASE_5_PLAN §11（开关/子阶段独立/代码备份/数据只追加）。

## 16. 授权边界确认

- 本次仅完成规划与架构审计；**未开始 5A**，未修改任何业务代码/运行配置，未启动游戏/Agent，
  未发送键鼠，未执行真实交易，未开始阶段 6。
- 后续实施需人工逐段授权；真实环境验证（B1/B2/R2/R3/R4）需另行授权与人工在场。
- 最终停在**阶段 5 规划交付，等待人工审查**。
