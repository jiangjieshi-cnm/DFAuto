# PHASE_1_PROGRESS.md — 阶段 1 执行进度

- 最后更新：2026-11-15 16:20（阶段 1 收尾）
- 计划：`docs/tasks/PHASE_1_PLAN.md`；正式依据：审计 §9 阶段 1
- 状态标记：✅ 完成 ｜ 🔄 进行中 ｜ ⬜ 待处理 ｜ ⚠️ UNKNOWN ｜ ⛔ BLOCKED

## 1. 子任务进度

| # | 子任务 | 状态 | 证据/说明 |
|---|---|---|---|
| M1 | 总线收口 + Controller 协议 + Fake + 测试 | ✅ | `docs/audit/DFAuto_阶段1_M1_实施报告.md`；119 断言（70+22+27） |
| S1 | 协作体系文档（协议/计划/进度/ADR/状态/风险） | ✅ | `docs/AGENT_OPERATING_PROTOCOL.md`、`docs/decisions/ADR-0001~0004`、`docs/PROJECT_STATE.json`、`docs/RISK_REGISTER.md` |
| S2 | `controller/fast.py` FastAgentController | ✅ | 实现协议 7 方法；`tests/test_fast_controller.py` 27 断言；无副作用的 health（只读 state/window） |
| S3 | `controller/legacy.py` LegacySessionController | ✅ | 包装 GameSession 不改旧栈；`tests/test_legacy_controller.py` 15 断言 |
| S4 | FastAgentIO/AgentIO 协议适配与语义统一 | ✅ | FastAgentIO L0 委托 Controller（OCR/模板保留）；AgentIO 增加 capture/foreground/health/metrics；见 ADR-0002 |
| S5 | 测试体系（契约/兼容/导航离线试点） | ✅ | `tests/test_controller_contract.py` 23 断言、`tests/test_adapter_compat.py` 21 断言 |
| S6 | 一键验收 + 性能代理 + SHA256 + 恢复演练 | ✅ | `tools/stage1_accept.py` 22/22 PASS；`tools/stage1_perf.py`；`docs/audit/stage1_logs/{sha256_diff.md,restore_drill.log}` |
| S7 | 路线图/状态/风险/完整实施报告 | ✅ | `DFAuto_ROADMAP.md` §2/§3/§6；`docs/audit/DFAuto_阶段1_完整实施报告.md` |

## 2. 最近一次成功验证

- 时间：2026-11-15 16:15（Asia/Shanghai）
- 命令：`python tools/stage1_accept.py`
- 结果：**22/22 checks PASS；13 个测试脚本共 205 条断言通过**
- 记录：`docs/audit/stage1_logs/accept_result.json`、`stage1_accept_log.txt`
- 关键子项：
  - 7 旧回归 70/70；M1 bus 22/22、fake 27/27；新增 fast 27/27、legacy 15/15、contract 23/23、adapter 21/21
  - `src` 无 live_cli/tools 反向依赖；`_audit_graph.py` 与阶段 0 基线一致
  - `config.yaml`、`data/ui_network.json` SHA256 未变
  - Controller 性能代理 PASS（点击绝对开销 ~2.3µs；截图 −13.6%；命令序列 screen_cap→screen_click→key→wheel）

## 3. 恢复位置（回滚/恢复入口）

| 用途 | 位置 | 说明 |
|---|---|---|
| 阶段 1 前备份 | `_backups/stage1_pre_20261115_160609/` | 11 个将修改文件 + SHA256；本次恢复演练用它恢复 `fastio.py` 成功 |
| 阶段 1 后快照 | `_backups/stage1_post_20261115_161510/` | 16 个阶段 1 文件 + SHA256 |
| 阶段 0 兜底快照 | `_backups/stage0_20261115_144119/DFAuto_stage0_snapshot.zip` | 253 文件全量 |
| 修改前后哈希 | `docs/audit/stage1_logs/sha256_manifest_before.txt` / `_after.txt` / `sha256_diff.md` | 143→151 文件；修改 6、新增 8、删除 0 |
| 恢复演练记录 | `docs/audit/stage1_logs/restore_drill.log` | 单文件（fastio.py）恢复 → 导入 → 回归 21/21 |

## 4. UNKNOWN

| # | 项 | 说明 |
|---|---|---|
| U1 | 真实 Agent 端到端往返延迟/返回结构 | 需 agent 空闲 + 游戏窗口 + 用户授权；本次未发送任何真实命令（commands.jsonl 最后写入仍为 13:08:53） |
| U2 | 真实窗口下 `screen_click`/`key`/`wheel` 的行为差异 | 与旧 fastio 命令参数逐项一致（命令序列测试），但未经实机复测 |
| U3 | 旧 GUI 交互式实际运行 | 只做导入 smoke；GUI 启动属需要人工审查的 D 类测试 |
| U4 | `AgentIO.capture` 与旧 `cap` 的客户区差异 | 新方法走 FastAgentController（客户区裁剪），旧 `cap` 走 Agent 内部截图；未实机对比 |

## 5. BLOCKED（需人工/授权，禁止伪称通过）

| # | 项 | 阻塞原因 | 人工验证步骤 |
|---|---|---|---|
| B1 | Agent 只读冒烟（`status`/`screen_cap`） | 需用户在场/授权且游戏窗口存在（当前 `winio.find_game_window()` 返回 None） | 1) 启动游戏并确保窗口可见；2) `python tools/live_cli.py status`；3) `python -c "from dfauto.controller import FastAgentController; print(FastAgentController().health())"`；4) 确认 `agent_alive=True`、`window_ok=True`、无任何输入命令 |
| B2 | legacy GUI 实际运行 | GUI 启动/自动化属 D 类；本次仅导入 smoke（`import dfauto.gui` OK） | 1) 游戏窗口可见；2) `python app.py`；3) 观察日志/干跑按钮（不要开启真实提交）；4) 记录截图与日志 |
| B3 | 真实截图/点击延迟对比 | 同上（需真实 Agent 命令） | 1) 用 `tools/perf_bench.py`（旧工具）在游戏窗口下测 `FastAgentIO.shot/click`；2) 与阶段 0 基线（截图 ~410ms 链路、OCR 数值见阶段 0 报告 §5）对比；3) 记录 P50/P95 |
| B4 | 真实游戏内业务流程回归 | 禁止游戏内资产操作 | 由用户按业务流程手动验证（本阶段未做任何游戏内操作） |

## 6. 进行中 / 待处理

- 无进行中项。阶段 1 已按用户要求停止，等待人工审查与阶段 2 授权。
- 已知后续（不属于本阶段）：阶段 2 Perception 抽象、阶段 1.5/3.5 可选拆分（未经授权不得开始）。
