# 阶段 5 实施计划：监督层（L5）

> **状态：规划完成，等待人工授权实施（NOT IMPLEMENTED）。**
> 本文件是设计/规划交付物；当前仓库中**没有任何监督层代码**，`src/dfauto/supervisor/` 不存在。
> 本轮授权（2026-11-15）仅允许只读审计与文档规划：未修改 `src/`、`tools/`、`tests/`、
> `config/config.yaml`、Agent 协议、UI Network、ROI/坐标/模板/运行数据；未启动游戏/Agent，
> 未发送键鼠，未执行真实业务操作，未执行 `tools/perf_bench.py`。
> 结论图例：**PASS** 有实际证据；**FAIL** 已证实不符合要求；**BLOCKED** 权限/条件不足；
> **UNKNOWN** 证据不足，不猜测。

---

## 0. 结论摘要

| 项 | 结论 |
|---|---|
| 阶段 5 现状 | **从零新建**：TaskQueue/Checkpoint/Watchdog/Reconciler/结构化事件日志/操作幂等/持久化安全账本均不存在（PASS：审计有证据） |
| 现有生产执行链 | GUI→AutomationRunner→GameSession→GameFlows：**完全绕过阶段 4 服务层与 SubmitGate**；`services` 无生产调用者（PASS：grep 证据） |
| Safety 现状 | 仅 GUI 内存对象；AutomationRunner 保存 `self.safety` 后**从未使用**；无跨重启预算/次数持久化（PASS：`automation.py:41`、`safety.py:118-130`） |
| 现有“连续失败自停” | **失效**：`automation.py:235` 每趟清零 `_fail_count`，单任务可无限重试（FAIL：代码证据） |
| 旧入口真实提交面 | src 内 9 个提交点 + 3 个工具直连提交 + 总线任意动作通道（PASS：清单见 §7） |
| 资产对账数据源 | 上架 payload/买料清单等“预期值”存在；**余额/交易记录/库存/材料读取实现缺失**；上架数量语义不可靠；交易记录页无真实帧（BLOCKED/UNKNOWN，见 §6.4） |
| 真实环境验证（Agent/GUI/kill 恢复/真实对账） | **BLOCKED**：需单独授权与实机条件 |
| 实施授权 | 本次**不授权**实施；5A–5E 需人工逐段授权（建议顺序见 §9） |

---

## 1. 阶段 5 目标、边界与非目标

### 1.1 目标

让 DFAuto 在长时间运行中始终知道：**当前在做什么、做过什么、哪些提交尚未确认、是否异常、
中断后能否安全恢复**。具体能力：

1. **TaskQueue**：统一任务创建/入队/优先级/依赖/取消/暂停/超时/失败处理/互斥/防重复；串行执行。
2. **Checkpoint**：JSONL 持久化任务、已完成步骤、待验证操作；崩溃后可安全恢复。
3. **Watchdog**：单任务超时、连续失败、重复 UNKNOWN、Agent 失联、窗口丢失、感知异常、
   Safety 停止、人工急停；触发后停止后续操作并 dump 证据。
4. **Reconciler**：提交结果对账（operation-level）+ 资产对账（上架数量/余额/交易记录/库存/材料），
   数据缺失**不得**当作一致；目标保留“每日对账 0 笔差异”，但按证据分级标注 BLOCKED/UNKNOWN。
5. **Structured Event Log**：统一 JSONL 事件日志与证据关联，可回答“今天做了什么/哪些真实提交/
   哪些未验证/为什么停/恢复依据/资产差异归属”。
6. **统一 Safety 记账与提交身份**：run/task/operation 三级身份，提交前检查点、提交中标记、
   提交后结果持久化；预算/次数跨重启不重置；旧直连路径不得绕过。

### 1.2 非目标（阶段 5 不做）

- 不制定经济策略、不做行情预测、不决定制造/交易价格窗口（属于阶段 6）。
- 不提高游戏 UI 操作并发度（**强制单任务串行**，见 §6.1）。
- 不重新实现业务逻辑（继续由 L3 `services/` 负责）；不绕过 `SubmitGate`。
- 不修改阶段 1–4 已验收结论；不把未实现的真实能力写成已实现。

### 1.3 硬约束

- 不启动游戏、不发送真实键鼠/Agent 命令、不执行真实买卖/制造/兑换/领取（规划阶段）。
- 不修改 UI Network/ROI/坐标/模板/Agent 协议；不安装依赖。
- 真实提交只能在未来单独授权后用 Supervisor 路径执行；离线模拟成功 ≠ 实机成功。

---

## 2. 复读与现状审计（证据见 §15）

已复读：`DSH_WORK_RULES.md`、`docs/AGENT_OPERATING_PROTOCOL.md`、`DFAuto_ROADMAP.md`、
`docs/PROJECT_STATE.json`、`docs/RISK_REGISTER.md`、`docs/tasks/PHASE_4_PLAN.md`、
`PHASE_4_PROGRESS.md`、`docs/audit/DFAuto_阶段4_完整实施报告.md`、
ADR-0012/0013、阶段 0–3 的验收与风险记录、审计报告 §7/§8/§9。

### 2.1 现有各层能力（规划可依赖）

| 层 | 现状 | 证据 |
|---|---|---|
| L0 Controller | `Controller` 协议 + Fake/Fast/Legacy 实现 + `health()/metrics()`；生产仍走 GameSession legacy 路径 | `controller/base.py`、`fast.py:223` |
| L1 Perception | 统一 Frame/OCR/缓存/ROI/模板/状态；未校准 ROI 默认拒绝 | `perception.py`、ADR-0005~0008 |
| L2 UI Network | v3 25 节点/48 边；节点 verify fixture 8/unknown 17；边 synthetic 32/unknown 16；`data/edge_stats.jsonl` 0 字节（预留“监督层写”） | `data/ui_network.json`、`uinav.py:337-365` |
| L3 Services | 4 业务服务 + 5 态结果 + SubmitGate；**无生产调用者**；提交后验证不足时 UNKNOWN | `services/*`、§3.1 |
| 计划 | `Plan/CraftOption/MaterialNeed` 已有，但 `_task_queue` 拍平成 `(facility,item)`，丢失数量/材料/耗时/预算 | `models.py:41-94`、`automation.py:93-103` |
| 执行 | 单线程串行；无任务 ID/操作 ID/持久化；失败清单见 §2.3 | `automation.py:141-245` |
| 证据 | `flows.dump`→`logs/*.txt`+`_shots/*.png`；`_shots` 约 2671 文件 1.2GB；无统一事件 schema/索引/轮转 | `flows.py:113-127`、`vision.py:12,83-88` |

### 2.2 阶段 4 遗留治理对象

| 遗留 | 审计现状 | 阶段 5 处理原则 |
|---|---|---|
| 旧入口绕过服务层 | `automation` 直调 `flows.market_buy/market_sell/craft_one/claim_all`；`services` 仅测试调用 | 服务层为唯一执行入口；旧入口降级为原语；分级加守卫（§7） |
| Safety 未统一记账 | 生产链未读 `Safety`；预算只在服务层成功时记账，旧路径不记；把 hourly cap 当单笔上限 | 统一持久化 `SafetyLedger`，在**提交动作底层**记账（§7.2） |
| UNKNOWN 与重复提交 | 无 operation_id/幂等；`flows` 仅靠界面状态“already”避重；重启从头开始 | operation 状态机 + 写前意图 + UNKNOWN 禁止自动重放（§5/§6） |
| 服务提交后验证不足 | `SellFlowBackend.verify_listed` 显式返回 unknown（S4-U3） | UNKNOWN_HOLD + 对账/人工；不得伪造成功 |
| 旧实现保留 | 未删除、签名未改（ADR-0013） | 保留兼容；ENFORCE 下禁止旧路径真实提交 |

### 2.3 已确认的当前缺陷（FAIL/事实）

1. **FAIL — 服务层未接线**：`src/dfauto` 生产模块 0 处 import `services`；`compat.py:302-324`
   的构造函数无调用者；F9 仍走 `AutomationRunner` + `GameFlows`。
2. **FAIL — Safety 未接入执行路径**：`automation.py:41` 保存 `self.safety` 后全文件不再使用；
   实际停止依赖 `_stop`、热键、`GameSession.stopped` 三套独立标志。
3. **FAIL — 连续失败自停失效**：`automation.py:235 self._fail_count = 0` 位于每趟末尾；
   单任务持续失败计数每趟清零，永远到不了阈值（`max_consecutive_failures=3`）。
