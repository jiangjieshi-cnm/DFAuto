# ADR-0019：统一 SafetyLedger（持久化安全账本）

- 状态：**提议（阶段 5 规划，待人工审查；未实施）**
- 日期：2026-11-15
- 相关：`PHASE_5_PLAN` §6.2、审计：Safety 未接线/无持久化、阶段 4 S4-U5、RISK R-43

## 背景

现有 `Safety` 是 GUI 构造的内存对象：AutomationRunner 收到后从不使用（`automation.py:41`）；
限频/预算/急停只在内存，进程重启即清零；服务层 SubmitGate 只在成功提交后记账，而生产链
不经过服务层。阶段 5 要求“统一执行身份、唯一操作标识、真实操作记录、金额/预算/次数统一管理、
停止后恢复不得绕过历史限制”，且不能只在任务层记账而遗漏底层提交。

## 决策

1. **单一权威**：Supervisor 持有 `SafetyLedger`（持久化，journal 记录）；`safety.Safety` 降级为
   视图/兼容 shim；GUI 统计只读 ledger；**不允许第二套限频/预算机制**（5E 统一
   `GameSession._rate_ok` 或移除）。
2. **身份**：所有 ledger 事件带 `run_id/task_id/operation_id/attempt`。
3. **限额**：动作/分钟、滚动 60 分钟花费、run/session 花费、可选日上限、交易次数、
   `allow_market_buy/sell`、`allow_department_exchange`（当前 config 无 → 真实提交默认 BLOCKED）。
4. **记账在下层提交点**：由 `SubmitGate` hooks 调用 `reserve/commit/release/note_action`；
   旧路径如被允许也调用同一 ledger（经 ADR-0017 守卫），禁止任务层单独记账。
5. **预留（reservation）**：INTENT 前 reserve 并计入限额；VERIFIED_OK→commit；
   VERIFIED_FAILED/ABORTED/NOT_EXECUTED→release；UNKNOWN→**保留**直到对账/人工；
   提交前取消→release；dry-run 不记真实账（单独事件）。
6. **跨重启**：启动从 journal 重建 reservation/spend/stop/unlock；预算/次数/停止状态不因
   重启清零；Safety 停止需人工 unlock 事件；恢复前重新校验限额与 allow flags。
7. **停止传播**：Safety 停止写入 STOP 事件；watchdog/executor 检查；真实提交被闸门拒绝；
   GUI 只展示；不允许进程内 `reset()` 隐式解除历史限制（unlock 必须记录操作者/原因）。
8. **语义修正**：现有把 `max_spend_per_hour` 当单笔上限（`automation.py:225/283`）的做法在
   5E 随旧路径改造/退役消除；服务层 cost/reservation 以真实总价为准。

## 备选方案

- A：继续用内存 Safety + 重启清零 → 拒绝：可被重启绕过历史限制，验收不成立。
- B：只在任务层记账（每次任务一个金额）→ 拒绝：一个任务可能多次提交/UNKNOWN，底层提交
  可能遗漏；必须在 gate hooks。
- C：文件级简单计数（无 reservation/无 UNKNOWN 保留）→ 拒绝：UNKNOWN 期间可能透支/重复花费。

## 影响

- 正：预算/次数/停止跨重启一致；提交级审计；单一来源可测试（FakeClock/FakeJournal）。
- 负：需要 5B hooks + 5E 旧路径守卫；UNKNOWN 保留 reservation 会降低可用额度（安全换精确）。
- 回滚：关闭 supervisor → ledger 不写；`safety.Safety` 仍可作为视图；阶段 4 services 默认
  hooks=None 行为不变。
