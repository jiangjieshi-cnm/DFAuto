# ADR-0020：5A–5D 离线实现范围与 services 可选提交钩子

- 状态：**已实施（5A–5D 离线）**；5E 未接线
- 日期：2026-11-15
- 相关：ADR-0012/0015/0016/0018/0019、`PHASE_5_PLAN`、`PHASE_5A-5D` 报告

## 背景

用户授权“5A+5B+5C+5D 一并分步离线完整实现”，并要求 5E 仅做代码审计/改造方案设计/离线测试准备。
5B 计划需要在提交动作前后持久化检查点；阶段 4 的 `SubmitGate.perform` 没有钩子参数。
原 5A 边界曾禁止修改 `services/base.py`，5B 授权按计划允许“仅加可选 hooks（默认 None）”。

## 决策

1. 在 `services/base.py` 做**最小、向后兼容**的变更：
   - `SubmitGate(..., hooks=None)`、`ServiceContext.build(..., hooks=None)`；
   - 真实提交路径：`hooks.before_submit`（失败→BLOCKED，不提交）→ submit → `after_submit`
     → verify → `after_verify`；dry-run 不调用 hooks；
   - `hooks=None` 时行为与阶段 4 完全一致（阶段 4 `stage4_accept.py` 63/63 回归证明）。
2. 不改 `services/` 其他文件、不改旧 GUI/AutomationRunner/GameSession/GameFlows/SellFlow/
   config/数据/网络/Agent 协议。
3. 5B 的 WAL/快照/恢复/幂等/UNKNOWN_HOLD 实现为独立 supervisor 模块；真实提交路径
   只在离线 fake backend 测试中使用（executor `allow_real=True` 仅测试构造），
   运行时 `SupervisorRun` 强制 dry_run=True、`allow_real=False`；adapter 报告 submitted=True
   会被运行时阻断为 UNKNOWN_HOLD + `REAL_SUBMIT_BLOCKED` 事件。
4. 5C/5D 实现 modes/watchdog/dump/reconciler；真实资产 reader 不做，`UnavailableEvidenceSource`
   显式 DATA_MISSING，绝不伪造一致。
5. 5E 仅实现 `legacy_guard.py`（令牌/注册表）与离线测试 + 集成方案文档；**不接线**到旧入口/GUI。

## 备选方案

- 不改 services/base，用 gate 子类复制阶段 4 逻辑 → 复制提交语义，违背“不重新实现”，拒绝。
- 用 monkeypatch 注入钩子 → 不可测试/不可审计，拒绝。
- 跳过 5B hooks，仅任务层记录 → 违反“不能只在任务层记账/提交前持久化”，拒绝。

## 影响

- 正：5B 检查点位于真实提交前后；默认关闭不改变阶段 4；可回滚（hooks 默认 None）。
- 负：`services/base.py` 产生一处受控 diff；5E 前真实提交仍不允许，运行时只 dry-run。
- 回滚：恢复 `services/base.py` 备份 + 删除 `src/dfauto/supervisor/` 与新增 tests/tools；
  旧功能不受影响。