4. **FAIL — 无任务/操作持久化与幂等**：`grep task_id|operation_id|checkpoint|jsonl` 在 `src/`
   业务层 0 命中；`data/edge_stats.jsonl` 0 字节且无写入者；重启后从零重建任务。
5. **FAIL — 无结构化事件日志**：`src` 无 logging handler/FileHandler；GUI 日志仅 Tk Text
   （1500 行后删前 400）；`flows.dump` 只有失败现场 OCR 文本；无 run/task/op/证据索引。
6. **FAIL — 生产配置处于实跑**：`config/config.yaml` `automation.dry_run: false`（第 43 行），
   而代码默认 `True`；`safety.allow_market_*=false` 只关闭市场买卖，制造/领取仍会真实点击。
   **规划建议（未执行，需人工授权）**：在 5E 完成前将 `automation.dry_run` 设为 `true`。
7. **FAIL — 对账读取实现缺失**：余额/交易记录/库存/材料在 `src` 无 reader；上架数量仅
   `tools/sell_verify_one.py` 原型且语义实测不可靠；`market.*` 9/33 ROI 未校准。
8. **UNKNOWN — 旧工具真实使用历史/当前 Agent 存活**：仓库存在 `live_bus` 历史与 `_shots`
   实机证据，但本次只读审计无法确认进程/总线当前状态；相关结论标 UNKNOWN。

### 2.4 现有基础设施细节（供设计，不重造）

- `Safety`：完整内存限频/预算/急停 API（`safety.py:105-327`），但无持久化、无文件锁；
  `check_action` 仅在非 dry-run 检查花费（`:213`）；`note_spend` 直接记账。
- `Controller.health()`：可作为 Agent 健康探针来源（`fast.py:223`），但生产链未经过 Controller。
- `ServiceResult`：`status/reason/data/evidence/submit/duration_ms` 可直接映射为事件载荷；
  `data.steps` 记录 dry-run/真实步骤（`services/base.py:38-70`）。
- 现有前例可复用：`boot_log.json` 的 `steps[{step,ok,t,detail}]`、`live_bus` JSONL 的
  `{id,ts,cmd,args}`、`ServiceResult.to_dict()`。

---

## 3. 推荐监督层架构（L5）

### 3.1 分层与依赖规则

```
L5 supervisor（新增，规划）：run/task/operation 生命周期、队列、checkpoint、watchdog、reconcile、事件日志
        │ 只通过下列端口调用
        ├── L3 ServiceAdapter → services.{buy,sell,craft,exchange}.run()  （唯一真实提交入口）
        ├── L2 ObservationPort → perception/UI network 只读状态与证据（不点击）
        ├── HealthProbe         → 窗口/前台/Agent/感知/磁盘等只读健康（由集成层注入，L5 不直接 import L0）
        └── EvidenceSource      → 对账读数（阶段 5 先 Fake/离线；真实源 BLOCKED）
L3 services：业务流程、成功判据、SubmitGate、Safety 检查（既有，阶段 5 只加可选 hooks）
L2/L1/L0：动作与感知（既有；L5 不直接调用点击/键鼠）
```

**规则（未来用静态测试强制）**：

1. `src/dfauto/supervisor/**` 不得 import `dfauto.fastio/controller/session/gui/ui_map`；
   仅 `supervisor/runtime_adapters.py`（规划文件）允许**只读**读取 L0/L2 健康/画面，
   且禁止出现 `click/key/wheel/submit` 调用符号。
2. L5 不得直接调用 `flows/sellflow`（legacy）或 `GameSession`；只经 L3 服务。
3. 不允许 L5 重构业务判据；不允许第二套 Safety；不允许第二套任务状态源（单一 journal）。
4. 旧入口只作为 `services/compat.py` 的底层原语；ENFORCE 下直接调用旧提交入口被守卫阻断。
5. 所有提交事件必须由 `SubmitGate` 的 hooks 产生（bottom-of-stack），不在任务层"补记"。

### 3.2 规划目录（未创建）

```
src/dfauto/supervisor/
├── __init__.py
├── models.py           # Run/Task/Operation 数据类与枚举、状态机校验
├── events.py           # 事件类型/原因码/JSON Schema 校验
├── journal.py          # JSONL WAL：append+fsync+CRC+hash chain+repair+rotation
├── store.py            # 物化状态：TaskStore/OperationStore/SafetyLedger，快照/回放
├── queue.py            # TaskQueue：串行、优先级、依赖、互斥、去重、取消/暂停
├── executor.py         # TaskExecutor：task→ServiceAdapter→结果/状态迁移
├── adapter.py          # ServiceAdapter：构造 ServiceContext/SubmitGate（hooks）
├── hooks.py            # SubmitHooks 实现：INTENT/SUBMITTING/结果/验证持久化
├── watchdog.py         # 监控循环、阈值、停止/dump、异常分类
├── reconciler.py       # 操作对账 + 资产对账 + 差异/人工队列
├── safety_ledger.py    # 持久化 SafetyLedger（限额/预留/记账/跨重启）
├── modes.py            # OFF/OBSERVE/ENFORCE、持久化模式、故障降级
├── ports.py            # HealthProbe/ObservationPort/EvidenceSource/Clock Protocol
└── runtime_adapters.py # 由 GUI/CLI 注入的只读健康/感知适配（唯一可触 L0/L2 的文件）
```

### 3.3 与现有系统接口

| 接口 | 提供方 | 用途 | 阶段 5 实施位置 |
|---|---|---|---|
| `services.*.run()` | L3 | 执行业务任务；返回 5 态 | 5A 的 ServiceAdapter |
| `SubmitGate` 可选 hooks | L3（5B 修改） | 提交前持久化 INTENT/SUBMITTING、提交后结果；默认 None 保持阶段 4 行为 | 5B |
| `ServiceResult.to_dict()` | L3 | 事件载荷/证据引用 | 5A |
| `Controller.health()` / 窗口存活 | L0/L1 | 只读健康探针 | 5C `runtime_adapters.py` |
| `Perception`/UI Network 状态 | L1/L2 | 观察当前页面、证据截图 | 5C/5D `ObservationPort` |
| `Safety`/`SafetyLedger` | L5 | 统一限频/预算/急停/持久化 | 5B/5E |
| `flow.dump`/截图 | L1 | 现场证据（复用 `_shots`/`logs`） | 5C 证据打包 |

### 3.4 正确/错误调用链示例

正确（ENFORCE，真实提交）：

```
F9/CLI → SupervisorRuntime.start(plan, mode=enforce, dry_run=false, approved_by=operator)
→ TaskConverter → TaskQueue (持久化) → Executor.claim → ServiceAdapter.build(task)
→ BuyService.run(...) → SubmitGate.perform(hooks=JournalHooks)
→ JournalHooks: INTENT(fsync) → SUBMITTING(fsync) → 一次提交 → 结果/验证(fsync)
→ Executor: Task/Operation 状态迁移 → 事件日志 → Reconciler/Watchdog
```

禁止：

```
GUI/AutomationRunner → GameFlows.market_buy(allow=True) → GameSession.click  （绕过闸门）
任何模块 → live_agent BusClient.send(click/clicktext)                      （绕过一切）
TaskQueue → 旧 flows/craft_one 直调                                      （绕过 L3）
L5 → Controller.click/key                                                 （越层执行）
```

---

## 4. 数据模型

### 4.1 核心实体与字段（规划 schema v1）

