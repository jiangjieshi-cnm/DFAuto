# ADR-0016：提交幂等、operation 状态机与 UNKNOWN 保留策略

- 状态：**提议（阶段 5 规划，待人工审查；未实施）**
- 日期：2026-11-15
- 相关：`PHASE_5_PLAN` §4/§5.2/§5.3、审计 §9 阶段 5 验收（kill 恢复不重复提交）、RISK R-37/R-40/R-41

## 背景

当前无 task_id/operation_id/幂等键；`flows` 只有界面状态“already”这种弱保护。真实场景中
“请求已发出、游戏已执行、客户端未收到成功反馈、进程崩溃”会产生 UNKNOWN；若恢复时重放任务，
可能重复购买/制造/上架/兑换。仅靠 Python 内存变量、普通任务状态或异常捕获不能实现幂等。

## 决策

1. **身份**：`run_id/task_id/operation_id(ULID)/attempt` 贯穿；每个不可重复业务提交对应一个
   `operation_id`；`idempotency_key = hash(task_id, attempt, business, action, payload_hash)`。
2. **写前意图（intent-first）**：执行顺序固定为
   `check → append INTENT(fsync) → reservation(fsync) → append SUBMITTING(fsync) →
   submit() 一次 → append SUBMIT_RETURNED/VERIFY(fsync) → 状态迁移(fsync)`；
   **SUBMITTING 标记持久化成功后才允许底层提交**。INTENT 已写、SUBMITTING 未写 → 可证明未提交
   （`ABORTED`，安全重试）；一旦 SUBMITTING 已写，结果即视为可能已发出。
3. **UNKNOWN 语义**：SUBMITTING 后无结果/验证不可读/崩溃 → `UNKNOWN` + task `UNKNOWN_HOLD`；
   **禁止自动重放提交**；只允许只读 re-verify/对账。默认 `unknown_hold_scope=run`（整个 run 停止）。
4. **结案**：只有两类 terminal 结案：
   - 证据确认成功 → `VERIFIED_OK`；
   - 证据确认未执行（`NOT_EXECUTED_RESOLVED`）且**人工批准**（unlock 事件记录操作者/原因/证据）
     → 才允许为新 operation 重新执行（新 operation_id，绝不重用旧 id）。
   其余保持 UNKNOWN，等待人工。
5. **不重试**：`failed` 仅在“确认无副作用/未提交”时允许新 task；提交异常/超时一律 UNKNOWN，
   不自动重试；同 operation_id 第二次提交被状态机 + UNIQUE 约束拒绝。
6. **事务边界**：本地 journal 与游戏服务器无分布式事务；系统只承诺“不会无记录提交”与
   “未确认不重复提交”，不承诺“提交一定成功”；无法消除的不确定性必须 UNKNOWN_HOLD，
   不用自动重试掩盖。
7. **测试**：kill 注入覆盖 INTENT 前/后、SUBMITTING 前后、submit 返回后、verify 后；
   断言 fake submit 总调用次数（跨恢复）=1；UNKNOWN 重放被拒。

## 备选方案

- A：任务级幂等（task 状态去重）→ 拒绝：一个任务可能含多次提交，崩溃在中间无法判定。
- B：提交后查游戏状态自动重试 → 拒绝：当前无可靠资产/交易记录读取；自动重试有重复风险。
- C：UNKNOWN 由人工每次重放 → 允许但仅作为“证明未执行+批准”的受控路径（本决策第 4 条），
  非默认。

## 影响

- 正：从机制上消除“崩溃后自动重复提交”；审计可逐 operation 归因。
- 负：UNKNOWN 会导致停机/人工介入（安全换可用性）；需要 gate hooks（5B）。
- 回滚：hooks 默认 None；关闭 supervisor 后阶段 4 行为不变（但旧路径风险仍在，见 ADR-0017）。
