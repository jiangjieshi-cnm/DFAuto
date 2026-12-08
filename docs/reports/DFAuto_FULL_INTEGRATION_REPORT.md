# DFAuto 整机集成与自动化验证报告

- 日期：2026-11-17 13:11–13:45（Asia/Shanghai）
- 项目：`D:\DELL\Documents\DFAuto`
- 环境：Windows 11 10.0.26200、Python 3.12.4、真实《三角洲行动》客户端
  `DeltaForceClient-Win64-Shipping.exe`（PID 189952）
- 边界：未进行真实购买、出售、制造提交、兑换提交；未进入对局；未修改游戏资产。

## 1. 结论摘要

| 项 | 状态 | 证据 |
|---|---|---|
| 完整链路（Planner→Scheduler→Supervisor→TaskQueue→ServiceAdapter→Service→Controller→Perception→State→Result→Checkpoint） | **REAL_DRY_RUN 打通** | 真实 960×540：15/15；真实 1920×1080：16/16 |
| 真实 Controller/Perception/StateGraph | **PASS** | 真实游戏只读 23/23；1920 只读 7/7 |
| 真实 1920×1080 | **PASS**（本次实测） | 客户区精确 1920×1080，OCR/ROI/模板/状态通过；测试后恢复 960×540 |
| 真实提交（买/卖/制造/兑换） | **BLOCKED（未授权、主动不执行）** | dry-run 闸门 `submitted=false`，任务因材料不足 blocked |
| Buy/Sell/Exchange 真实端到端 | **NOT_RUN**（安全边界） | 代码接线与离线服务测试已通过；未做真实资产动作 |
| 异常中断恢复 | **离线 PASS；真实 kill/重启 NOT_RUN** | 真实链路 WAL/snapshot/recovery 事件通过；真实进程 kill 未执行 |
| Debug Console | **已有真实只读观察；任务进度页未新增（PARTIAL）** | 截图/OCR/ROI/State/UNKNOWN/live/日志；任务进度在主 GUI |
| EXE | **已更新 v0.1.5** | `dist/DFAuto/DFAuto.exe`，`--version`/`--selftest` exit 0 |
| 全量回归 | **49/49 PASS，1182 断言** | 见 §8 |

> 说明：真实链路任务是 **dry-run**，会真实导航/截图/OCR，但 SubmitGate 不提交；
> 本次 craft 任务最终 `blocked`（材料不足），不是“制造成功”。不把 dry-run 结果冒充真实资产成功。

## 2. 完整执行闭环

生产接线位置：

- `src/dfauto/gui_supervisor.py`：F9 → `SupervisorRuntime` → Services；真实 backend 由
  `services.compat` 包装 `GameFlows`/`SellFlow`。
- `src/dfauto/supervisor/adapter.py`：`ServiceAdapter` 只调 Services，强制 dry-run。
- `src/dfauto/supervisor/runtime.py`：TaskQueue、CheckpointStore/WAL、hooks、SafetyLedger。
- `src/dfauto/services/{buy,sell,craft,exchange}.py`：业务编排与 SubmitGate。
- `src/dfauto/services/compat.py`：唯一 legacy driver 适配层。
- `GameFlows`/`GameSession`/`Perception`/`StateGraph`：真实 Controller/Perception。

本次真实验证链路（Craft）：

```text
build_plan(quotes, real recipes)
  → scheduler.build_task_batch
  → SupervisorRuntime.create(real ServiceAdapter, dry_run=True)
  → TaskQueue → TaskExecutor → CraftService
  → GameFlowsCraftBackend → GameFlows → GameSession(dry_run=False, 仅允许导航)
  → Perception.ocr/StateGraph/recognize_page
  → dry-run SubmitGate（不点制造）
  → AdapterOutcome(blocked/dry_run) → Checkpoint WAL/snapshot
```

真实任务结果：`blocked`，原因“材料不足（未开启自动补齐材料，需人工处理）”；这证明
设施打开、配方选择、状态读取、材料核对、提交闸门和结果回传均真实执行；没有提交。
证据：`docs/testing/full_chain/20261117_131927/result.json`（960×540，15/15）、
`docs/testing/full_chain/20261117_132155/result.json`（1920×1080，16/16）。

## 3. 真实游戏测试结果

| 探针 | 结果 | 内容 |
|---|---|---|
| `docs/testing/real_game_readonly.py` | **23/23 PASS** | 真实窗口、3 帧 OCR、状态稳定、ROI 33（24 校准/9 未校准）、模板、GameSession 读路径 |
| `docs/testing/real_1920_probe.py` | **7/7 PASS** | 客户区精确 1920×1080、1920 截图/OCR/状态/ROI/模板；测试后恢复 960×540 |
| `docs/testing/full_chain_real.py`（960） | **15/15 PASS** | Planner/Scheduler/Runtime/Service/真实导航/感知/checkpoint |
| `docs/testing/full_chain_real.py 1920x1080` | **16/16 PASS** | 同上，1920 真实环境；含 resize/restore 检查 |

安全计数：真实资产提交 0；真实购买/出售/制造/兑换提交 0；未进入对局；所有业务提交
`submitted=false`，`skipped_real_submit=true`。

## 4. Business 覆盖

