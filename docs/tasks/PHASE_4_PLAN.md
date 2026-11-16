# 阶段 4 计划：业务层收敛（L3）

> 依据：`docs/audit/架构审计_DFAuto_2026-11-15.md` §9 阶段 4；`DFAuto_ROADMAP.md` v1.4；
> `docs/AGENT_OPERATING_PROTOCOL.md`；`DSH_WORK_RULES.md`。
> 授权：人工已接受阶段 3 离线交付并明确授权进入阶段 4（2026-11-15）。
> 边界：**不启动游戏、不进行真实 Agent 输入/买卖/制造/兑换/领取**；仅离线工程实现与测试。

## 1. 目标

把购买/出售/制造/兑换四类业务的**编排、成功判据、提交闸门**收敛到
`src/dfauto/services/{buy,sell,craft,exchange}.py`，同时保留旧入口兼容：

1. 每种业务只有 1 份生产编排实现（旧实现降级为底层 driver，由 `services/compat.py` 适配）；
2. dry-run 执行完整业务流程，**唯一差异是最后提交一步**；
3. 每个提交点：提交前检查 → 隔离提交（单次、不重试）→ 提交后验证 → 失败/未知处理；
4. buy/sell 的 dry-run 路径测试覆盖 100%（trace 实测行覆盖）；
5. 未校准 ROI / 缺失模板 / 无法验证的结果一律返回 `BLOCKED` / `UNKNOWN`，不猜测执行；
6. 不改阶段 3 UI 网络 v3 结构、导航行为、配置、Agent 协议；不删除旧实现。

## 2. 开始前复读

- `DSH_WORK_RULES.md`、`docs/AGENT_OPERATING_PROTOCOL.md`；
- `DFAuto_ROADMAP.md`、`docs/PROJECT_STATE.json`、`docs/RISK_REGISTER.md`；
- `docs/tasks/PHASE_3_PLAN.md` / `PHASE_3_PROGRESS.md`；
- `docs/audit/DFAuto_阶段3_完整实施报告.md`；
- 审计报告 §7 分层、§8 改进项、§9 阶段 4。

## 3. 旧业务实现审计（阶段 4 起点）

| 业务 | 旧入口 | 提交点 | 重复/问题 | 副作用 |
|---|---|---|---|---|
| 购买 | `flows.GameFlows.market_buy` | 确认弹窗「确认/确定」+ 锚点兜底 | 读价/数量/弹窗内联在 150 行方法内；`tools/buy_coolant.py` 另一入口 | 点击、弹窗、截图 `_shots` |
| 出售（批量） | `sellflow.SellFlow.batch_sell`、`submit_listing` | `LIST_BTN`（两处相同按钮） | 两个提交点各自校验；`tools/sell_*.py` 12 个研究/扫描入口 | 点击、ESC、截图 |
| 出售（搜索） | `flows.GameFlows.market_sell` | 「确认上架」+ 锚点兜底 | 与 sellflow 路径重复实现价格输入/回读 | 键盘输入、点击、截图 |
| 制造 | `flows.craft_one`、`claim_from_production` | 制造页主按钮（制造/一键补齐/收货） | 失败返回 `"failed"` 后可能被 `automation.py` 重试（重复提交风险） | 点击、ESC、截图 |
| 兑换 | `flows.buy_department_item` | `click_text("确认")` + `buy_button` 锚点兜底 | 兑换/购买混在一起；**没有独立 dry-run 开关**，`allow` 只在外部调用方 | 点击、弹窗、截图 |
| 公共 | `safety.py` | — | `Safety.acquire()` 0 调用者，未接入动作路径；allow 开关靠调用方传参 | — |

成功判据现状：`flows` 返回字符串（bought/failed/...），`sellflow` 返回 dict + `ok/reason`，
两者无法统一比较/统计；dry-run 语义分散为 `allow=False`、`confirm=False`、`automation.dry_run`
三种。阶段 4 统一为 `ServiceResult` 5 态与 `SubmitGate`。

## 4. 目标结构

```
src/dfauto/services/
├── __init__.py      # get_service / service_names / 导出
├── base.py          # ServiceStatus/ServiceResult/ServiceContext/SubmitGate
├── buy.py           # BuyService：交易行购买
├── sell.py          # SellService：批量上架出售
├── craft.py         # CraftService：制造 + 领取
├── exchange.py      # ExchangeService：部门兑换/购买
└── compat.py        # 唯一允许引用 legacy 的适配层（flows/sellflow → backend）
```