| 实体 | 关键字段 | 说明 |
|---|---|---|
| `Run` | `run_id`(ULID), `started_at`, `ended_at`, `mode`(off/observe/enforce), `dry_run`, `operator`, `plan_fingerprint`, `config_snapshot_hash`, `supervisor_version`, `schema_version`, `last_seq`, `state` | 一次受监督运行 |
| `Task` | `task_id`(ULID), `run_id`, `kind`(craft/sell/buy/exchange/claim/reconcile), `payload`(JSON), `priority`, `depends_on`, `mutex_group`, `risk_level`(normal/submit/high), `budget_cost`, `deadline`, `dedupe_key`, `state`, `attempts`, `created_at`, `updated_at` | 可执行单元；不含经济决策 |
| `Operation` | `operation_id`(ULID), `task_id`, `attempt`, `business`, `action`, `idempotency_key`, `payload_hash`, `cost`, `state`, `intent_seq`, `submitting_seq`, `result_seq`, `submit_returned`, `verify_status`, `evidence_refs`, `created_at`, `resolved_at` | **一次不可重复的真实提交**；一个 task 可多次 operation（仅当安全时） |
| `Event` | 见 §6.5 | 唯一事实源（append-only） |
| `Checkpoint` | 快照：`run`, `tasks[]`, `operations[]`, `safety_ledger`, `queue_order`, `mode`, `last_seq`, `snapshot_hash` | 由 journal 回放物化；原子写 |
| `SafetyLedger` | `run_id`, 限额, `reservations[]`, `spends[]`, `actions[]`, `stopped`, `stop_reason`, `unlock_events[]` | 跨重启持久化 |
| `ReconRecord` | `recon_id`, `scope`(operation/asset/daily), `expected`, `observed[]`, `diffs[]`, `status`, `evidence_refs`, `created_at`, `human_status` | 对账结果 |
| `ManualReview` | `review_id`, `run_id`, `task_id/operation_id`, `reason_code`, `detail`, `evidence_refs`, `state`(open/approved/rejected/closed), `decided_by`, `decided_at` | 人工处理队列 |

字段设计理由：所有实体以 `run_id` 聚合；真实提交必须有 `operation_id`（幂等与对账锚点）；
`idempotency_key` 由 `(task_id, attempt, business, action, payload_hash)` 生成并在 INTENT 前持久化；
`evidence_refs` 只存引用+sha256，不把大图写进 journal。

### 4.2 状态机

**TaskState**：

| 状态 | 含义 | 合法进入 | 合法离开 |
|---|---|---|---|
| `PENDING` | 已创建未入队 | 创建 | QUEUED / CANCELLED |
| `QUEUED` | 在队列中 | 入队 | READY / PAUSED / CANCELLED |
| `READY` | 依赖/互斥/前置检查满足 | deps 完成、恢复检查通过 | RUNNING / BLOCKED / CANCELLED |
| `RUNNING` | executor 正在执行 | claim | DONE / FAILED / BLOCKED / UNKNOWN_HOLD / PAUSED |
| `DONE` | 成功且（真实提交时）已验证 | verify ok / 无提交成功 | 终态（可再次入队为新 task） |
| `FAILED` | 确认失败，无未确认副作用 | 业务失败/验证 failed | 终态（策略允许则新 task） |
| `BLOCKED` | 前置条件不满足（未授权/预算/缺数据/安全停止） | 检查拒绝 | 人工解除后新 task；终态 |
| `UNKNOWN_HOLD` | 提交结果不确定 | SUBMITTING/UNKNOWN/持久化失败 | 仅 reconciliation/human 解决后 DONE 或新 task；**禁止自动重放** |
| `CANCELLED` | 用户/看门狗取消（未提交） | 提交前取消 | 终态 |
| `PAUSED` | 暂停，保留进度 | 人工/可恢复异常 | QUEUED/READY（需重新检查）/CANCELLED/UNKNOWN_HOLD |

**OperationState（不可重复提交单元）**：

| 状态 | 含义 | 说明 |
|---|---|---|
| `INTENT` | 提交前意图已持久化 | 必须 fsync 成功 |
| `SUBMITTING` | 提交标记已持久化，动作可能已发出 | 写此标记**之后**才允许底层提交 |
| `SUBMITTED` | 底层提交返回，等待验证 | 结果未持久化前崩溃 → UNKNOWN_HOLD |
| `VERIFIED_OK` | 提交后验证成功 | 终态 |
| `VERIFIED_FAILED` | 提交后验证确认失败 | 终态（可能已产生/未产生副作用，由验证证据决定） |
| `UNKNOWN` | 结果不确定 | 终态（仅快照状态）；需 reconcile 结案 |
| `ABORTED` | INTENT 后、SUBMITTING 前中断 → **证明未提交** | 终态；可安全重新创建新 operation |
| `NOT_EXECUTED_RESOLVED` | reconcile 证明未执行（需人工批准） | 终态；可新建 operation |
| `CANCELLED_PRE_SUBMIT` | 提交前取消 | 终态 |

**RunState**：`STARTING → RUNNING → (PAUSING/STOPPING) → STOPPED_OK | STOPPED_SAFETY |
STOPPED_UNKNOWN | STOPPED_BLOCKED | STOPPED_WATCHDOG | CRASHED → RECOVERING → RUNNING|RECOVERY_HOLD`。

**不变量**：同一 `operation_id` 不会出现两次底层提交；Operation 到达 `SUBMITTING` 后
不允许自动回到 `INTENT`；Task 为 `UNKNOWN_HOLD` 时不得被队列重新 claim；所有状态迁移必须
先写 journal（fsync）再对外可见；非法迁移由状态机校验器拒绝并记录 `STATE_VIOLATION`。

### 4.3 崩溃恢复（核心：写前意图 + 保守 UNKNOWN）

提交顺序（固定）：

```
1. check（Safety/授权/预算/dry-run）              ← 不写游戏
2. append INTENT + fsync                           ← 检查点（提交前）
3. 预算 reservation + fsync
4. append SUBMITTING + fsync                       ← 标记"动作可能发出"
5. submit() 一次                                    ← 唯一真实提交
6. append SUBMIT_RETURNED + fsync
7. verify()（只读）
8. append VERIFIED/UNKNOWN + fsync
9. 提交/退款 reservation + task 状态 + fsync
```

**三个必须覆盖的崩溃场景**：

1. **提交前崩溃**（步骤 1–3 之间）：
   - 无 INTENT：未提交；恢复为 READY，可安全执行（新 operation）。
   - INTENT 有、SUBMITTING 无（步骤 3–4 之间崩溃，含 INTENT 写坏）：
     恢复把该 operation 标 `ABORTED`（**证据：SUBMITTING 标记未持久化 → 未发提交**），
     task 回 READY；新建 operation（新 id）。
2. **提交过程中崩溃**（步骤 4–6 之间）：
   - SUBMITTING 已持久化、无 SUBMIT_RETURNED/结果 → operation `UNKNOWN`，task `UNKNOWN_HOLD`；
     **禁止自动重放**；必须进入对账：只读验证（界面/账本/资产）尽量确认；无法确认则人工。
3. **提交成功但验证结果未持久化**（步骤 6–8 之间崩溃）：
   - 有 SUBMITTING/SUBMITTED、无 VERIFIED → `UNKNOWN_HOLD`；恢复时**允许只读 re-verify**
     （不点击提交），成功→VERIFIED_OK，失败/不可读→继续 UNKNOWN_HOLD/人工。
4. **验证成功但任务状态未持久化**（步骤 8–9 之间）：
   - journal 中已有 VERIFIED_OK → 回放恢复 task=DONE；若只剩不完整写入，按 journal 修复规则
     （丢最后半行）处理；若关键记录损坏且无法证明 → RECOVERY_HOLD。
5. **journal 末尾半行/CRC 错**：丢弃末尾不完整行（备份到 `.corrupt`），回放最后一个有效事件；
   **中段损坏** → 拒绝自动恢复，进入 RECOVERY_HOLD（人工用快照/备份处理）。
6. **重复应用**：事件带 `event_id`/`seq`；恢复从快照 `last_seq` 之后回放，重复事件幂等忽略；
   operation_id 唯一约束防重复提交；重复任务入队按 `dedupe_key` 合并。
7. **多任务共享材料/余额**：串行执行 + resource mutex（`balance`、`inventory:item`、`facility:id`）；
   预算先 reservation 后提交；UNKNOWN 期间 reservation 保留（保守）直到 reconcile；
   不同 resource 的任务也不并行（UI 单前台），互斥用于防语义冲突。
8. **恢复时的安全检查**：恢复前重新加载 config、SafetyLedger、mode、allow 开关、预算；
   若上次非正常停止 → 强制进入 RECOVERY_HOLD/OBSERVE，**真实提交保持禁用**直到人工解锁；
   不允许恢复跳过安全检查直接接着执行。

**事务边界说明**：本地 journal 与游戏服务器之间**不存在原子事务**。因此系统只能保证
"本地决不会在无记录的情况下提交"和"未确认时不重复提交"；**无法**保证"提交一定执行"或
"游戏侧一定成功"。所有无法消除的不确定性必须落为 UNKNOWN_HOLD，由对账/人工收口，
不得用自动重试掩盖。

---

## 5. 五个核心模块设计

### 5.1 TaskQueue

