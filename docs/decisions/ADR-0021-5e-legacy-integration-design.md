# ADR-0021：5E 旧入口集成设计（未接线，待人工门槛）

- 状态：**提议（离线设计/测试准备；未接线、未执行真实入口切换）**
- 日期：2026-11-15
- 相关：ADR-0017、`PHASE_5E_INTEGRATION_PLAN.md`、`PHASE_5A-5D` 报告

## 背景

5A–5D 已离线实现任务/操作状态机、JSONL WAL+恢复、提交 hooks、UNKNOWN_HOLD、watchdog、模式和
对账；但生产链仍走 GUI→AutomationRunner→GameSession→GameFlows，旧入口可绕过 SubmitGate。
用户授权 5E **仅做代码审计、改造方案设计和离线测试准备**；真实入口切换、旧链路封锁、GUI 接管
必须另行授权、独立验收。

## 决策

1. 已实现离线 `legacy_guard.py`：
   - `SubmitAuthority`：令牌仅在 ENFORCE + `real_enabled=True` 时签发；单次、限时、绑定
     operation/business/action；OFF/OBSERVE/降级/复用/过期/作用域不符 → `BypassBlocked`；
   - `SubmitSiteRegistry`：审计登记 16 个真实提交点（src 9、工具 3、总线 4），全部 `wired=False`；
   - 离线测试覆盖拒绝/允许/复用/过期/模式变化/注册表完整性。
2. **不修改** flows/sellflow/tools/live_agent/live_drive/live_cli/gui/automation/config；
   不在生产入口调用 `require_submit_token`；不启动 GUI 接管；不封锁旧链路。
3. 5E 真实接线前置条件（待人工批准）：
   - 5A–5D 离线验收通过（本阶段已完成）；
   - 5E 集成方案评审通过（本 ADR + `PHASE_5E_INTEGRATION_PLAN.md`）；
   - 明确 GUI 启动路径切换到 Supervisor；旧入口/工具真实提交默认拒绝；总线旁路处置；
   - 独立授权 + 实机验收计划（B1/B2 与真实交易验证仍 BLOCKED）。
4. 接线顺序（未来）：服务层 hooks 已在 5B 就绪 → Supervisor 运行时（真实模式需解锁）
   → 旧提交点守卫（逐文件、feature flag、阶段 4 回归逐次验证）→ GUI 切换 → 工具直连禁用
   → 旧入口退役评估。每一步需可回滚、可降级（OBSERVE/OFF 不得放行真实提交）。

## 备选方案

- 立即删旧入口 → 破坏兼容/GUI/tools，违背 ADR-0013，拒绝。
- 只靠文档约束 → 已被证明不可靠（生产链当前仍直连），拒绝。
- 在 Session 层用 dry_run 开关替代守卫 → 无法区分导航点击与真实提交，拒绝。

## 影响

- 正：守卫逻辑与注册表先离线验证，降低未来接线风险；5E 可独立评审。
- 负：当前旧链路风险仍在（config `automation.dry_run=false`，真实提交面未封锁）；
  5E 未接线期间仍建议人工保持 dry-run。
- 回滚：5E 未接线，删除 `legacy_guard.py` 与相关测试即可；无生产影响。
