# 阶段 4 进度与证据：业务层收敛（L3）

> 状态：**离线完成（offline_verified）**；真实提交/真实 Agent/游戏内验证 **BLOCKED**（未授权）。
> 本文件只记录事实与证据，不修改阶段 3 历史结论（每边 ≥3 真实帧 NOT MET 等保持原样）。

## 1. 时间线

| 步骤 | 内容 | 结果 |
|---|---|---|
| 1 | 复读规则/路线图/状态/风险/阶段 3 报告与计划 | 完成 |
| 2 | 审计 buy/sell/craft/exchange 旧实现、提交点、副作用、重复入口 | 完成，见 PHASE_4_PLAN §3 |
| 3 | 制定计划与 ADR-0012/0013 | 完成 |
| 4 | 实现 `services/` 公共层 + 四业务服务 | 完成 |
| 5 | 实现 `compat.py` 旧 driver 适配（不删除旧入口） | 完成 |
| 6 | 离线测试：提交闸门、四业务 dry-run/实跑分支、兼容层 | 196 断言全过 |
| 7 | trace 覆盖率实测：base/buy/sell/craft/exchange **100%** | `stage4_logs/coverage.*` |
| 8 | 全量回归 + 依赖边界 + SHA256 + 回滚演练 | **PASS：63/63 checks, 549 断言** |
| 9 | 更新状态/路线图/风险/README + 阶段 4 报告 | 完成 |

## 1.1 最终验收

- 命令：`python tools/stage4_accept.py`
- 结果：**PASS 63/63 checks，549 test assertions**（新增 196 + 回归 353）
- 证据：`docs/audit/stage4_logs/accept_result.json`、`regression_stage3.log`、
  `coverage.json`、`sha256_manifest_{before,after}.txt`、`restore_drill.log`
- 备份：`_backups/stage4_post_20261115_201053/`（快照 + manifest）；改动前基线为阶段 3 备份

## 2. 关键决策

1. **服务层是唯一生产编排**：业务决策、成功判据、闸门在 `services/`；旧 `flows/sellflow`
   只作为底层原语（ADR-0012/0013）。
2. **默认 dry-run**：`ServiceContext.build()` 默认 `dry_run=True`，即使 `config.automation.dry_run=false`
   也必须显式构造真实上下文并 `confirm=True`，且授权开关打开。
3. **真实提交单次不重试**：提交抛异常 = 结果不确定 → `UNKNOWN`，绝不再点一次（旧
   `craft_one` 失败后可能被 automation 重试的重复提交风险在服务层消除）。
4. **兑换真实提交默认 BLOCKED**：config 无 `safety.allow_department_exchange`，未授权不猜。
5. **提交后验证不足时返回 UNKNOWN**：如 `SellFlowBackend.verify_listed` 没有上架成功 OCR
   原语，返回 `unknown`，报告 `UNKNOWN`，不伪造成功。
6. **旧入口兼容保留**：`flows.market_buy/market_sell/craft_one/buy_department_item`、
   `sellflow.batch_sell/submit_listing`、`tools/sell_*` 未改动；阶段 5 再评估退役。

## 3. 统一结果状态

| 状态 | 含义 | 是否算成功 |
|---|---|---|
| `ok` | 真实提交且提交后验证通过 | 是 |
| `dry_run` | 完整流程已执行，提交被闸门拦截 | 是（演练） |
| `blocked` | 提交前检查拒绝（未授权/未 confirm/预算/材料/未校准策略） | 否 |
| `unknown` | 无法读取/无法验证/提交后结果不确定 | 否 |
| `failed` | 业务判据失败或提交后验证失败 | 否 |

## 4. 提交点清单（全部经 `SubmitGate.perform`）

| 业务 | 服务方法 | 提交动作 | 提交前 | 提交后 |
|---|---|---|---|---|
| buy | `BuyService.run` | 确认弹窗「确认/确定」 | 单价/总价上限 + 弹窗总价一致 + 闸门 | `购买成功` 文本 → ok/unknown |
| sell | `SellService.run` | `submit_listing(confirm=True)`（LIST_BTN） | 全选/单价/到手价下限 + 表单仍在 + 闸门 | 适配层 unknown（无 OCR 原语） |
| craft | `CraftService.run` | 制造页主按钮 `click_action` | 设施状态/配方/按钮类型 + 闸门 | 倒计时变化/中止按钮 |
| craft | `CraftService._claim` | 领取按钮 | 设施可领取 + 闸门 | 领取结果 |
| exchange | `ExchangeService.run` | 确认兑换弹窗 | 价格/预算/弹窗金额 + 闸门 | `获得/兑换成功` |

