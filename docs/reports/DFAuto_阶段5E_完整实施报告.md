# DFAuto 阶段 5E 完整实施报告（离线）

- 日期：2026-11-15
- 授权：用户完整工作包授权 E0–E7（离线），无需逐项暂停
- 实施顺序：E0 → E3 → E4 → E5 → E6 → E1/E2 → E7（与授权顺序一致）
- 结论：**PASS（离线部分）**；真实游戏/真实 Agent 总线/真实提交/真实 GUI 自动化/真实对账仍 **BLOCKED**；watchdog 阈值、fsync 语义、真实资产读取仍 **UNKNOWN**。
- 关键安全事实：`config/config.yaml` 的 `automation.dry_run` 为 **true**，`real_enabled` 恒为 **False**，未打开真实 ENFORCE，未执行 `tools/perf_bench.py`，未发送真实总线命令，未点击真实鼠标键盘，未真实买卖/制造/兑换/领取/上架。

## 1. 目标与验收定义

阶段 5E 目标：把 Supervisor 变为**唯一任务执行入口**，旧业务提交点全部接入 `SubmitAuthority`，工具/Agent 总线默认拒绝真实提交，统一 `SafetyLedger`，GUI F9 接管到 Supervisor，且不打开任何真实提交旁路。

验收：离线 PASS 需同时满足
1. E0 备份/基线/配置 dry-run 证明；
2. E3 每个已登记提交点均调用统一守卫且守卫先于点击，拒绝无令牌/过期/伪造/复用/范围不匹配/模式降级；
3. E4 工具默认拒绝真实提交，无 CLI 意外放行；
4. E5 总线动作默认拒绝，只读/模拟/真实区分清楚；
5. E6 单一 SafetyLedger 预留/结算/UNKNOWN_HOLD/重启一致；
6. E1/E2 GUI F9 → SupervisorRuntime → TaskQueue → Executor → ServiceAdapter → Services，旧 `AutomationRunner` 不接管；
7. E7 GUI 显示 OFF/OBSERVE/ENFORCE、安全锁、watchdog 停止原因、UNKNOWN_HOLD、证据摘要，解锁需确认，默认 OFF；
8. 阶段 3/4/5A–5D 全量回归保持通过；
9. 全程无真实游戏/总线/键鼠/交易。

## 2. E0 基线、备份与配置

| 项目 | 结果 | 证据 |
|---|---|---|
| 5E 前备份 | PASS | `_backups/stage5e_pre_20261115_215019/` |
| 300 文件 SHA256 基线 | PASS | `docs/audit/stage5e_logs/e0_pre_hashes.json` |
| 配置 `automation.dry_run` | PASS（true，经 `dfauto.config.load()` 读取验证） | `config/config.yaml` |
| 旧链真实提交能力 | PASS（`real_enabled=False`，无 authority 默认拒绝） | `src/dfauto/submit_guard.py` |
| 独立回滚方案 | PASS | `docs/audit/stage5e_logs/rollback_drill.md` |

## 3. E3 统一提交守卫与接线

新增唯一守卫 `src/dfauto/submit_guard.py`：`SubmitToken`（绑定 operation/business/action/模式，TTL、单次使用、nonce）、`SubmitAuthority`、`require_submit_token`、`guard_legacy_submit`、`guard_bus_action`、`supervisor_operation`。

- `src/dfauto/supervisor/legacy_guard.py` 不再复制实现，改为重新导出统一守卫，并维护 16 个 `SubmitSite`（全部 `wired=True/guarded=True`）。
- 旧业务提交点全部在点击前调用 `guard_legacy_submit(site_id, business, action, dry_run=...)`：

