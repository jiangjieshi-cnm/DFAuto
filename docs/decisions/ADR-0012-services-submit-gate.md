# ADR-0012：L3 业务服务层统一接口与提交闸门

- 状态：已接受（阶段 4）
- 日期：2026-11-15
- 相关：ADR-0013（迁移策略）、审计 §9 阶段 4

## 背景

旧业务实现（`flows.market_buy/market_sell/craft_one/buy_department_item`、
`sellflow.batch_sell/submit_listing`）各自内联导航、读价、提交和成功判断：
返回字符串或 dict 不一致；dry-run 语义分散（`allow`/`confirm`/`automation.dry_run`）；
提交点没有统一的“提交前检查 + 隔离提交 + 提交后验证”；`Safety` 未接入动作路径。
多入口（`tools/sell_*` 等）难以审计。

## 决策

1. 新增 `src/dfauto/services/` 作为 L3 业务层；四类业务各一个服务：
   `BuyService`、`SellService`、`CraftService`、`ExchangeService`。
2. 统一结果对象 `ServiceResult`：`business/action/status/reason/data/evidence/submit/duration_ms`；
   状态 5 态 `ok / dry_run / blocked / unknown / failed`。
3. 统一上下文 `ServiceContext`：注入 cfg、`SubmitGate`、dry-run、perception、logger；
   **默认 dry_run=True**。
4. 所有提交动作必须经 `SubmitGate.perform`：
   - 提交前：Safety 停止态（dry-run 也检查）、dry_run 短路、真实路径要求
     `confirm=True` + 业务授权（buy/sell 读 `safety.allow_market_*`；exchange 无配置
     → 默认未授权）、Safety 金额上限；
   - 提交：隔离调用一次，异常 → `UNKNOWN`，不重试；
   - 提交后：调用 verify，`ok`→OK；`failed/already`→FAILED；`unknown/空`→UNKNOWN。
5. 服务只负责编排与成功判据，底层 IO/OCR/点击由注入 backend 提供；
   生产 backend 由 `services/compat.py` 适配旧模块原语。
6. 未知/未校准/无法验证一律显式 `BLOCKED`/`UNKNOWN`，禁止猜测执行。

## 后果

- 正：单一编排入口，dry-run 与实跑共享代码路径；提交风险集中到一个闸门；结果可统计。
- 负：真实提交后验证依赖旧原语，不足时只能返回 UNKNOWN（如实记录）；
  旧直连入口仍存在，阶段 4 不强制改道（阶段 5 退役评估）。
- 回滚：删除 `services/` 与新增测试/工具即可；旧实现与配置未改。
