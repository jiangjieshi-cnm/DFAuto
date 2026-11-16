# ADR-0002：FastAgentIO / AgentIO 适配策略（compat facade，不重写旧栈）

- 状态：已采纳（2026-11-15，阶段 1）
- 相关：`src/dfauto/fastio.py`、`src/dfauto/uinav.py`、`src/dfauto/controller/fast.py`

## 背景

审计 §9 阶段 1 要求 `FastAgentIO` / `uinav.AgentIO` 改为实现 `Controller` 协议，
同时要求"现有 tools 与 legacy GUI 仍可运行"。这两个类被 20+ 个 tools 仓库脚本使用
（`io.click(x, y, 1.8)`、`io.shot()`、`io.ocr(...)`、`nav.io.click(...)` 等），
公共签名或语义变化会直接造成调用断裂。

## 选择

1. `FastAgentController` 作为唯一 L0 实现（ADR-0001）；
2. `FastAgentIO` 保留全部公共 API，L0 方法**委托**给内部 Controller：
   - `shot()` → `controller.capture()`（保存/失败返回 None 的旧语义保留）；
   - `click/key/wheel/refresh_rect/ensure_rect/is_foreground/ensure_foreground/force_foreground` 委托；
   - OCR/模板/像素/差分/`settle`/`timings`/`summary` 仍留在本类（属 L1，阶段 2 再收口）；
   - 新增 `capture/foreground/health/metrics` 使其实例满足 `Controller` 协议；
3. `uinav.AgentIO` 保留 `cap/click/double_click/key/wheel`（导航专用命令语义不变，
   仍用 Agent 内部 `cap`/`click` 命令以保证旧导航行为不变），仅新增
   `capture/foreground/health/metrics` 四个协议方法，按需委托同一个 FastAgentController。

## 备选方案

1. 把 AgentIO 的 click 也统一改为 `screen_click`：更快，但会改变导航实测行为/时序，
   阶段 1 不允许（风险高于收益），弃用；
2. 重写 fastio 为薄壳 + 独立 OCR 类：属阶段 2 Perception 改造，越界，弃用；
3. 让 tools 直接改用 Controller：20+ 脚本改动、破坏兼容，阶段 4 再收敛，弃用。

## 理由

- 命令集合/参数/超时与旧 fastio 逐项一致（`tests/test_adapter_compat.py` 命令序列断言），
  因此真实链路延迟不因抽象层增加而劣化（不新增总线往返）；
- 公共签名用 `inspect.signature` 快照断言，防止后续无意破坏；
- `Capture` 语义统一为客户区 BGR；AgentIO 原有 `cap()` 保持"截图+OCR"旧语义，
  两者差异在文档与测试中明确区分。

## 影响

- 旧 tools/导航调用零改动即可运行；FastAgentIO 内部重复的 L0 逻辑被删除（委托 Controller）；
- AgentIO 仍有两条鼠标命令路径（旧 `click` vs 新 `capture` 等），属兼容期有意保留，
  计划阶段 4 业务收敛时统一；
- 真实 Agent 行为需人工复测（BLOCKED 项 B1/B3，见 `docs/tasks/PHASE_1_PROGRESS.md`）。
