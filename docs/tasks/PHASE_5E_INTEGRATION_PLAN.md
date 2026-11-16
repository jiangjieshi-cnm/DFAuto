# 阶段 5E 集成方案与离线实施记录（E0–E7 已完成）

> 状态：**2026-11-15 已按用户完整工作包授权完成离线实施与验收**。
> 结论：PASS（离线）；真实入口实机验证/真实提交/真实 Agent 总线/真实对账仍 **BLOCKED**，需独立实机授权。
> 本文件保留原设计，并在 §7 追加实施与验收记录。
> 依据：`PHASE_5_PLAN` §6.1、ADR-0017、ADR-0021、阶段 5 规划审计报告、5A–5D 实施报告。

## 1. 当前事实（代码审计）

- 生产链仍是 `GUI → AutomationRunner → GameSession → GameFlows`；服务层无生产调用者。
- 旧真实提交入口（审计清单）：
  - src 9 处：`flows.{market_buy, market_sell, craft_one, handle_replenish,
    claim_from_production, claim_all, buy_department_item}`、`sellflow.{batch_sell, submit_listing}`；
  - 工具 3 处：`buy_coolant.py`、`sell_ttv.py`、`sell_verify_one.py`；
  - 总线 4 类：`live_agent.py`、`live_drive.py`、`live_cli.py`、`screen_click.py`。
- 这些入口均不经过 SubmitGate/SafetyLedger/operation 幂等。
- 5A–5D 已提供：服务层 hooks（默认 None）、operation 检查点/WAL/恢复/UNKNOWN_HOLD、
  watchdog/模式、令牌守卫代码与注册表；**尚未接线**。

## 2. 目标架构（5E 实施时）

```
GUI F9 / CLI
  → SupervisorRuntime (dry_run / real 需 ENFORCE+unlock+operator)
  → TaskQueue/Executor (5A/5B/5C)
  → ServiceAdapter → services.* (SubmitGate hooks → CheckpointStore → SafetyLedger)
  → 旧入口：只能作为 compat 原语；直接提交被 SubmitAuthority.require_submit_token 阻断
  → 工具/总线：默认禁止真实提交；白名单/测试工具需显式隔离
```

## 3. 改造点清单（按风险/顺序）

| # | 改造 | 文件 | 风险 | 回滚 |
|---|---|---|---|---|
| E1 | Supervisor 入口/真实模式解锁 | 新 `supervisor/runtime.py` 扩展、GUI 启动路径 | 高 | feature flag/supervisor.enabled=false |
| E2 | GUI F9 切换到 Supervisor（旧 runner 仅 dry-run） | `gui.py`、`automation.py` | 高 | 恢复旧启动代码/开关 |
| E3 | 旧提交点令牌守卫 | `flows.py`(7)、`sellflow.py`(2) | 高 | 每处 feature flag/文件备份 |
| E4 | 工具提交禁用 | `buy_coolant.py`、`sell_ttv.py`、`sell_verify_one.py`、sellflow CLI | 中 | 工具 param/文档 |
| E5 | 总线旁路处置（白名单/命令签名/监控） | `tools/live_agent.py` 等 | 高（外部进程） | 保持测试模式、生产禁用 |
| E6 | SafetyLedger 统一接入 | `supervisor/safety_ledger.py`、gate hooks、旧守卫 | 高 | ledger 关闭/只读 |
| E7 | 模式/解锁/证据接入 GUI | `gui.py` 设置/状态 | 中 | 隐藏入口/开关 |

**2026-11-15 更新**：E1–E7 已按完整授权离线实施；见 §7。

## 4. 防绕过设计（离线已验证）

- 令牌：`SubmitAuthority.issue` 仅 ENFORCE+real_enabled；绑定 operation/business/action；
  单次使用；TTL；模式降级后拒绝；无令牌/伪造/复用/过期 → `BypassBlocked`。
- 注册表：16 个提交点全部登记 `wired=False`；未来每接线一处，置 `wired=True` 并加测试；
  验收要求 `ensure_registered` 覆盖所有已知提交点，未注册即失败。
- 静态检查：supervisor 不导入 L0/legacy/tools；旧生产文件不得 import supervisor/legacy_guard
  （当前 0 命中）；未来接线后再更新允许清单。
- 运行时：OFF/OBSERVE 不签发真实令牌；降级不恢复真实权限；重启需人工解锁（5C 模式）。

