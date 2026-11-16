# ADR-0013：业务层渐进迁移与旧入口兼容策略

- 状态：已接受（阶段 4）
- 日期：2026-11-15
- 相关：ADR-0012、审计 §9 阶段 4（回滚要求“服务层与旧 flows 并存一个版本”）

## 背景

阶段 4 要求“每种业务只有 1 份实现”，同时要求“保留旧 flows 和工具入口的兼容适配，
采用渐进迁移，不允许一次性删除旧实现”。旧代码同时被 GUI、automation、20+ tools 使用，
一次性替换会引入不可控回归。

## 决策

1. **生产编排唯一化**：业务决策、成功判据、提交闸门只存在于 `services/`；
   旧模块降级为底层动作原语（导航、读价、点按、OCR、表单解析）。
2. **适配层单点**：`services/compat.py` 是唯一允许 import legacy 的 services 文件，
   且 legacy import 放在方法内部（懒加载），保证 `import dfauto.services` 不加载
   flows/sellflow/fastio（测试用子进程验证）。
3. **旧入口全部保留**：`GameFlows.market_buy/market_sell/craft_one/buy_department_item`、
   `SellFlow.batch_sell/submit_listing`、`tools/sell_*`、`tools/buy_coolant.py`、
   `tools/craft_cycle.py` 等不删除、签名不改。清单记录在
   `compat.LEGACY_ENTRYPOINTS`，标注 `role=legacy_driver/tool` 与 canonical 服务。
4. **不强制改道**：阶段 4 不修改旧入口内部实现（避免破坏 GUI/工具）；
   新代码/未来 automation 改调 services。旧直连路径绕过服务闸门的风险
   登记为 S4-U4，阶段 5 监督层接线后再评估退役。
5. **兼容验证**：旧入口签名检查、旧模块哈希与阶段 3 manifest 对比、
   适配映射单测、`services` 导入边界测试。

## 后果

- 正：阶段 4 可离线验收，回滚简单，不影响现有 GUI/tools。
- 负：同一时刻存在“服务路径（有闸门）”与“旧直连路径（无统一闸门）”，
  必须靠文档和阶段 5 计划收敛；真实提交未验证。