| 业务 | 代码接线 | 离线测试 | 真实端到端 |
|---|---|---|---|
| Craft | `GameFlowsCraftBackend` 已接 | `test_services_craft_exchange` 57/57 | **REAL_DRY_RUN**（本次，任务 blocked 于材料不足） |
| Buy | `GameFlowsBuyBackend` 已接 | `test_services_buy_sell` 63/63 | **NOT_RUN**（避免真实购买） |
| Sell | `SellFlowBackend` 已接 | `test_services_buy_sell` 63/63 | **NOT_RUN**（避免真实上架） |
| Exchange | `GameFlowsExchangeBackend` 已接 | `test_services_craft_exchange` 57/57 | **NOT_RUN**（避免真实兑换） |

本次只选择 Craft 做真实 dry-run：Craft 的 dry-run 在选配方/读状态/材料检查后由闸门拦截，
不点“制造”；Buy/Sell/Exchange 的 dry-run 仍会打开确认弹窗再取消，风险更高，按用户
“不得进行不可逆资产变更”的要求未执行，不伪造真实通过。

## 5. 异常恢复 / 结果验证 / 对账

- 真实链路创建 `journal.wal.jsonl` + `snapshot.json`；WAL 事件包含
  `recovery_started → recovery_completed → run_started → ... → run_stopped`，
  `needs_human=false`，无重复提交。
- dry-run 结果由 `AdapterOutcome` 回传，任务状态 `blocked`；没有把“未知”当成成功。
- 真实进程 kill / 断电 / 重启恢复 **NOT_RUN**（需要可控 kill 窗口，本轮未破坏游戏进程）。
- 真实资产对账 **NOT_RUN**（无真实资产变更；没有可对账的真实成交）。
- 离线监督层恢复/对账测试保持通过：`test_supervisor_checkpoint` 34、
  `test_supervisor_reconciler` 26、`test_stage5e_*` 等。

## 6. Debug Console

已具备（本次真实游戏下仍只读）：

- 实时截图、OCR 框/坐标、ROI 可视化、State/UNKNOWN/evidence、日志、live、暂停/继续；
- 单次截图/识别、模板扫描、手动 ROI（仅内存/`data/debug_rois.json`）、保存证据；
- 主 GUI“打开调试窗口”入口（源码模式）。

未完成（PARTIAL）：Debug Console **没有新增任务队列进度/错误页**；任务进度仍在主 GUI
日志和 Supervisor 事件中。观测真实截图/识别/状态已满足，但“任务进度”一项不冒充完成。

## 7. EXE 与版本

- 版本统一：`src/dfauto/__init__.py` 与 `config/config.yaml` 均为 **0.1.5**。
- EXE：`dist/DFAuto/DFAuto.exe`，7,797,277 bytes，
  SHA256 `EB7C3C0D5154FF185BD01EF2BA541205B563F3EBCD07E09BA3F8ED94C254634C`。
- `--version` exit 0（DFAuto v0.1.5）；`--selftest` exit 0，0 失败；3 个 ONNX 模型存在。
- 构建：`tools/build_exe.py --no-verify` 后手工执行 `--version/--selftest`。

## 8. 全量测试

- 全量：**49/49 脚本 PASS，1182 断言**（`docs/testing/logs/offline_suite_summary.json`，
  2026-11-17T13:37 左右完成；`test_e2e_mock` 395.3s，全部通过）。
- 修复后定向：`test_services_compat` 38/38、`test_services_buy_sell` 63/63、
  `test_services_craft_exchange` 57/57、`test_services_gate` 45/45、
  `test_stage5e_runtime_gui` 27/27。
- 新增真实探针不在离线套件内（需要游戏窗口），单独记录于 §3。

## 9. 本轮修复

1. `services.compat.GameFlowsCraftBackend.read_state`：生产页未选配方时主按钮 OCR 为
   `unknown`，原逻辑直接返回 UNKNOWN 卡死；改为页面分类为 `production` 时按 `idle`
   继续选配方。真实链路由此从 `unknown_hold` 变为可完成材料检查并 blocked。
2. 版本 0.1.4 → 0.1.5；EXE 重建。

## 10. BLOCKED / NOT_RUN

- 真实购买/出售/制造提交/兑换提交：**BLOCKED**（用户禁止不可逆资产变更；开关关闭）。
- Buy/Sell/Exchange 真实端到端：**NOT_RUN**（安全边界）。
- 真实进程 kill/重启恢复、真实资产对账：**NOT_RUN**。
- Debug Console 任务进度页：**PARTIAL/NOT_DONE**。
- 全自动连续多任务、真实资金预算、长时间稳定性：**NOT_RUN**。

## 11. Git / 回滚点

- 本轮验收提交与标签 `full-integration-20261117` 指向同一提交（
  `feat(integration): real dry-run full chain, 1920 probe, EXE v0.1.5`）。
- 本轮回滚锚点：`_backups/full_integration_20261117_133837/`（17 文件 + SHA256 全匹配）。
- 版本：0.1.5；EXE 产物在 `dist/`（gitignore，不提交二进制）。
- 既有回滚点：`post-phase6-economy-20261117`、`_backups/phase6_economy_20261117_123924/`。
- 本轮新增证据目录：`docs/testing/full_chain/`、`docs/testing/real_1920/`、
  `docs/testing/real_game/20261117_131220/`。