| ID | 文件 | 提交动作 | 守卫/位置 |
|---|---|---|---|
| S01 | `src/dfauto/flows.py` | `market_buy` 确认购买 | guard 先于 `_market_click("确认")` |
| S02 | `src/dfauto/flows.py` | `market_sell` 确认上架 | guard 先于 `_market_click("确认上架")` |
| S03 | `src/dfauto/flows.py` | `craft_one` 制造主按钮（两处分支） | 两处 guard 均先于 `click_action(expect="craft")` |
| S04 | `src/dfauto/flows.py` | `handle_replenish` 一键补齐购买 | guard 先于 `_click_button("购买")` |
| S05 | `src/dfauto/flows.py` | `claim_from_production` 领取 | guard 先于 `click_action(expect="claim")` |
| S06 | `src/dfauto/flows.py` | `claim_all` 批量领取 | 经 S05 守卫 |
| S07 | `src/dfauto/flows.py` | `buy_department_item` 兑换/购买 | guard 先于兑换词点击 |
| S08 | `src/dfauto/sellflow.py` | `batch_sell` LIST_BTN | guard 先于唯一上架点击 |
| S09 | `src/dfauto/sellflow.py` | `submit_listing` LIST_BTN | guard 先于唯一上架点击 |
| T01 | `tools/buy_coolant.py` | 真实买入 | guard 先于坐标购买点击，默认拒绝返回 5 |
| T02 | `tools/sell_ttv.py` | 真实上架 | guard 先于坐标上架点击，默认拒绝返回 5 |
| T03 | `tools/sell_verify_one.py` | 无条件上架 | guard 先于 LIST_BTN，默认拒绝返回 8 |
| B01 | `tools/live_agent.py` | 总线动作 | `guard_bus_action`，阻断返回 blocked |
| B02 | `tools/live_drive.py` | 实跑命令 | `guard_bus_action`，默认返回 3 |
| B03 | `tools/live_cli.py` | 总线 CLI | `guard_bus_action`，默认返回 3 |
| B04 | `tools/screen_click.py` | 物理坐标直点 | `guard_bus_action`，默认返回 3 |

守卫语义（`docs/audit/stage5e_logs/permission_matrix.md`）：dry-run 放行；真实动作必须配置 `SubmitAuthority` 且持有有效单次令牌；无配置默认拒绝；拒绝不因异常/fallback/retry 放行；`auto_issue=True` 仅测试使用。

## 4. E4 工具默认拒绝

`buy_coolant.py`、`sell_ttv.py`、`sell_verify_one.py` 全部默认 `dry_run=False` 调用守卫，无 `--force-submit`/`allow_real=True` 放行开关；`BypassBlocked` 被捕获并在点击前返回非零。`tests/test_stage5e_submit_guard.py` 对每个工具做静态“guard 先于点击”与运行期默认拒绝测试。

## 5. E5 Agent 总线默认拒绝

`live_agent.py`、`live_cli.py`、`live_drive.py`、`screen_click.py` 在发送动作命令前调用 `guard_bus_action`。只读命令 `{status, shot, cap, screen_cap, stop, wait_game}` 放行；`click/key/wheel/screen_click` 等默认拒绝。Fake Bus 测试未发送真实命令。

## 6. E6 统一 SafetyLedger

新增 `src/dfauto/supervisor/safety_ledger.py`，单一实现，供：
- Supervisor 提交 hooks（`CheckpointSubmitHooks(..., ledger=...)`）；
- `SubmitAuthority`（真实提交前权限/锁定检查）；
- SupervisorRuntime/GUI。

能力：预算（总/每小时）、动作次数、业务权限、预留（reserve）、提交（commit）、释放（release）、UNKNOWN_HOLD 保留占用、重复结算幂等、锁定/解锁审计、从 CheckpointStore 预算/预留/WAL 事件恢复。测试覆盖 30 断言。

## 7. E1/E2 Supervisor 统一执行入口

新增 `SupervisorRuntime`（`src/dfauto/supervisor/runtime.py`）：
```
GUI F9 / 外部入口
  → SupervisorRuntime.start（OFF/锁定拒绝；强制 dry_run=True；allow_real=False）
  → TaskQueue（串行、依赖/去重）
  → TaskExecutor（每次操作 CheckpointStore + SafetyLedger + hooks）
  → ServiceAdapter → Services（唯一业务编排）
  → SubmitGate / Checkpoint / SafetyLedger
```
- `SupervisorRuntime` 只创建 dry-run Run；拒绝真实 Run；拒绝双执行器；异常停止调用 `ModeController.trigger_safety_stop` 保持锁定；人工 clean stop 才 mark_clean。
- GUI `on_start_automation`（F9）改为 `decide_gui_start` + `build_gui_supervisor` + `SupervisorRuntime`；旧 `AutomationRunner` 不再被 F9 导入/调用。
- `gui_supervisor.py` 是唯一 GUI 延迟导入旧业务原语的 Builder，强制 `dry_run=True`、`real_enabled=False`；旧业务只作为 Services backend 原语。