## 5. 离线测试准备（已实现/已通过）

- `tests/test_supervisor_legacy_guard.py`：令牌拒绝/允许/复用/过期/作用域/模式；注册表完整性；
  未接线静态检查（旧生产文件 0 引用）。
- 未来接线后新增测试（待 5E 实施）：
  - 每个旧提交点无令牌 → `BypassBlocked` 且不执行提交（fake session）；
  - 有令牌一次成功、二次复用拒绝；
  - 工具/总线真实提交默认拒绝（fake bus/session）；
  - OFF/OBSERVE/ENFORCE 权限矩阵；
  - GUI 启动路径只走 Supervisor（mock GUI）。
- 这些测试全部用 fake session/bus，不触游戏；真实入口验证仍 BLOCKED。

## 6. 人工门槛（历史记录：5E 实施前确认项，已由 2026-11-15 完整授权覆盖）

1. 是否批准 E1–E7 及顺序；是否先做 E3/E4（旧入口封锁）再 E2（GUI 切换）。
2. GUI 接管方式（F9 直接 Supervisor / 保留旧 runner 仅 dry-run）。
3. 工具与总线策略：默认拒绝 vs 显式 `--legacy-unsafe`（建议默认拒绝）。
4. SafetyLedger 限额/解锁/审计字段确认。
5. 实机验收计划（B1/B2、真实提交验证）与责任人；真实交易验证仍需单独授权。
6. 是否立即将 `config.automation.dry_run` 置 true（当前 false；建议人工执行，本阶段未改）。


---

## 7. 阶段 5E 离线实施与验收记录（2026-11-15）

### 7.1 实施顺序与结果

| 子阶段 | 实施内容 | 状态 |
|---|---|---|
| E0 | 备份、300 文件 SHA256、`automation.dry_run=true` 验证、回滚方案 | PASS |
| E3 | `submit_guard.py` 唯一守卫；16 提交点接线；令牌语义 | PASS |
| E4 | `buy_coolant/sell_ttv/sell_verify_one` 默认拒绝 | PASS |
| E5 | `live_agent/live_cli/live_drive/screen_click` 总线默认拒绝 | PASS |
| E6 | 统一 `SafetyLedger`（预留/提交/释放/UNKNOWN_HOLD/重启一致） | PASS |
| E1/E2 | `SupervisorRuntime` + GUI F9 接管；旧 `AutomationRunner` 退出 F9 | PASS |
| E7 | GUI OFF/OBSERVE/ENFORCE 展示、锁定原因、UNKNOWN_HOLD、解锁确认、默认 OFF | PASS |
| 回归 | 阶段 3（48/48）、阶段 4（66/66）、5A–5D（102/102） | PASS |

### 7.2 关键文件

- 新增：`src/dfauto/submit_guard.py`、`src/dfauto/supervisor/safety_ledger.py`、
  `src/dfauto/supervisor/gui_bridge.py`、`src/dfauto/gui_supervisor.py`、
  `tools/stage5e_accept.py`、3 个 5E 测试脚本。
- 修改：`flows.py`、`sellflow.py`、`gui.py`、`supervisor/{adapter,hooks,runtime,legacy_guard,events,__init__}.py`、
  工具/总线脚本、`config/config.yaml`、阶段 3/4/5 验收脚本、E2E mock 测试。
- 证据：`docs/audit/DFAuto_阶段5E_完整实施报告.md`、`docs/audit/stage5e_logs/`、ADR-0022。

### 7.3 安全边界

- `automation.dry_run=true`；`real_enabled=False`；未打开真实 ENFORCE。
- F9 只 dry-run；工具/总线真实动作默认拒绝；旧提交点有守卫且先于点击。
- 未启动游戏、未发真实总线命令、未真实键鼠/买卖/制造/兑换/领取/上架、未执行 perf_bench。

### 7.4 未完成（BLOCKED/UNKNOWN）

- BLOCKED：真实游戏执行、真实 kill 恢复、真实资产对账、真实 Agent 总线、真实交易、真实 ENFORCE。
- UNKNOWN：watchdog 真实阈值、fsync 掉电语义、真实资产读取口径。

### 7.5 验收命令

- `python tools/stage5e_accept.py`
- `python tools/stage3_accept.py`
- `python tools/stage4_accept.py`
- `python tools/stage5_accept.py`
- 证据：`docs/audit/stage5e_logs/accept_result.json`
