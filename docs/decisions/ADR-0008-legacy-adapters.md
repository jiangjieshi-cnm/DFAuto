# ADR-0008：旧接口与 legacy 兼容适配策略（阶段 2）

- 状态：已采纳（2026-11-15，阶段 2）
- 相关：`templates.py`、`fastio.py`、`uinav.py`、`session.py`、`ui_map.py`、`tools/*`

## 背景

阶段 2 要求"旧 GUI 仍可运行（LegacySessionController + 兼容 adapter）"，
同时"业务模块不再直接创建 OCR/模板引擎"。这两个目标需要在不改旧 flows/gui 的前提下
完成统一：20+ tools 依赖 `FastAgentIO`/`AgentIO`/`Templates` 的签名与返回格式。

## 选择

- 保留旧类与签名，内部改为**薄壳委托** Perception：
  - `fastio.FastAgentIO`：L0 委托 Controller（阶段 1）；OCR 委托 `Perception.ocr`（dict 兼容），
    模板委托 `Perception.match_raw`；`_FastEngine` 保留兼容壳，`_ensure()` 返回
    Perception 引擎单例（审计/bench 脚本继续可用）；
  - `uinav.AgentIO`：`cap()` 改走 `Perception.ocr(roi="full")`（显式整帧），
    `Navigator.locate` 委托 `Perception.state_from_lines`（分类器单一实现）；
  - `templates.Templates`：保留构造/`match/find/detect_actions` API，
    `match()` 内部每尺度调用 `Perception.match_raw`；
  - `vision.Template.find`：同样委托 `Perception.match_raw`；
  - `session.GameSession`：默认 OCR 实例改为 `perception.legacy_ocr()`（进程单例），
    仍走旧 `Ocr`（legacy 路径），`ui_map.SCREENS` 保持 legacy 适配；
  - `gui.py`/`app.py`：环境自检用 `perception.legacy_ocr()`，不再新建 `Ocr()`。
- `ui_map.SCREENS` 降级：数据快照到 `data/state_screens.json`；新代码用
  `Perception.state_from_lines`（ui_network 驱动）；`ui_map.classify` 仅 legacy 使用。

## 备选方案

1. 让 tools 全部改用 Perception 新 API：改动面大、阶段 2 禁止扩大重构，弃用；
2. 保留各处独立引擎只做"接口统一"：无法消除重复初始化/双 OCR，弃用；
3. 让旧 GUI 改用新感知链：需重写 flows/session，风险高，弃用（阶段 4 再收敛）。

## 理由

- 签名不变保证 20+ tools 与旧 GUI 的调用不断裂（兼容测试覆盖）；
- 识别实际执行仍统一到 Perception（引擎单例、ROI/模板入口唯一），达成"统一调用链"；
- legacy 路径保留旧 `Ocr`，旧 GUI 行为不变；新旧差异被测试与文档显式记录。

## 影响

- 业务模块直接 OCR/模板调用 = 0（验收 grep 证据），但仍存在 legacy 全帧调用
  （`session.read`，属旧栈兼容范围）；
- `data/ui_map.yaml` 若存在仍会覆盖 legacy SCREENS（保持旧行为）；
- 阶段 4 业务收敛时再统一新旧两条路径（届时删除 legacy adapter）。
