# ADR-0022：阶段 5E 旧入口收敛与 Supervisor 唯一执行入口

- 状态：已接受（离线实施完成，待实机授权）
- 日期：2026-11-15
- 关联：ADR-0013、ADR-0014~0019、ADR-0021、`docs/tasks/PHASE_5E_INTEGRATION_PLAN.md`

## 背景

阶段 5A–5D 已实现 Supervisor 任务/检查点/看门狗/对账，但生产入口仍存在三条旁路：
1. GUI F9 仍直接使用旧 `AutomationRunner`；
2. 旧业务提交点（flows/sellflow/tools）可直接点击买卖/制造/兑换/领取/上架；
3. 工具与 `live_agent` 总线可绕过 Supervisor 发送动作。

阶段 5E 获完整离线授权，要求 Supervisor 成为唯一任务执行入口，旧入口默认拒绝真实提交，统一 SafetyLedger，GUI 接管但不得打开真实 ENFORCE。

## 决策

1. **唯一守卫**：`src/dfauto/submit_guard.py` 为唯一 `SubmitAuthority`/`SubmitToken`/`BypassBlocked` 实现；`supervisor/legacy_guard.py` 仅重新导出并维护提交点注册表，禁止第二套令牌机制。
2. **提交点接线**：所有登记提交点在真实点击前调用 `guard_legacy_submit`；dry-run 放行，真实动作必须持有绑定 operation/business/action 的单次 TTL 令牌；无 authority 默认拒绝；拒绝不得被 fallback/retry 绕过。
3. **工具/总线默认拒绝**：工具真实提交默认 `dry_run=False` 调守卫；总线动作命令经 `guard_bus_action`，只读命令白名单放行。
4. **统一账本**：`SafetyLedger` 统一预算、次数、权限、预留/提交/释放、UNKNOWN_HOLD 保留、锁定/解锁、审计与重启恢复；hooks、SubmitAuthority、Runtime 共用。
5. **唯一入口**：GUI F9 → `SupervisorRuntime` → `TaskQueue` → `TaskExecutor` → `ServiceAdapter` → Services；`SupervisorRuntime` 恒 dry-run、`allow_real=False`；旧 `AutomationRunner` 不再由 F9 使用。
6. **GUI 只读升级**：GUI 模式切换仅 OFF↔OBSERVE，禁止直接 ENFORCE；启动默认 OFF；dry-run 锁定；解锁需显式确认；重启不自动恢复真实执行。

## 备选方案

- 继续保留旧 `AutomationRunner` 并另加旁路开关：否决。会产生双执行器和无法统一审计。
- 在 GUI 中开放 ENFORCE 快捷开关：否决。5E 明确不打开真实 ENFORCE。
- 只做静态守卫不接运行期：否决。无法阻止工具/总线真实发送，也无法验证令牌语义。

## 后果

- 旧入口真实提交在 5E 默认失败（安全失败），dry-run/只读路径保持兼容。
- 旧业务文件（flows/sellflow/gui/tools）发生授权变更，阶段 4 验收改为“显式 5E 授权变更 + 更强安全断言”，不以删除安全检查换取通过。
- 真实执行仍 BLOCKED，需独立实机授权与验收。

## 验证

- `tools/stage5e_accept.py`：E0–E7 静态/运行期/回归/回滚/安全边界。
- `tests/test_stage5e_submit_guard.py`、`tests/test_stage5e_safety_ledger.py`、`tests/test_stage5e_runtime_gui.py`。
- 阶段 3（48/48）、阶段 4（66/66）、5A–5D（102/102）回归全部通过。