- **串行**：单 executor、单线程处理；理由是游戏只有单个前台 UI，并发点击会引入不可归因的
  误操作；明确**不为性能并发**。
- 队列持久化：入队/出队/状态变化写 journal；启动时由 checkpoint+journal 恢复。
- 优先级：沿用计划元数据（如 `score/profit_per_hour`）作为排序键，高低优先级 FIFO；
  **stage5 不计算经济价值**。
- 依赖：`depends_on` 完成后才 READY；循环依赖拒绝入队；被依赖任务失败→下游 BLOCKED。
- 互斥：`mutex_group`（balance/facility/inventory/item）+ 队列级 resource manager；同一资源在
  SUBMITTING/UNKNOWN 时禁止新任务。
- 防重复：`dedupe_key = hash(kind+business+payload+qty+target)`；队列中已有非终态同键任务则
  拒绝入队（事件记录）；同一 plan 重复生成不重复执行。
- 取消/暂停：QUEUED 可立即取消；RUNNING 取消为协作式（在当前任务提交前检查 stop 标志；
  SUBMITTING 不可取消）；PAUSED 保留队列位置。
- 超时：task deadline 由 Watchdog 监控；到点停止该任务（不自动重试）并 HALT。
- 失败：FAILED 终态；默认**不自动重试真实提交类任务**；仅"无提交/已确认无副作用"且
  `retryable=true` 才允许新 task（新 operation），最大 attempts 配置。
- 危险任务：`risk_level=high` 需 run manifest 显式批准；未知 kind/超大队列拒绝入队。

### 5.2 Checkpoint / 持久化

采用 **append-only JSONL WAL（唯一事实源）+ 周期快照（物化）**，不用内存变量或普通任务状态
做幂等（ADR-0015）。

- 写入时机：每次状态变更、提交 INTENT/SUBMITTING/提交结果/验证结果/预算预留与提交、
  停止/模式变更、对账结果均 append；关键事件 `flush + os.fsync` 后才继续。
- 文件布局（规划）：`data/supervisor/runs/<run_id>/journal.jsonl`、`snapshot-<seq>.json`、
  `run.json`（manifest）、`lock`；全局 `data/supervisor/index.jsonl`（run 索引）、`archive/`。
- 行格式：`{seq, event_id, ts_utc, ts_epoch_ms, ...payload, crc32, prev_hash}`；CRC 覆盖除
  crc 外字段；可选 `prev_hash` 形成 hash chain 防篡改（清史/修复成本已在 ADR 权衡）。
- 防重复应用：`event_id`+`seq`；启动从快照 `last_seq` 回放，忽略已应用事件；operation_id
  UNIQUE；task `dedupe_key` 拒绝重复入队。
- 损坏恢复：末尾半行/CRC 错→截断到最后有效行（原文件另存 `.corrupt-<ts>`）；中段损坏→
  **不做猜测修复**，进入 RECOVERY_HOLD，提示用快照/备份（人工）；
  快照写用 temp+`os.replace` 原子替换；写入前校验磁盘空间。
- 版本迁移：`schema_version` 单调；迁移脚本显式、可回滚；读到更高版本拒绝 ENFORCE
  （降级 OBSERVE/hold），绝不静默降级。
- 单写者：`lock` 文件独占（pid/机器/时间，Windows 文件锁或 O_EXCL）；第二实例只允许
  OBSERVE 只读或拒绝；陈旧锁需人工确认（防止双写 journal）。
- 恢复安全：恢复后先校验 Safety/mode/budget/allow flags；非正常停止强制 hold；恢复事件
  必须写入 journal（`RECOVERY_STARTED`/`RECOVERY_DECIDED`），包含依据与操作者。

### 5.3 Watchdog

监控指标：executor 心跳、任务耗时、operation SUBMITTING 时长、verify 时长、连续 FAILED、
连续 UNKNOWN（提交类）、未知页面次数、Agent 心跳/最近结果时间、游戏窗口存在/前台、
感知状态持续 unknown、journal 写入延迟/错误、磁盘空闲、Safety 停止标志、人工 stop。

异常分类与动作（触发后**优先停止后续操作，不自动换路/重试**）：

| 类别 | 例子 | 动作 |
|---|---|---|
| SAFETY_CRITICAL | 人工 F12、Safety 停止、Agent 失联、窗口丢失、检测到绕过提交、journal 写失败 | 立即停止派发；当前 SUBMITTING 等待/标记 UNKNOWN；dump；RUN=STOPPED_SAFETY |
| HUMAN_REQUIRED | 提交 UNKNOWN、对账 MISMATCH、journal 中段损坏、恢复失败 | 停止；任务 UNKNOWN_HOLD/PAUSED；dump；等待人工 |
| RECOVERABLE | 单次 OCR 失败、未知页面未超阈值、可重读的临时异常 | 暂停当前任务、有限重读；**绝不重试已 SUBMITTING 的提交** |

阈值（规划默认值，**未实测**，实施后必须人工只读校准，不得直接无人值守）：

```yaml
supervisor.watchdog:
  heartbeat_ms: 2000
  task_timeout_s: 300
  submit_marker_timeout_s: 30     # SUBMITTING→结果超时→UNKNOWN_HOLD
  verify_timeout_s: 60
  max_consecutive_task_failures: 3
  max_unknown_screens: 3
  max_unknown_operations: 1        # 任一 UNKNOWN 提交默认 halt
  agent_silence_s: 15
  window_lost_grace_s: 2
  journal_stall_s: 5
  disk_free_min_mb: 512
```

停止后的任务状态：RUNNING→PAUSED/UNKNOWN_HOLD；QUEUED 保持；RUN=STOPPED_*；
人工恢复条件：检查 dump/对账报告，`unlock` 事件（操作者+原因+时间）后才可重新 ENFORCE；
Safety 停止需显式 reset（不能因重启自动解除）。

### 5.4 Reconciler

**两层**：

1. **Operation 对账（P0，先做）**：对 `SUBMITTING/UNKNOWN/SUBMITTED` 操作，用只读证据
   （观察当前页面/账本/列表，未来资产读取）尝试判定 `VERIFIED_OK` / `NOT_EXECUTED_RESOLVED` /
   `UNKNOWN`；只有"证明未执行 + 人工批准"才允许新 operation；否则保持 UNKNOWN_HOLD。
2. **资产对账（P1/Daily）**：对象=上架数量/挂单卡片、余额、交易记录、库存、材料；
   每项记录 expected（来自 operation payload/ledger/plan）、observed（EvidenceSource）、
   captured_at、diff、evidence_refs、status、human_status；目标保留"每日 0 笔差异"，
   但只有数据源可靠时才可判 PASS。

**状态分类（禁止把读不到当一致）**：
`CONSISTENT`（有可靠证据且在容差内）、`MISMATCH`（可靠证据且超容差）、`DATA_MISSING`
（无该数据源/无记录）、`DATA_UNREADABLE`（有界面但读不出）、`DATA_SOURCE_UNRELIABLE`
（如语义不可靠/精度不足）、`UNKNOWN`（证据不足）。后四类**永远不计为一致**。

**数据源现状（本次审计）**：

| 对象 | 现状 | 阶段 5 判定 |
|---|---|---|
| 上架 payload/预期 | `sellflow.FormFields/read_form`、`ServiceResult.submit` 内存值；无持久化 | PASS（设计基线；需先落 journal） |
| 上架数量/挂单卡片 | `sell.left_panel` ROI 已校准、2 张真实帧；左栏卡片锚点在 `sell_page_model.json`；但"上架数量 X/15"实测不随卡片更新，src 无 reader | UNKNOWN（语义）+ BLOCKED（reader 缺失） |
| 余额 | 顶栏真实帧有 184M/183M；无 reader；M 级缩略，184M→183M 实际差约 50.5 万 | BLOCKED（无 reader）且精度不足（只能阈值级） |
| 交易记录 | `tradehall_history` 节点仅有 signature，`frames_real=0`、verify=unknown；仅有 `tools/verify_purchase.py` 原型（无解析/无落盘） | BLOCKED（需人工采帧+B4 标定） |
| 库存 | 出售网格仅"格非空"级，物品模板 5 个；容器 tooltip 件数/容量无 reader；`nav_仓库` 占位 | BLOCKED |
| 材料 | 一键补齐只读总价；制造页仓库数量无 reader | BLOCKED |
| 预期来源 | `data/plan.json`（buy_list/options/slots）、`data/exchanges.json` 限购、`FormFields` | PASS（可作 expected） |