## 8. E7 GUI 展示与控制

- 状态卡显示 Supervisor OFF/OBSERVE/ENFORCE（GUI 切换仅 OFF/OBSERVE）、dry-run 锁定、安全锁原因、watchdog/异常停止原因、UNKNOWN_HOLD 数、SafetyLedger spent/reserved、队列统计。
- 新增“模式切换”和“解锁（需确认）”按钮；解锁必须 `askyesno` 确认；默认启动 OFF；F9 在 OFF/锁定/dry_run=False 时拒绝。
- GUI 禁止直接进入 ENFORCE；禁止关闭 dry-run（`on_toggle_dry_run` 强制恢复 true）；不开启 `real_enabled`。
- 重启后 ModeController 只降不升；dirty/needs_unlock 会阻止 F9，不会自动恢复真实执行。

## 9. 测试与回归

| 范围 | 结果 |
|---|---|
| `tests/test_stage5e_submit_guard.py` | PASS 93 断言 |
| `tests/test_stage5e_safety_ledger.py` | PASS 30 断言 |
| `tests/test_stage5e_runtime_gui.py` | PASS 27 断言 |
| 5A–5D supervisor 测试（6 个脚本） | PASS（203 断言） |
| 阶段 4 全量回归 `tools/stage4_accept.py` | PASS 66/66，549 断言 |
| 阶段 5A–5D 验收 `tools/stage5_accept.py` | PASS 102/102，752 断言 |
| 阶段 3 验收 | PASS 48/48，353 断言 |
| E2E mock 回归 | BLOCKED（Mock 窗口无法取得前台，截图命中桌面任务栏；0 点击、0 真实游戏输入） |
| 阶段 5E 验收 `tools/stage5e_accept.py` | PASS 55/55 checks，902 断言（150 新增 + 752 回归） |

测试均为 fake/mock/临时目录；未启动游戏、未发真实总线命令、未真实点击。

## 10. 安全结论（硬边界）

- `automation.dry_run = true`，F9 只 dry-run，`allow_real=False`。
- `real_enabled` 在生产代码恒 False；未打开真实 ENFORCE。
- 旧提交点有守卫且先于点击；工具/总线默认拒绝真实动作。
- 无真实游戏/Agent 命令/键鼠/交易；未执行 `tools/perf_bench.py`。

## 11. 未完成 / BLOCKED / UNKNOWN

- **BLOCKED**：真实游戏窗口下的执行验证、真实 kill 恢复、真实资产对账、真实 Agent 总线命令、真实买卖/制造/兑换/领取/上架、真实 ENFORCE。
- **UNKNOWN**：watchdog 阈值在真实卡顿/断线下的表现、fsync 在真实磁盘掉电下的语义、真实资产读取的对账口径。
- 这些均需用户单独授权，阶段 5E 不实机验证。

## 12. 回滚

- 5E 前全量备份：`_backups/stage5e_pre_20261115_215019/`。
- 回滚演练与分阶段回滚步骤见 `docs/audit/stage5e_logs/rollback_drill.md`。
- 回滚后必须恢复 `automation.dry_run=true` 并重新运行阶段 4/5A–5D 验收。

## 13. 结论

阶段 5E 离线实施 **PASS**；旧入口已安全收敛，Supervisor 为唯一执行入口，统一 SafetyLedger 与提交授权生效，GUI 接管完成。真实执行链路仍关闭，等待独立实机授权。

- 失败项（FAIL）：无（离线验收范围内全部检查通过）。
- 阻塞项（BLOCKED）与未知项（UNKNOWN）见 §11。