静态检查：`services/` 中所有 `submit=` 只作为 `gate.perform` 参数出现；没有直接调用
backend 提交方法的代码（`stage4_accept.py` 检查）。

## 5. 测试与覆盖证据

- 新增测试（全部离线 fake，无 IO/点击）：
  - `tests/test_services_gate.py`：38 断言 —— 闸门语义、结果对象、上下文；
  - `tests/test_services_buy_sell.py`：63 断言 —— buy/sell dry-run 全流程、实跑分支、未知/失败；
  - `tests/test_services_craft_exchange.py`：57 断言 —— 制造/领取/兑换、闸门分支；
  - `tests/test_services_compat.py`：38 断言 —— 旧入口签名、适配映射、导入边界。
- dry-run vs 实跑：fake backend 调用序列断言“实跑 = dry-run + 提交 + 验证”，
  dry-run 的清理（取消弹窗/关闭表单）单独标注，不属于业务差异。
- 覆盖率（`tools/stage4_coverage.py`，trace 行覆盖，**实测**）：

| 模块 | 覆盖率 |
|---|---|
| `services/base.py` | 100% (248/248) |
| `services/buy.py` | 100% (140/140) |
| `services/sell.py` | 100% (126/126) |
| `services/craft.py` | 100% (155/155) |
| `services/exchange.py` | 100% (136/136) |

证据：`docs/audit/stage4_logs/coverage.json`、`coverage.md`。

## 6. dry-run 分支矩阵（buy/sell）

| 分支 | 测试 |
|---|---|
| 正常定位/读价/准备订单（不提交） | `test_buy_dryrun_happy` |
| dry-run 与实跑仅差提交 | `test_buy_dryrun_vs_real_only_submit` |
| 模板缺失/未校准 → UNKNOWN | `test_buy_blocked_and_unknown`、`test_sell_unknown_and_failed` |
| 未找到/导航失败 → FAILED | 同上 |
| 价格不可读 → UNKNOWN | 同上 |
| 超单价/总价预算 → BLOCKED | `test_buy_blocked_and_unknown` |
| 弹窗未出现/总价不一致 → FAILED | 同上 |
| 未 confirm/未授权 → BLOCKED | `test_buy_submit_gate_paths`、`test_sell_submit_gate_paths` |
| 提交异常 → UNKNOWN 不重试 | 同上 |
| 验证 failed/unknown → FAILED/UNKNOWN | 同上 |
| 全选/单价/到手价下限判据 | `test_sell_unknown_and_failed` |
| 清理异常不影响主结果 | `test_buy_invalid_and_cleanup`、`test_sell_unknown_and_failed` |

## 7. 修改文件

- 新增：`src/dfauto/services/`（7 文件）、`tests/services_fakes.py`、
  `tests/test_services_*.py`（4 文件）、`tools/stage4_coverage.py`、`tools/stage4_accept.py`、
  `docs/tasks/PHASE_4_PLAN.md`、本文件、`docs/decisions/ADR-0012/0013`、
  `docs/audit/DFAuto_阶段4_完整实施报告.md`、`docs/audit/stage4_logs/`。
- 修改：`docs/PROJECT_STATE.json`、`DFAuto_ROADMAP.md`、`docs/RISK_REGISTER.md`、`README.md`。
- **未修改**：`src/dfauto/flows.py`、`sellflow.py`、`automation.py`、`safety.py`、
  `config/config.yaml`、`tools/live_agent.py`、`tools/perf_bench.py`、阶段 3 网络/导航/数据
  （以阶段 3 manifest 哈希对比证明）。

## 8. 未闭环 / 需人工

| ID | 项 | 状态 |
|---|---|---|
| S4-U1 | 真实 Agent / Legacy GUI / 真实点击/提交 | **BLOCKED**（未授权，禁止实机） |
| S4-U2 | 真实上架/购买/制造/兑换的成功验证 | **BLOCKED**（无离线证据，适配层只能 unknown） |
| S4-U3 | `SellFlowBackend.verify_listed` 无 OCR 原语 | **UNKNOWN**（阶段 5 补感知原语或人工确认） |
| S4-U4 | 旧入口可绕过服务闸门 | **UNKNOWN**（兼容保留；阶段 5 退役评估） |
| S4-U5 | Safety 记账只接在服务层，旧直连路径未接 | **BLOCKED**（阶段 5 监督层） |
| S4-U6 | trace 行覆盖 ≠ 分支覆盖 | 已用分支矩阵补充，仍非形式化分支覆盖 |
