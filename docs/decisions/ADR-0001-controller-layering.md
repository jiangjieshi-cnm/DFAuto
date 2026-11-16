# ADR-0001：Controller 协议与三后端分层（L0）

- 状态：已采纳（2026-11-15，阶段 1）
- 相关：`src/dfauto/controller/{base,fast,legacy,fake}.py`

## 背景

架构审计（§9 阶段 1）要求引入统一执行层抽象，消除 `src → tools/live_cli` 反向依赖、
双栈（legacy winio 直连 vs 提权 Agent 文件总线）各自为政的问题。M1 已完成协议定义与
总线收口；阶段 1 需要补齐真实后端实现。

## 选择

- `Controller` 协议（`base.py`）只定义 7 个 L0 能力：
  `capture / click / key / wheel / foreground / health / metrics`；
- 三种实现：
  - `FastAgentController`：提权 Agent 后端，`screen_cap`+客户区裁剪、`screen_click`、
    `key`、`wheel`、本地窗口置前回退 Agent `cap`；
  - `LegacySessionController`：包装旧 `GameSession`（winio 直连），不改旧栈；
  - `FakeController`：内存帧/动作记录，供离线测试；
- 语义约定：坐标归一化 0~1；`capture()` 返回客户区 BGR ndarray，失败抛
  `ControllerError`；`wait` 表示动作后至少等待时长；`health()` 为只读调用（不发命令）；
  `metrics()` 仅统计本控制器调用。

## 备选方案

1. 抽象基类（ABC）+ 强制继承：旧类需改继承关系，侵入大，弃用；
2. 让旧 `GameSession` 直接实现协议（改 session.py）：阶段 1 禁止改业务模块，弃用；
3. 仅 Fast 后端、不给 legacy 适配：审计要求旧 GUI/旧 Session 能通过统一接口继续运行，弃用。

## 理由

- `typing.Protocol` 结构化类型对旧代码零侵入，`isinstance` 检查可用；
- 三后端共享契约测试（`tests/test_controller_contract.py`），行为差异只出现在
  允许的底层差异（命令通道/错误语义，见 ADR-0002/0003）；
- health 只读设计避免"健康检查本身产生副作用/误触输入"。

## 影响

- 新代码可依赖 `Controller` 编程，旧 tools 仍用 `FastAgentIO`/`AgentIO` 兼容 facade；
- 真实后端行为的实机验证仍需人工（阶段 1 标记 BLOCKED）；
- 后续 FastAgentIO/AgentIO 的协议适配以本 ADR 为准（见 ADR-0002）。
