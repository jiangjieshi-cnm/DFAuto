# ADR-0017：旧入口治理与提交授权（SubmitAuthority）

- 状态：**提议（阶段 5 规划，待人工审查；未实施）**
- 日期：2026-11-15
- 相关：ADR-0013（渐进迁移）、`PHASE_5_PLAN` §6.1、审计：旧入口/生产调用链、RISK R-42/R-50

## 背景

阶段 4 保留旧入口兼容，但审计确认：生产链仍直调 `flows`（购买/出售/制造/领取），
`services` 无生产调用者；工具（`buy_coolant.py`、`sell_ttv.py`、`sell_verify_one.py`）与
`live_agent/live_drive/live_cli` 总线可绕一切闸门产生真实键鼠/提交。若阶段 5 只新建队列而不
治理旧入口，监督层可被完全绕过。用户要求：不直接删除；分阶段迁移；说明兼容/风险/回滚。

## 决策

1. **唯一生产执行入口**：Supervisor → L3 Services（经 SubmitGate）；旧业务方法降级为
   底层原语（仅 `services/compat.py` 在 gate 内使用）。
2. **提交点注册表**：建立 `SubmitSiteRegistry`（文件:行号、owner、是否需要 gate/token、
   是否允许工具直连）；静态扫描 `src/**` 发现未注册提交原语/文本点击 → 验收失败。
3. **运行时守卫（5E）**：旧提交原语调用前调用 `require_submit_token(kind)`：
   - token 由 Supervisor 在当前 operation 内签发（operation_id+nonce，context-local 单次有效）；
   - 无 token/过期/不匹配 → `BypassBlocked`（SAFETY_CRITICAL），不执行点击；
   - OFF/OBSERVE 不签发真实 token → 旧路径真实提交被拒；dry-run 允许（无真实动作）。
4. **分阶段**：
   - G0 冻结（规划期）：不新增直连提交；登记危险工具（本次仅文档）；
   - G1（5A/5B）：新执行器只用 services；旧 runner 仅 dry-run；注册表+静态测试；
   - G2（5C）：ENFORCE 不启动旧 runner；
   - G3（5E）：守卫落地点（flows/sellflow 提交点、工具提交脚本、GUI 启动路径）；
   - G4（阶段 6 前）：deprecated/退役评估，保留 compat 原语。
5. **兼容**：旧入口签名不删不改（阶段 4 约束）；默认 `legacy_real_allowed=false`；
   工具真实提交默认拒绝；仅在显式 `legacy_unsafe_override`（默认 false、需人工编辑+确认+
   事件记录，不建议）下允许；`live_agent` 被视为测试旁路，生产禁用并监控 bus 写入。
6. **防复发**：导入边界测试（L5 不得 import L0/legacy）、提交注册表检查、代码评审清单、
   `LEGACY_ENTRYPOINTS` 与注册表一致性测试；新增提交点必须登记并由 gate/token 覆盖。

## 备选方案

- A：立即删除旧入口 → 拒绝：破坏 GUI/tools/兼容，违背阶段 4 ADR-0013。
- B：只靠文档/规范 → 拒绝：无法防止误用与未来回归（已有实证：生产链直调）。
- C：只在 Session 层做“是否 dry-run”判断 → 拒绝：无法区分导航点击与真实提交，且旧路径在
  实跑模式仍放行。

## 影响

- 正：从机制上防止绕过；监督层可信；可逐步迁移且可回滚。
- 负：5E 需改 legacy/GUI（爆炸半径大）；需 token 上下文与注册表维护；真实运行前需人工
  重新授权（本阶段 BLOCKED）。
- 回滚：feature flag 关闭守卫回到阶段 4 兼容行为（但默认仍禁止真实旧入口）；文件级备份。