统一接口：

```python
ctx = ServiceContext.build(cfg, safety=..., dry_run=True)     # 默认 dry-run
service = get_service("buy", ctx, backend)
result = service.run(name="冷却液", qty=2, confirm=False)
if result.status is ServiceStatus.DRY_RUN: ...
```

成功判据（由服务统一持有）：

- buy：物品定位成功、单价可读且 > 0、不超过单价/总价上限、确认弹窗总价一致、提交后「购买成功」；
- sell：表单打开、出售数量全选、回读单价 > 0、到手单价 ≥ 策略下限、提交后上架成功；
- craft：设施状态可操作、配方已选中、按钮为「制造」、提交后出现倒计时/中止按钮；
- exchange：物品/价格可读、预算内、确认弹窗金额一致、提交后「获得/兑换成功」。

提交闸门（`SubmitGate.perform`）：

1. `blocked_reason` / `unknown_reason` 优先返回；
2. Safety 停止态（dry-run 也阻断）；
3. dry_run → 直接返回 `dry_run`，**不调用 submit**；
4. 真实路径要求 `confirm=True` + 授权（`safety.allow_market_buy/sell`；
   兑换无该配置，默认**未授权 BLOCKED**），再查 Safety 金额上限；
5. 提交隔离：只调用一次；异常 → `unknown`（结果不确定，不重试）；
6. 提交后验证：`ok` → `ok`；`failed/already` → `failed`；`unknown`/空 → `unknown`。

## 5. 迁移策略（渐进，不删除旧实现）

- 旧 `flows` / `sellflow` / `tools/*` 全部保留，可继续工作（兼容）；
- 服务通过 `services/compat.py` 调用旧模块的**底层原语**（读价、点按、OCR、表单解析），
  不再复制业务编排；旧模块不再新增业务分支；
- 旧入口清单记录在 `compat.LEGACY_ENTRYPOINTS`，验收检查其 canonical 指向 services；
- 阶段 5 监督层完成 Safety 接线与旧入口退役评估后，再决定是否移除旧路径。

## 6. 交付物

| 类别 | 路径 |
|---|---|
| 服务层 | `src/dfauto/services/{__init__,base,buy,sell,craft,exchange,compat}.py` |
| 测试 | `tests/services_fakes.py`、`tests/test_services_{gate,buy_sell,craft_exchange,compat}.py` |
| 覆盖率 | `tools/stage4_coverage.py` → `docs/audit/stage4_logs/coverage.{json,md}` |
| 验收 | `tools/stage4_accept.py` → `docs/audit/stage4_logs/accept_result.json` |
| 文档 | 本计划、`PHASE_4_PROGRESS.md`、ADR-0012/0013、阶段 4 完整实施报告 |
| 状态 | `PROJECT_STATE.json`、`DFAuto_ROADMAP.md`、`RISK_REGISTER.md`、`README.md` |

## 7. 验收标准（对应审计 §9）

1. 每种业务只有 1 份生产编排（服务层）；旧入口兼容且清单可查；
2. dry-run 与实跑差异仅在提交一步（fake backend 调用序列断言）；
3. 每个提交点有提交前/后验证（静态检查 + 单测）；
4. buy/sell dry-run 路径覆盖 100%（trace 行覆盖；全服务模块行覆盖 100%）；
5. 未知/未校准能力显式 `BLOCKED`/`UNKNOWN`（模板缺失、价格不可读、无法验证等单测）；
6. 全量离线回归（阶段 1/2/3 测试 + 新增测试）、依赖边界、SHA256、回滚演练通过；
7. 不修改阶段 3 网络/导航、配置、Agent 协议、旧实现（哈希对比）。 

## 8. 风险与回滚

- 风险：旧直连入口仍可绕过服务闸门（阶段 5 前保留）；真实提交无法在离线环境验证
  → 报告为 `BLOCKED`；提交后验证原语可能不足 → 适配层返回 `unknown`，不猜测成功；
  覆盖率用 trace 行覆盖，不等同分支覆盖（分支矩阵在 PROGRESS 中列出）。
- 回滚：服务层与旧实现并存，删除 `src/dfauto/services/` 与新增测试/工具即可回到阶段 3；
  阶段 4 备份 `_backups/stage4_pre_*` 保存改动前快照，`restore_drill.log` 记录恢复演练。