**实施策略**：5D 先实现 framework + FakeEvidenceSource + 只用已可靠数据（如上架 payload 对
左栏卡片的离线 fixture 回放）；真实读取器另立任务，需人工采帧/标定（B4/B5）后才能把资产对账
从 BLOCKED 提升；在此之前**不得声称已实现资产对账**。

差异处理：MISMATCH → 停止受影响资源的新任务、生成 ManualReview、dump 证据；UNKNOWN/
DATA_* → 不阻塞无关任务但禁止对相关资产做新提交（保守）；Daily 报告 JSON+MD（计划路径
`data/supervisor/reports/recon-YYYYMMDD.*`），保留证据引用与人工状态。

### 5.5 Structured Event Log

JSONL（与 journal 同一写者/同一持久化层，避免双写不一致），字段：

| 字段 | 说明 |
|---|---|
| `schema_version`, `event_id`(ULID), `seq`, `ts_utc`, `ts_epoch_ms` | 版本/唯一/顺序/时间（UTC + epoch，跨时区） |
| `run_id`, `task_id`, `operation_id`, `attempt` | 统一执行身份 |
| `event_type` | RUN_STARTED/TASK_*/INTENT/SUBMITTING/SUBMIT_RETURNED/VERIFIED/TASK_DONE/TASK_FAILED/TASK_BLOCKED/TASK_UNKNOWN_HOLD/RECONCILE_*/WATCHDOG_TRIGGERED/RUN_STOPPED/MODE_CHANGED/LEGACY_BYPASS_BLOCKED/JOURNAL_REPAIRED… |
| `module` | supervisor/executor/service/watchdog/reconciler/safety/legacy_guard |
| `prev_state`, `current_state` | 迁移前后（枚举） |
| `mode` | dry_run/real/observe（**dry-run 与真实提交必须可区分**） |
| `submitted` | 是否真实提交过（真实事件必须 true 且带 operation_id） |
| `result` | ok/failed/unknown/blocked/cancelled |
| `reason_code`, `reason_text` | 机器可判定原因码 + 人读说明 |
| `cost`, `currency` | 花费/预算 |
| `duration_ms`, `retry_count` | 性能/重试 |
| `safety_status` | stopped/dry_run/hour_spend/session_spend 快照 |
| `evidence_refs` | `[{kind,path,sha256,captured_at}]`（截图/OCR/对账/配置快照） |
| `prev_event_hash` | 审计链 |
| `parent_event_id` | 事件因果关系 |

设计理由：覆盖用户列出的全部问题；`mode+submitted` 严格区分 dry-run；`reason_code` 支持
统计；`evidence_refs` 把 1.2GB 的证据目录变成可查询引用；`prev_event_hash` 支持篡改检测。

轮转/归档：按日或 64MB 切分；`journal.jsonl`（活跃）+ `archive/YYYY/MM/*.jsonl.gz`；
保留期可配置（默认 90 天）；证据保留期默认 30 天（未对账操作/人工未关闭的证据不得删除）；
磁盘低于阈值→停止真实执行（OBSERVE 仅记录）。损坏处理同 §5.2；日志写失败是
SAFETY_CRITICAL（不得在无日志情况下真实提交）。查询示例（规划 CLI）：
`supervisor report --run latest`、`query --today --real-submits`、`query --unknown`、
`query --diff asset:balance`。

---

## 6. 旧入口治理、Safety 统一记账与模式（关键安全设计）

### 6.1 旧入口清单与治理阶段

审计确认的真实提交入口（详细证据见 §15/阶段 5 审计证据表）：

| # | 入口 | 位置 | 类型 | 治理 |
|---|---|---|---|---|
| 1 | `GameFlows.market_buy` | `flows.py:1111`，提交 1178-1182 | 真实提交 | 降级原语；ENFORCE 禁止直调；经 BuyService |
| 2 | `GameFlows.market_sell` | `flows.py:1189`，提交 1252-1254 | 真实提交 | 同上→SellService |
| 3 | `GameFlows.craft_one` | `flows.py:687`，主按钮 724/730/749 | 真实提交 | 同上→CraftService |
| 4 | `GameFlows.handle_replenish` | `flows.py:634`，点购买 667 | 真实花钱 | 禁止旧路径；只经 BuyService（craft 服务当前已拒绝代买） |
| 5 | `GameFlows.claim_from_production` / `claim_all` | `flows.py:757/884` | 真实提交 | 经 CraftService._claim |
| 6 | `GameFlows.buy_department_item` | `flows.py:839`，确认 876-879 | 真实提交 | 无生产调用；删除候选/降为 ExchangeService 原语 |
| 7 | `SellFlow.batch_sell` | `sellflow.py:420`，`LIST_BTN` 447 | 真实提交 | 仅原语；禁止 CLI 实跑 |
| 8 | `SellFlow.submit_listing` | `sellflow.py:464`，471 | 真实提交 | 保留为唯一出售原语（在 gate 内） |
| 9 | 工具直连提交 | `buy_coolant.py:169`、`sell_ttv.py:133`、`sell_verify_one.py:146`、`sellflow` CLI `:553` | 真实提交 | 默认禁用/须显式 token；ENFORCE 下拒绝 |
| 10 | 总线任意动作 | `live_agent.py:300/80-119`、`live_drive.py:115`、`live_cli.py:28`、`screen_click.py:37` | 任意键鼠 | 测试旁路，生产禁用；监控 bus 写入；未来 agent 侧令牌（阶段 5 外设计） |

治理分阶段（**本次规划不实施**）：

- **G0 冻结（现在）**：不再新增直连提交；建议人工将 `automation.dry_run` 置 true（未执行）；
  文档登记危险工具。
- **G1 接线（5A/5B）**：新执行器只调用 L3 services；旧 AutomationRunner 保持 dry-run；
  静态“提交点注册表”脚本（allowlist + 未注册即失败）加入验收。
- **G2 模式隔离（5C）**：ENFORCE 下不启动旧 runner；GUI 启动路径切换到 Supervisor（5E 前
  可用 CLI/测试入口）。
- **G3 运行时守卫（5E）**：在旧提交原语调用点加 `require_submit_token(kind)`：
  - token 由 Supervisor 在执行 operation 时签发（operation_id+nonce，context-local），
    只能用于该 operation；无 token → `BypassBlocked`（SAFETY_CRITICAL）；
  - `OFF/OBSERVE` 下不签发真实 token → 旧路径真实提交被拒；dry-run 允许（无真实动作）；
  - tools 直连提交脚本：默认拒绝真实提交（除非显式 legacy_unsafe_override 配置 + 人工确认 +
    事件记录；默认 false，不建议开启）。
- **G4 兼容/退役（阶段 6 前）**：旧公开业务方法标记 deprecated；保留 `services/compat.py`
  所需原语；评估删除 `buy_department_item`、`sell_verify_one.py` 等（需人工批准）。
- **防未来绕过**：架构测试扫描 `src/**`（services 之外）是否出现提交原语/提交文本点击；
  新增提交点必须注册（文件:行号/owner/是否经 gate）；L5 导入边界测试；代码评审清单；
  `LEGACY_ENTRYPOINTS` 与 `SubmitSiteRegistry` 保持一致检查。

### 6.2 统一 Safety 记账（SafetyLedger）

- **单一权威**：Supervisor 持有 `SafetyLedger`；`safety.Safety` 降级为视图/兼容 shim；
  不允许第二套限频/预算实现（现有 `GameSession._rate_ok` 在 5E 改为调用 ledger 或删除）。
- **身份**：`run_id/task_id/operation_id/attempt` 贯穿所有事件与记账。
- **限额**：`max_actions_per_minute`、`max_spend_per_hour`（滚动 60min）、
  `max_spend_per_session/run`、可选 `max_spend_per_day`、`max_trades_per_run`、
  `allow_market_buy/sell`、`allow_department_exchange`（当前 config 无，真实提交默认 BLOCKED）。
- **记账规则**：

| 事件 | 动作 |
|---|---|
| 提交前（INTENT） | `reserve(cost)` 持久化；reserve 计入限额（防透支） |
| VERIFIED_OK | `commit(reserve)`（转 spend），`note_action` |
| VERIFIED_FAILED / ABORTED / NOT_EXECUTED_RESOLVED | `release(reserve)`（无花费） |
| UNKNOWN | **保留 reservation**，直到 reconcile/人工；期间禁用相关资源的新提交 |
| 取消（提交前） | release |
| dry-run | 不做真实记账；单独 `dry_run` 事件，不计预算 |
| 恢复/重启 | 从 ledger 重建 reservation/spend/stop/unlock；**不因重启清零** |
| Safety 停止 | 持久化 STOP 事件；重启仍停止；解锁需人工 unlock 事件 |

