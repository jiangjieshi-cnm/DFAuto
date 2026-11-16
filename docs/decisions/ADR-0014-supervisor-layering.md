# ADR-0014：监督层（L5）分层边界与唯一执行入口

- 状态：**提议（阶段 5 规划，待人工审查；未实施）**
- 日期：2026-11-15
- 相关：ADR-0001~0013、阶段 5 审计 §2/§6、`docs/tasks/PHASE_5_PLAN.md` §3

## 背景

阶段 1–4 已形成 L0 Controller、L1 Perception、L2 UI Network、L3 Services 分层；但生产链
（`automation.py`/`gui.py`）仍直接使用 `GameSession + GameFlows`，阶段 4 服务层无生产调用者。
阶段 5 若直接让 L5 调用 Controller/legacy，会让提交绕过 SubmitGate，违背阶段 4 的安全结论。
同时 L5 需要窗口/Agent/感知等**只读**状态，不能因此越层执行。

## 决策

1. 新增 `src/dfauto/supervisor/` 作为 L5；L5 只做生命周期、队列、持久化、看门狗、对账、日志，
   **不重新实现业务逻辑**。
2. L5 调用边界（唯一入口）：
   - 业务执行：`ServiceAdapter → services.{buy,sell,craft,exchange}.run()`；
   - 只读感知：`ObservationPort`（L2/L1）与 `EvidenceSource`（对账读数）；
   - 只读健康：`HealthProbe`（窗口/前台/Agent/感知/磁盘），由集成层注入；
   - 持久化：`journal/store`（L5 内部）。
3. L5 禁止直接 import/调用 `fastio`、`controller`、`session`、`gui`、`ui_map`、`flows`、`sellflow`；
   唯一例外规划为 `supervisor/runtime_adapters.py`，仅做**只读**探针，禁止出现
   `click/key/wheel/submit` 符号（静态测试强制）。
4. 单一任务/操作状态源：仅 `journal+snapshot` 物化状态；禁止 GUI/automation 各自维护任务状态。
5. 唯一 Safety：L5 的 `SafetyLedger` 为权威；`safety.Safety` 降级为视图/兼容层（ADR-0019）。
6. 阶段 4 的 `services/base.py` 仅允许增加**可选、默认无操作**的 SubmitHooks（5B），
   保证默认行为与阶段 4 acceptance 完全一致。

## 备选方案

- A：L5 直接调用 L0 Controller（最少改动）→ 拒绝：绕过 L3/SubmitGate，重演阶段 4 前的风险。
- B：L5 调用 legacy flows/sellflow（复用现有）→ 拒绝：绕过业务判据/闸门/结果 5 态。
- C：把监督逻辑塞进 automation.py → 拒绝：难以独立测试/回滚，且 GUI 与执行耦合。

## 影响

- 正：提交唯一入口、可测试、可替换、可回滚；L5 可离线用 FakeService/FakeProbe 全量测试。
- 负：需要 ServiceAdapter 与端口适配层；旧路径在 5E 前仍需守卫（无法一步消除）。
- 回滚：删除 supervisor 包/开关即可；不修改阶段 1–4 的数据与协议。
