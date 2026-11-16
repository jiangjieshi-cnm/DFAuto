# ADR-0003：LegacySessionController 适配与错误语义

- 状态：已采纳（2026-11-15，阶段 1）
- 相关：`src/dfauto/controller/legacy.py`、`src/dfauto/session.py`

## 背景

审计 §9 阶段 1 要求旧 GUI / 旧 Session 能通过统一接口继续运行；同时禁止在阶段 1
修改 `flows/gui/session/automation` 等业务模块。旧 `GameSession` 已有完整能力
（`shot/click_norm/press/scroll/read/classify/...`），但错误语义和动作细节与
FastAgent 后端不同（限频、抖动、dry_run、SessionError、前台策略）。

## 选择

- `LegacySessionController(session=None, *, cfg, win, dry_run)` 只做**包装**：
  - `capture()` = `session.shot().img`；失败统一包装为 `ControllerError`；
  - `click/key/wheel` = `session.click_norm/press/scroll`，参数原样透传；
    `SessionError` **原样透传**（与旧 flows 的异常处理约定一致），同时记录 `last_error`；
  - `foreground()` = `session.win.foreground()/is_foreground()`（必要时 `ensure_window`）；
  - `health()`：`agent_alive=None`（旧栈无 Agent），返回窗口存活/前台/dry_run；
  - 支持注入假 session（测试离线），不传时延迟导入 `GameSession`。
- **不修改** `session.py` / `gui.py` / `automation.py` / `flows.py`（哈希对比验证 0 变化）。

## 备选方案

1. 让 GUI/flows 改用 Controller：阶段 4 才做，阶段 1 禁止，弃用；
2. 在 Controller 内吞掉 SessionError 转 ControllerError：会破坏旧 flows 既有错误处理，
   弃用；仅 capture 统一为 ControllerError（读取失败语义更明确）；
3. 直接改 GameSession 实现协议：侵入业务模块，弃用。

## 理由

- 阶段 1 的目标是"可共存"，不是"替换旧栈"；包装模式风险最低、可随时删除；
- 错误语义差异被显式记录（ADR + 契约测试 + health），不隐藏；
- 注入式构造让测试不需要真实窗口/OCR。

## 影响

- 新代码可通过 Controller 驱动旧路径，为阶段 4 业务收敛提供接缝；
- 两种后端动作速度/等待策略仍不同（旧栈有随机延迟、限频、dry_run），
  统一属阶段 4 范围；
- 旧 GUI 实跑验证标 BLOCKED（本次只做导入 smoke）。