- **底层记账**：在 `SubmitGate` hooks 内（每次真实提交的唯一通道）记账；旧路径若被允许
  也必须调用同一 ledger（G3 守卫），禁止任务层单独记账。
- 预算语义修正：现有 `automation.py:225/283` 把 hourly cap 当单笔上限的错误在 5E 随旧路径
  退役/改造一并消除。

### 6.3 运行模式 OFF / OBSERVE / ENFORCE

| 模式 | 行为 | 真实提交 |
|---|---|---|
| `OFF` | 监督层不加载；仅允许旧路径 dry-run；**真实模式启动被拒绝** | 禁止 |
| `OBSERVE` | 加载并记录事件/健康/只读对账；不派发任务、不干预队列；不签发真实 token | 禁止（只记录不干预的安全降级） |
| `ENFORCE` | 队列+执行器+checkpoint+watchdog+reconcile 全部生效；唯一允许真实提交的模式 | 需显式 confirm/授权/ledger |

- **默认**：`OFF`（新功能需显式开启；绝不默认进入可实跑状态）。建议实施后默认 `OBSERVE`，
  由人工切换 `ENFORCE`；无论默认值，真实提交都需人工批准与 allow 开关。
- **持久化与启动**：mode 写入 run manifest；启动取 `config.supervisor.mode` 与上次 mode 的
  **较低者**；上次非正常停止 → 强制 `OBSERVE`/`RECOVERY_HOLD`，真实提交禁用；恢复需人工
  `unlock`（事件记录）。
- **禁止自动升级**：任何故障/重启都不能自动进入 ENFORCE；ENFORCE 需要人工操作 + 前置检查
  （管理员、窗口、dry_run=false 显式确认、allow flags、ledger 未停止）。
- **故障降级**：journal 写失败/磁盘不足/看门狗自身异常/Safety 停止 → 立即禁止真实提交并降级
  OBSERVE（记录 `MODE_CHANGED`/`DEGRADED`）；降级**不意味着**放行旧入口。
- **回滚**：`supervisor.enabled=false` 回到阶段 4 行为，但 **OFF 下真实提交仍被拒绝**
  （通过 G3 守卫 / 默认 legacy_real_allowed=false）；删除 supervisor 包 + 关开关即可回滚；
  services 的 hooks 参数默认 None，阶段 4 验收不受影响。

---

## 7. 异常与恢复测试矩阵（规划；全部离线，禁止真实交易）

测试夹具（规划）：`FakeClock`、`FakeJournal`（可注入断电/半行/CRC 错）、`FaultInjector`
（INTENT 前/后、SUBMITTING 前/后、submit 返回后、verify 后、状态持久化前抛异常或 `os._exit`）、
`FakeService`（5 态）、`FakeHealthProbe`、`FakeEvidenceSource`、`FakeController/FakeBackend`
（复用阶段 1–4 fakes）。崩溃用**子进程 + Fake 执行器**模拟，绝不启动游戏/真实 Agent。

| # | 场景 | 输入/注入 | 预期状态 | 继续? | 允许重提? | 人工? | 证据 |
|---|---|---|---|---|---|---|---|
| 1 | 正常任务完成 | Fake 服务 ok | TASK DONE / OP VERIFIED_OK | 是 | 不适用 | 否 | 事件+ledger |
| 2 | 排队后取消 | 入队→取消 | CANCELLED | 是 | 否 | 否 | 事件 |
| 3 | 执行中暂停 | RUNNING→pause | PAUSED | 解锁后 | 否 | 否 | 事件/快照 |
| 4 | 进程被 kill（无提交） | 子进程 kill@INTENT 前 | READY/恢复 | 是 | 是（新 task） | 否 | journal 回放日志 |
| 5 | 提交前崩溃 | kill@INTENT 后/SUBMITTING 前 | OP ABORTED，task READY | 是 | 是（新 op） | 否 | journal/恢复报告 |
| 6 | 提交过程中崩溃 | kill@SUBMITTING 后 | OP UNKNOWN，TASK UNKNOWN_HOLD，RUN STOPPED_UNKNOWN | 否 | **禁止自动** | 视对账 | dump+journal |
| 7 | 提交成功未持久化结果 | kill@submit 返回后 | OP SUBMITTED/UNKNOWN_HOLD；恢复 re-verify 只读 | 恢复后 | 禁止自动 | 视验证 | journal/截图 |
| 8 | UNKNOWN 任务恢复 | 人为造 UNKNOWN | 保持 HOLD；reconcile 可判 NOT_EXECUTED→人工批准→新 op | 限制 | 仅人工批准 | 是 | recon record |
| 9 | 重复任务入队 | 同 dedupe_key 两次 | 第二次拒绝/合并事件 | 是 | 不适用 | 否 | queue 事件 |
| 10 | 同一 operation_id 重复提交 | 重放 SUBMITTING 事件 | 第二次被拒（UNIQUE/状态机） | 是 | 否 | 否 | 拒绝事件 |
| 11 | 连续失败触发停止 | Fake 连续 failed≥3 | RUN STOPPED_WATCHDOG；任务 FAILED/PAUSED | 否 | 否 | 恢复需确认 | dump |
| 12 | 单任务超时 | Fake 卡住>阈值 | 任务 PAUSED，RUN 停止 | 否 | 否 | 是 | dump |
| 13 | Agent 失联 | HealthProbe silence>阈值 | 停止派发；RUN STOPPED_SAFETY | 否 | 否 | 是 | health/事件 |
| 14 | 游戏窗口丢失 | window=False | 停止；UNKNOWN_HOLD（若提交中） | 否 | 否 | 是 | dump |
| 15 | 手动急停 F12 | stop 标志 | STOPPED_SAFETY；不自动恢复 | 否 | 否 | 是 | 事件 |
| 16 | Safety 停止状态下恢复 | stop→restart | 仍停止；真实提交禁用 | 否 | 否 | 解锁 | ledger/事件 |
| 17 | JSONL 损坏 | 截断/CRC 错/中间坏行 | 末尾修复；中段→RECOVERY_HOLD | 视情况 | 否 | 中段是 | 修复日志 |
| 18 | 对账资产差异 | Fake evidence 不一致 | MISMATCH；ManualReview；停相关任务 | 受限 | 否 | 是 | recon/证据 |
| 19 | 对账数据不可读 | Fake DATA_UNREADABLE | 不判一致；不阻塞无关任务；标记 UNKNOWN | 是（无关） | 相关禁用 | 视情况 | recon |
| 20 | 旧入口绕过服务层 | 直接调 flows/工具 | `LEGACY_BYPASS_BLOCKED`；SAFETY_CRITICAL；run 停止 | 否 | 否 | 是 | 拦截事件 |

补充离线属性测试：状态机非法迁移拒绝、幂等回放、预算不变量（spend≤cap、reservation 不丢）、
日志损坏截断、重复入队、多资源互斥、恢复幂等。所有测试只写临时目录/测试数据。

---

## 8. 分阶段实施计划（建议 5A–5E；本次仅规划）

> 依赖顺序：5A 基础 → 5B 持久化/幂等 → 5C 控制/停止 → 5D 对账 → 5E 旧入口/集成（爆炸半径最大，
> 最后做）。每段独立验收/回滚，且不破坏阶段 1–4。5A–5D 不涉及真实 Agent/游戏操作；
> 5E 涉及修改 legacy 提交点/GUI 启动路径，需要单独授权。

### 5A 统一任务模型、状态机、事件日志、串行队列（dry-run 优先）

- 目标：`models/events/journal(基础)/queue/executor/adapter`；Plan→Task（无损）转换；
  services fake/离线 backend 驱动；事件落盘；TaskQueue 串行/去重/取消/暂停。
- 文件：新增 `src/dfauto/supervisor/*`（§3.2 中 5A 子集）、`tests/test_supervisor_*.py`、
  `tools/stage5_accept_5a.py`（规划）；**不修改**既有业务代码。
