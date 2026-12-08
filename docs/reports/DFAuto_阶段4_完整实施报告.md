# DFAuto 阶段 4 完整实施报告：业务层收敛（L3）

> 日期：2026-11-15；范围：`DFAuto_ROADMAP.md` v1.4 阶段 4；
> 依据：审计报告 §9 阶段 4；人工授权（接受阶段 3 离线交付后）。
> 安全边界：未启动游戏、未发送任何真实键鼠/Agent 命令、未执行买卖/制造/兑换/领取。

## 1. 结论摘要

| 项 | 结果 |
|---|---|
| 服务层（`services/{buy,sell,craft,exchange}.py` + base/compat） | **PASS** |
| 统一接口/成功判据/提交闸门 | **PASS** |
| dry-run 与实跑差异仅提交一步 | **PASS**（fake backend 调用序列断言） |
| 每个提交点提交前/后验证 | **PASS**（单测 + 静态检查） |
| buy/sell dry-run 路径覆盖率 100% | **PASS**（trace 实测；全服务模块 100%） |
| 旧入口兼容（保留、签名/哈希不变） | **PASS** |
| 全量离线回归 + 依赖边界 + SHA256 + 回滚演练 | **PASS**（见验收结果） |
| 真实 Agent / GUI / 真实点击 / 真实提交验证 | **BLOCKED**（未授权，保持 BLOCKED） |
| 真实上架成功验证原语缺失 | **UNKNOWN**（适配层返回 unknown，不伪造） |
| 旧直连入口仍可绕过服务闸门 | **UNKNOWN**（兼容保留，阶段 5 退役评估） |
| 失败项（FAIL） | 无：63/63 checks 全部通过 |

阶段 4 结论：**离线验收通过（63/63 checks，549 断言）**；真实运行相关项保持 BLOCKED/UNKNOWN，不得改写为通过。

## 2. 交付物

- `src/dfauto/services/__init__.py`、`base.py`（5 态结果/上下文/提交闸门）、
  `buy.py`、`sell.py`、`craft.py`、`exchange.py`、`compat.py`（旧 driver 适配 + 入口清单）；
- `tests/services_fakes.py`、`tests/test_services_gate.py`、
  `tests/test_services_buy_sell.py`、`tests/test_services_craft_exchange.py`、
  `tests/test_services_compat.py`（共 196 断言）；
- `tools/stage4_coverage.py`（trace 覆盖率）、`tools/stage4_accept.py`（一键验收）；
- 文档：`PHASE_4_PLAN.md`、`PHASE_4_PROGRESS.md`、ADR-0012/0013、本报告；
  证据：`docs/audit/stage4_logs/`。

## 3. 审计结论（旧实现 → 服务）

| 业务 | 旧实现/重复入口 | 收敛后 |
|---|---|---|
| 购买 | `flows.market_buy`、`tools/buy_coolant.py` | `services.buy.BuyService`（唯一编排） |
| 出售 | `sellflow.batch_sell`/`submit_listing`、`flows.market_sell`、12 个 `tools/sell_*` | `services.sell.SellService`（唯一编排） |
| 制造/领取 | `flows.craft_one`/`claim_from_production`、automation 任务、`tools/craft_*` | `services.craft.CraftService` |
| 兑换 | `flows.buy_department_item` | `services.exchange.ExchangeService` |

旧实现未删除、签名未改；`compat.LEGACY_ENTRYPOINTS` 记录映射。重复的提交点
（`LIST_BTN` 两处、确认弹窗/锚点兜底、制造主按钮）在服务层统一为一次
`SubmitGate.perform`；价格/数量/全选等成功判据集中到服务。

## 4. 安全与正确性设计

1. **默认 dry-run**：服务上下文默认 dry_run=True；真实提交需显式 `dry_run=False` +
   `confirm=True` + 授权开关；兑换无授权配置 → 默认 BLOCKED。
2. **提交隔离**：每个提交点单次调用；异常 → `UNKNOWN`，不自动重试
   （消除旧 `craft_one` 失败被重试的重复提交风险）。
3. **提交前后验证**：提交前核对读价/全选/预算/弹窗总价/设施状态；提交后验证
   成功文本/按钮/倒计时；无法验证 → `UNKNOWN`。
4. **未校准/未知显式化**：模板缺失、ROI 未校准、价格不可读、状态未知一律
   `UNKNOWN`/`BLOCKED`，不猜测坐标/价格。
5. **Safety 接入**：闸门检查 Safety 停止态（dry-run 也阻断）与金额上限，
   真实成功后才记账；旧直连路径的 Safety 接线留待阶段 5（S4-U5）。

## 5. 验收证据

| 证据 | 路径 | 结果 |
|---|---|---|
| 一键验收 | `docs/audit/stage4_logs/accept_result.json` | **PASS 63/63 checks，549 断言** |
| 覆盖率 | `docs/audit/stage4_logs/coverage.{json,md}` | base/buy/sell/craft/exchange 100% |
| 全量回归 | `stage4_logs/regression_stage3.log` | 阶段 1/2/3 19 脚本 353 断言通过；新增 196 断言通过 |
| 依赖边界 | `stage4_logs/static_checks.log` | services 不导入 L0/legacy（compat 懒加载） |
| 哈希清单 | `stage4_logs/sha256_manifest_{before,after}.txt`、`sha256_diff.md` | 旧文件未变（对齐阶段3 manifest/core_hashes），新增文件已记录 |
| 回滚演练 | `stage4_logs/restore_drill.log` | 备份→破坏→恢复→哈希一致 |
| 安全证据 | `stage4_logs/safety_evidence.log` | 未执行游戏/Agent/perf_bench，配置未改 |

## 6. 未闭环项（保持原状态）

| ID | 项 | 状态 | 说明 |
|---|---|---|---|
| S4-U1 | 真实 Agent / Legacy GUI / 真实点击 | **BLOCKED** | 未授权；B1/B2 由人工安排 |
| S4-U2 | 真实购买/上架/制造/兑换成功验证 | **BLOCKED** | 无离线证据 |
| S4-U3 | 上架成功 OCR 原语缺失 | **UNKNOWN** | 适配层返回 unknown |
| S4-U4 | 旧直连入口绕过闸门 | **UNKNOWN** | 兼容保留；阶段 5 评估 |
| S4-U5 | Safety 未覆盖旧直连路径 | **BLOCKED** | 阶段 5 监督层 |
| S4-U6 | trace 行覆盖非形式化分支覆盖 | 已注明 | 以分支矩阵补充 |
| 阶段 3 遗留 | 每边 ≥3 真实帧 6/48 等 | 保持 NOT MET/BLOCKED/UNKNOWN | 不修改历史结论 |

## 7. 风险与回滚

新增风险 R-31..R-36 见 `docs/RISK_REGISTER.md` §7。回滚：
阶段 4 备份 `_backups/stage4_pre_*`；删除 `src/dfauto/services/` + 新增 tests/tools/docs
即可回到阶段 3 状态；旧实现、配置、网络数据均未改动（哈希证明）。

## 8. 下一步

停止，等待人工审查。**不启动阶段 5/6**；阶段 5 需人工另行授权，且需先决定
B1/B2/B3 实机验证与旧入口退役策略。
