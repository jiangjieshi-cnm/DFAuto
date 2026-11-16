# ADR-0018：运行模式（OFF/OBSERVE/ENFORCE）与看门狗停止策略

- 状态：**提议（阶段 5 规划，待人工审查；未实施）**
- 日期：2026-11-15
- 相关：`PHASE_5_PLAN` §5.3/§6.3、审计 §9 阶段 5（失败自停/降级只记录）、RISK R-44/R-45

## 背景

路线图要求“监督层可降级为只记录不干预”，同时阶段 5 需失败自停与安全恢复。若模式可被
自动升级/重启恢复绕过，或降级后旧入口仍可真实提交，则监督层形同虚设。现有 `automation.py`
的自停逻辑有缺陷（失败计数每趟清零），且 `dry_run` 只在 GameSession 每个输入原语处拦截。

## 决策

1. 三模式：
   - `OFF`：监督层不加载；只允许 dry-run；**真实模式启动被拒绝**（OFF≠放行旧入口）。
   - `OBSERVE`：加载并记录事件/健康/只读对账；不派发任务、不干预；不签发真实 token；
     **不执行真实提交**（“只记录不干预”的安全降级）。
   - `ENFORCE`：队列+执行器+checkpoint+watchdog+reconcile 全效；唯一允许真实提交的模式
     （仍需 confirm/授权/ledger）。
2. 默认 `OFF`；实施后建议先 `OBSERVE` 人工观察，再由人工切 `ENFORCE`。任何配置/实现都不得
   默认进入可实跑状态。
3. 启动只降不升：取 `config.mode` 与上次运行 mode 的较低者；上次非正常停止 → 强制
   `OBSERVE`/`RECOVERY_HOLD`（真实提交禁用），人工 `unlock` 事件后才可恢复 ENFORCE。
4. 故障自动降级：journal 写失败/磁盘不足/看门狗自身异常/Safety 停止/重复 UNKNOWN → 立即禁止
   真实提交并降级 OBSERVE（记录 MODE_CHANGED/DEGRADED）；降级不使旧入口获得真实执行能力。
5. 看门狗触发**优先停止后续操作**，不自动换路/重试：
   - SAFETY_CRITICAL（急停/Agent 失联/窗口丢失/绕过检测/日志失败）→ 停止派发，当前提交标记
     UNKNOWN，dump，RUN=STOPPED_SAFETY；
   - HUMAN_REQUIRED（提交 UNKNOWN/对账差异/损坏）→ 停止+dump+等待人工；
   - RECOVERABLE（瞬时感知异常）→ 有限重读，**不重试提交**。
6. 阈值可配置且默认为“保守未实测假设”（见 PLAN §5.3）；禁止把默认值当实测参数，实施后需
   人工在只读/OBSERVE 校准。
7. 停止后任务状态：RUNNING→PAUSED/UNKNOWN_HOLD；QUEUED 保留；RUN=STOPPED_*；
   恢复条件=人工审查 dump/对账 + unlock 事件 + 安全前置检查。

## 备选方案

- A：仅两模式（开/关）→ 拒绝：无法满足“只记录不干预”的降级与观察需求。
- B：自动从 OBSERVE 升级 ENFORCE（配置驱动）→ 拒绝：故障/重启可能意外获得真实执行权。
- C：看门狗自动重试/换路 → 拒绝：与 UNKNOWN/重复提交防护冲突。

## 影响

- 正：可安全降级、可观察、可回滚；防重启/故障自动升级。
- 负：人工解锁增加操作成本（安全换可用性）；阈值需实机标定（当前 UNKNOWN）。
- 回滚：`supervisor.enabled=false`；旧路径仍被 AR-0017 守卫阻断真实提交；删除新增文件即可。