- 依赖：阶段 4 services 接口。
- 离线测试：正常完成/取消/暂停/重复入队/队列限制/事件 schema/事实日志完整。
- 验收：dry-run 全流程事件可回放；0 真实提交（fake 断言）；阶段 4 全部测试 + 63/63 不变。
- 风险：状态设计过度复杂；缓解：先最小字段、禁止并行。
- 回滚：删除新包/测试/工具；无运行时改动。
- 人工授权：实施授权（不涉真实操作）；真实 Agent：无。

### 5B Checkpoint 持久化、提交 hooks、幂等与 UNKNOWN 恢复

- 目标：JSONL WAL（fsync/CRC/修复/快照/锁/版本）、`SubmitHooks` 注入
  `services/base.py`（可选参数，默认 None）、INTENT/SUBMITTING/结果/验证持久化、
  崩溃恢复、UNKNOWN_HOLD、idempotency_key、预算 reservation。
- 文件：supervisor journal/store/hooks；`services/base.py` 仅加可选 hooks（向后兼容）；
  tests（崩溃注入/恢复矩阵 4-8、10、17）；`tools/stage5_accept_5b.py`。
- 验收：三个崩溃场景恢复正确；同 operation 只提交一次；UNKNOWN 不自动重放；
  阶段 4 验收重跑通过（默认 hooks=None 行为不变）。
- 风险：修改 services/base 影响阶段 4；缓解：hooks 可选+默认无操作+完整回归+feature flag。
- 回滚：hooks 参数默认关闭；删除 journal 目录；恢复阶段 4 文件（备份）。
- 人工授权：修改既有 services 文件需授权；真实操作：无。

### 5C Watchdog、停止/dump、模式与人工解锁

- 目标：watchdog 线程、HealthProbe 适配（只读）、阈值配置、停止分类、证据 dump 包、
  OFF/OBSERVE/ENFORCE 持久化、故障降级、unlock 事件/CLI。
- 文件：supervisor watchdog/modes/runtime_adapters/ports；tests（11-16、20 的守卫部分）；
  `tools/stage5_accept_5c.py`；**不修改 GUI**（先用 CLI/测试入口）。
- 验收：超时/连续失败/失联/窗口丢失/急停/dump；模式不自动升级；断电后重启仍停止。
- 风险：看门狗误杀或本身挂死；缓解：看门狗独立线程+自检心跳；阈值未实测，默认保守并标 UNKNOWN；
  先 OBSERVE 冒烟（需人工授权且不涉真实提交）。
- 回滚：关闭 supervisor 开关；删除新增文件。
- 人工授权：实施 + 阈值确认；真实 Agent：无（health 用 fake/只读）。

### 5D Reconciler（先 operation，后资产框架；真实读数另立）

- 目标：operation 对账（UNKNOWN 收口）+ 资产对账框架（EvidenceSource/ReconRecord/
  ManualReview/日报）；FakeEvidenceSource + 已有 fixture/真实帧离线回放；真实读取器缺口
  显式 BLOCKED。
- 文件：supervisor/reconciler.py、tests、`tools/stage5_accept_5d.py`、fixtures（**只复制/引用**，
  不改 data）。
- 验收：算法在 Fake/固定 fixture 上正确分类 6 种状态；MISMATCH 触发人工队列；不把
  DATA_* 当一致；日报可生成；真实资产对账仍 BLOCKED（如实报告）。
- 风险：对账语义错/误报导致停机；缓解：只对可靠源生效，其余 UNKNOWN；先只读 OBSERVE。
- 回滚：关闭 reconcile 开关；删除新增文件。
- 人工授权：实施；实机读数/新 fixture 采集需授权（BLOCKED 项）。

### 5E 旧入口治理、Safety 统一记账、GUI/自动化集成与最终验收

- 目标：`SubmitSiteRegistry` + `require_submit_token` 守卫；工具直连提交禁用；
  SafetyLedger 接线（gate hooks 底层记账+旧守卫同一账本）；GUI F9 路径改走 Supervisor
  （旧 runner 仅 OFF/dry-run 兼容）；模式/解锁接入；完整验收。
- 文件：supervisor/legacy_guard/safety_ledger/runtime；`flows.py`/`sellflow.py`/工具提交点
  **仅加守卫调用**（需授权）；`gui.py`/`automation.py` 启动适配（需授权）；tests 20/回归。
- 验收：旧入口真实提交被阻断（含工具/总线路径审计）；Safety 跨重启不重置；ENFORCE 全流程
  offline fake 通过；阶段 1–4 全部回归通过；阶段 4 accept 63/63 不变；真实提交仍 BLOCKED。
- 风险：改动面最大、可能破坏 GUI/旧工具；缓解：feature flag 默认关、逐文件小步、兼容测试、
  人工仅在 OBSERVE/dry-run 冒烟；旧工具先告警后禁用。
- 回滚：`supervisor.enabled=false` + `legacy_guard` 开关回退；保留旧文件备份；阶段 4 服务默认
  hooks=None；文档记录每一步。
- 人工授权：**必须单独授权**（涉及旧提交点/GUI/配置）；真实 Agent/游戏：**仍不授权**。

---

## 9. 验收标准（离线 / 实机严格分级）

### 9.1 离线验收（阶段 5 实施后必须全部通过）

| ID | 目标（来自路线图/本计划） | 离线证据 |
|---|---|---|
| O1 | 任务队列/状态机/事件日志 | 单测 + dry-run 全流程事件可回放；状态机非法迁移拒绝 |
| O2 | 进程中断后恢复且**不重复提交** | 子进程 kill 注入 5 个点；fake submit 调用总数=1；恢复报告 |
| O3 | 超时/连续失败自动停止并 dump | fake 卡住/连续失败；RUN 状态、dump 包、证据 |
| O4 | UNKNOWN 不自动重放 + operation 幂等 | UNKNOWN 场景重放被拒；同 operation_id 二次提交被拒 |
| O5 | Checkpoint/JSONL 损坏恢复 | 半行/CRC/中段损坏注入；末尾修复/中段 hold |
| O6 | Safety 跨重启/停止不可绕过 | 重启后预算/停止保持；unlock 事件 |
| O7 | 对账算法（6 状态、不把不可读当一致） | Fake evidence/fixture；日报 JSON/MD |
| O8 | 旧入口治理 | 静态注册表检查 + fake 运行守卫；绕过尝试被拒 |
| O9 | 模式降级/权限 | OFF/OBSERVE 禁止真实提交；ENFORCE 不自动升级 |
| O10 | 阶段 1–4 不回归 | 阶段 4 `stage4_accept.py` 63/63、549 断言保持 |
| O11 | 事件日志可查询/区分 dry-run/真实 | schema 校验 + 查询测试；真实事件带 operation_id |
| O12 | 不产生真实副作用 | 全部测试 fake/临时目录；静态扫描无游戏/键鼠调用 |

**离线模拟 ≠ 实机**：O2 证明的是"fake 提交没有被重复调用、journal 状态正确"，**不是**
"真实游戏没有发生重复提交"。

### 9.2 实机验收（未来单独授权；本次 BLOCKED）

| ID | 目标 | 前置条件 | 当前状态 |
|---|---|---|---|
| R1 | 真实 Agent 只读冒烟 + 窗口/健康探针 | B1 授权、游戏窗口、Agent | BLOCKED |
| R2 | 真实任务中断/恢复且无重复业务提交 | 实机 + 交易记录/资产证据 + 人工在场 | BLOCKED |
| R3 | 超时/连续失败/急停真实自停 + dump | 实机 | BLOCKED |
| R4 | 每日对账与游戏内数据 0 笔差异 | 余额/交易记录/库存/材料 reader + B4/B5 标定 | BLOCKED |
| R5 | 旧入口守卫在真实运行中阻断 | 实机 + 授权 | BLOCKED（且不建议在真实账号上试） |

路线图三条验收保留：①kill 恢复不重复提交（离线 O2；实机 R2 BLOCKED）；②超时/失败自停+dump
（O3；R3 BLOCKED）；③每日对账 0 差异（O7 仅算法；R4 BLOCKED）。**不得把 O2/O7 写成实机通过。**

---

## 10. 配置规划（实施时新增，本次不修改 config）

```yaml
supervisor:
  enabled: false                 # 默认关闭；实施后默认可先 observe
  mode: off                      # off | observe | enforce；启动只降不升
  storage_dir: data/supervisor
  schema_version: 1
  dry_run_default: true
  legacy_real_allowed: false     # 旧入口真实提交默认禁止
  unlock_requires_human: true
  evidence_retention_days: 30
  archive_retention_days: 90
  reconciliation:
    tolerance: {listings: exact, balance: unavailable, trade_records: unavailable,
                inventory: unavailable, materials: unavailable}
  watchdog: { ... §5.3 默认值，全部标注"未实测" ... }
```

实施时需经人工授权修改 `config/config.yaml`；所有阈值标注“未实测假设”，实施后需在只读/OBSERVE
下校准；不得把默认值当作已测参数。

---

## 11. 风险、回滚与降级

关键新增风险（细节写入 `docs/RISK_REGISTER.md` §8）：重复提交（R-37）、journal 半行/损坏
（R-38）、fsync/Windows 文件语义（R-39）、INTENT-SUBMITTING 间隙（R-40）、UNKNOWN 自动重放
（R-41）、旧入口/总线旁路（R-42）、Safety 账本被绕过或重复记账（R-43）、看门狗误触发/失效
（R-44）、模式自动升级（R-45）、日志/证据磁盘增长（R-46）、对账数据不可读被当一致（R-47）、
双实例写 journal（R-48）、恢复后跳过安全检查（R-49）、修改 services/GUI 导致阶段 4 回归（R-50）。

回滚层级：

1. **运行级**：`supervisor.enabled=false` / mode=off → 不启动监督层；真实提交仍被
   `legacy_real_allowed=false` + 守卫阻断（OFF≠放行）。
2. **子阶段级**：5A–5E 各自新增文件/开关独立；5B 的 gate hooks 默认 None；5C/5D 可单独关闭；
   5E 逐提交点守卫可 feature-flag 回退。
3. **代码级**：实施前备份（`_backups/stage5_impl_pre_*`）；services/base 修改前有阶段 4 备份；
   删除 supervisor 包即可回阶段 4；阶段 4 acceptance 重跑证明兼容。
4. **数据级**：journal/快照/事件日志只追加，不原地重写；损坏文件保留 `.corrupt` 副本；
   恢复演练在离线 fixture 上验证（阶段 5 规划提供测试矩阵）。

降级：ENFORCE→OBSERVE（记录/只读）→OFF（不加载）；降级时**立即停止真实提交**；
任何降级不得使旧入口获得真实执行能力。

---

## 12. 需要人工决定的事项（规划交付后）

1. 是否授权按 5A→5E 实施，以及每段是否单独验收/授权？建议逐段。
2. 是否接受 JSONL WAL+快照（ADR-0015）而非 SQLite？是否接受 hash chain 成本？
3. 默认模式选 `off` 还是 `observe`？ENFORCE 是否必须每次人工解锁？
4. 旧入口治理最终策略：5E 后是否禁止旧工具真实提交（含 `live_agent` 总线）？是否删除
   `buy_department_item`、`sell_verify_one.py` 等？
5. 是否授权立即把 `automation.dry_run` 改为 `true`（降低当前实跑风险，需改 config）？
6. 对账范围/容差：余额 M 级缩略是否只做阈值对账？上架数量改用挂单卡片列表？交易记录/
   库存/材料 reader 是否纳入 5D 还是后续阶段（需人工采帧+B4/B5）？
7. 5B 是否允许给 `services/base.py` 增加**向后兼容**的可选 hooks（默认 None）？
8. 证据保留：`_shots` 1.2GB/约 2671 文件的保留策略/轮转是否纳入阶段 5？
9. 是否需要把 5E 的旧入口守卫作为“默认强制”上线（建议是），以及人工 override 的流程？
10. 实机验证（B1/B2/R2/R3/R4）的时机与责任人：需要单独授权与人工在场。

---

## 13. PASS / FAIL / BLOCKED / UNKNOWN（本规划结论）

**PASS（有证据）**

- 阶段 1–4 交付物存在且阶段 4 服务层有完整 SubmitGate/5 态结果（`services/base.py`）。
- 现有生产执行链、旧提交入口、Safety 未接线、失败计数缺陷、无持久化/无事件日志/无对账 reader
  等事实已通过静态审计确认（§2.3、§6.1、§15）。
- 计划可依赖的预期值来源存在：`Plan`、`FormFields`、`buy_list`、`exchanges` 限购。
- 设计满足审计 §9 阶段 5 的五项内容，并给出 20 项离线测试矩阵与 5 个子阶段。

**FAIL（当前实现不满足阶段 5 要求；因阶段 5 未实施，属预期）**

- 任务队列/持久化/检查点/幂等/操作 ID：不存在。
- 看门狗/超时/连续失败自停：不存在且现有失败计数有缺陷。
- 结构化事件日志/Safety 持久化：不存在。
- 生产路径经过 SubmitGate/Safety：不满足（服务层无生产调用者；automation 直连 legacy）。
- 资产对账（5 对象）：4 类无 reader，1 类语义不可靠。

**BLOCKED（权限/条件不足）**

- 真实 Agent/GUI 运行、真实 kill 恢复、真实自停、真实对账/标定、真实旧入口拦截验证。
- 需要游戏窗口/管理员/人工在场的 B1/B2/B4/B5 与 perf 测试。
- 真实“不重复提交”证据（必须有游戏侧/交易记录证据）。

**UNKNOWN（证据不足）**

- 上架数量语义（`X/15` 与挂单卡片不一致）；余额 M 级精度；交易记录页面结构/解析；库存
  盘点精度；Windows fsync/文件锁在该机器上的实际语义；watchdog 阈值真实取值；旧工具真实
  使用历史/当前 Agent 存活；总线外部写入能否可靠检测。

---

## 14. 本次规划工作与证据

- 复读文档：见 §2 列表；只读审计三路（旧入口/调用链、对账数据源、持久化/看门狗基础）+ 直接
  读码核实；所有文件:行号引用见 `docs/audit/stage5_planning/static_audit.md`。
- 未修改 `src/`、`tools/`、`tests/`、`config/`、`data/`：与阶段 4 验收 manifest 比对结果为
  0 changed / 0 added / 0 removed（`docs/audit/stage5_planning/baseline_hashes.json`）。
- 文档备份：`_backups/stage5_planning_pre_<timestamp>/`（PROJECT_STATE/ROADMAP/RISK/README
  原始副本）；新增文档清单/hash 见 `docs/audit/stage5_planning/planning_manifest.txt`。
- 未运行测试/脚本/游戏/Agent；未执行 `perf_bench.py`；未写 Agent 总线。

## 15. 相关文档

- `docs/tasks/PHASE_5_PROGRESS.md`（规划进度/决策/BLOCKED）
- `docs/decisions/ADR-0014~0019`（分层、持久化、幂等、旧入口、模式、Safety 账本）
- `docs/audit/DFAuto_阶段5_规划与架构审计报告.md`（最终报告）
- 阶段 4 证据：`docs/tasks/PHASE_4_PLAN.md`、`PHASE_4_PROGRESS.md`、
  `docs/audit/DFAuto_阶段4_完整实施报告.md`、`docs/audit/stage4_logs/`


---

## 16. 实际进度（2026-11-15，追加记录，不改变原规划目标）

用户授权 5A+5B+5C+5D 一并分步离线实现，5E 仅代码审计/改造设计/离线测试准备。
实际完成：

- **5A**：`supervisor/{models,events,journal,queue,converter,adapter,executor,runtime}.py`；
  203 条新增测试中的 5A 部分全部通过；运行时强制 dry_run，零真实提交。
- **5B**：`checkpoint.py`（JSONL WAL+CRC+hash chain+fsync+快照+修复）、`hooks.py`、
  `services/base.py` 可选 hooks（默认 None，阶段 4 回归 63/63 保持）；崩溃子进程 3 点恢复测试。
- **5C**：`modes.py`/`watchdog.py`（OFF/OBSERVE/ENFORCE、启动只降不升、人工解锁、
  watchdog 分类/dump）；阈值仍为未实测假设。
- **5D**：`reconciler.py`（6 状态、不可读≠一致、日报、人工队列；真实读取器仍 BLOCKED）。
- **5E（未接线）**：`legacy_guard.py` 令牌/注册表 + 离线测试；`PHASE_5E_INTEGRATION_PLAN.md`、
  ADR-0021；未修改 flows/sellflow/tools/gui/automation/config，未接管 GUI/未封锁旧链路。
- 证据与报告：`docs/audit/DFAuto_阶段5A-5D_离线实施报告.md`、`docs/audit/stage5a_logs/`。
