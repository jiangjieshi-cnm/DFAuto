# DFAuto 阶段 1 准入建议：Controller 抽象最小改造

- 编制日期：2026-11-15（阶段 0 完成后）
- 依据：`DSH_WORK_RULES.md`、`docs/audit/架构审计_DFAuto_2026-11-15.md`、`docs/audit/DFAuto_阶段0_工程冻结报告.md`
- 性质：**建议书**。本文件不代表改造已开始；阶段 1 须经用户确认后执行。

---

## 1. 阶段 1 范围（最小 Controller 抽象）

**目标**：在不改变任何业务行为、不触碰旧 GUI/业务模块、不改变 Agent 协议的前提下，
把"文件总线客户端 + 动作原语"从 `tools/` 收口到 `src/dfauto/controller/`，并引入 Controller 协议与离线 Fake 实现，
为后续 L0/L1 解耦打地基。

**范围内（只做这些）**：
1. 新建 `src/dfauto/controller/`：
   - `bus.py`：从 `tools/live_cli.py` **原样迁移** `send()` / `_next_id()` / `_agent_alive()` 逻辑（行为不变）；
   - `base.py`：`Controller` 协议（`capture / click / key / wheel / foreground / health / metrics`）；
   - `fake.py`：`FakeController` / `FakeBus`（离线测试用，不涉及游戏）；
   - `__init__.py`：导出。
2. `tools/live_cli.py` 改为**薄壳**：从 `dfauto.controller.bus` 导入实现，保留 CLI 行为与参数。
3. `src/dfauto/fastio.py`、`src/dfauto/uinav.py` 的 import 改为 `dfauto.controller.bus`；
   删除 `sys.path` 对 `tools/` 的依赖（`fastio.py:21-23`、`uinav.py:26-27`）。
4. 新增离线测试：`tests/test_bus.py`、`tests/test_fake_controller.py`（A/B 类，可自动执行）。

**范围外（阶段 1 禁止）**：
- 不改 `flows.py`、`gui.py`、`planner.py`、`session.py`、`automation.py`、`safety.py`、`anchors.py`、`ui_map.py`；
- 不改 `tools/live_agent.py`、不新增/修改 Agent 命令、不改 JSONL 总线协议格式；
- 不改 `config/config.yaml`（尤其不得改 `dry_run`）、不改 `data/ui_network.json`、不改业务坐标/阈值；
- 不启动游戏、不做任何游戏内操作、不做真实购买/上架/制造/收货；
- 不做感知层接口改造（留到阶段 2）。

---

## 2. 前置条件（阶段 0 结论 → 阶段 1 准入）

| # | 前置条件 | 当前状态 | 说明 |
|---|---|---|---|
| P1 | 工程快照可恢复 | ✅ 已满足 | `_backups/stage0_20261115_144119/`（253 文件 zip + SHA256 + VERIFY OK） |
| P2 | 基线数据已采集 | ✅ 已满足 | 阶段 0 报告 §5（OCR/模板/IO/网络/存储） |
| P3 | A/B 测试全绿 | ✅ 已满足 | 7 脚本 70 断言通过；日志在 `docs/audit/stage0_logs/` |
| P4 | 总线行为有测试覆盖（阶段 1 自建） | ⏳ 需在 M1 内完成 | `tests/test_bus.py` |
| P5 | 旧接口兼容清单确认 | ✅ 本文件 §3 | — |
| P6 | 回滚路径与快照恢复演练 | ⏳ 建议 M1 验收时做一次 | 用快照恢复 `live_cli.py` 单文件验证 |
| P7 | 明确"不改变行为"的判据 | ✅ 本文件 §6 | 导入边界 + 测试 + 性能对比 |

---

## 3. 兼容性约束（阶段 1 必须保持的公共接口）

### 3.1 保留的接口（签名/行为不得变）
| 接口 | 位置 | 兼容要求 |
|---|---|---|
| `send(cmd, args, timeout=90.0) -> dict` | `tools/live_cli.py:58` | 参数、返回值结构（`ok/shot/ocr/...`）、超时/错误文案保持 |
| `_next_id()`, `_agent_alive()` | `tools/live_cli.py:27-55` | 同名同行为；供旧工具继续可用 |
| `FastAgentIO.__init__/shot/ocr/click/key/wheel/refresh_rect/ensure_foreground/settle/find_template/summary/timings/rect` | `src/dfauto/fastio.py` | 全部保持（tools 有 17 处使用） |
| `AgentIO.cap/click/key/wheel/...` | `src/dfauto/uinav.py:34-81` | 全部保持（tools 有 22 处使用） |
| Agent 命令协议 | `_shots/live_bus/commands.jsonl`（`id/cmd/args`）+ `results.jsonl` | 格式不变；阶段 1 不改协议 |
| Agent 命令集合 | `live_agent.py` 的 `status/cap/shot/click/clicktext/key/wheel/screen_cap/screen_click/...` | 不增不减 |

### 3.2 暂不可改动的模块（阶段 1 禁改）
`src/dfauto/{flows,gui,planner,session,automation,safety,anchors,ui_map,templates,vision,ammo,models,config,elevate,winio,app}.py`、
`tools/live_agent.py`、`config/config.yaml`、`data/ui_network.json`、`data/ui_click_map.json`、`data/sell_page_model.json`。

### 3.3 可以先抽象的部分（阶段 1 允许）
- `tools/live_cli.py` 的**实现**（迁入 src，保留 CLI 壳）；
- `fastio.py` / `uinav.py` 的**导入来源**（改为 `dfauto.controller.bus`，外部行为不变）；
- 新增 `controller/` 包与测试（纯新增，可独立回滚）。

---

## 4. 推荐的第一个最小改造任务（M1）

> **M1：总线客户端收口 + Controller 协议 + Fake 实现（纯搬家 + 纯新增，零行为变化）**

### 4.1 具体改动清单
| # | 文件 | 动作 | 说明 |
|---|---|---|---|
| 1 | `src/dfauto/controller/__init__.py` | 新增 | 导出 `Controller/FastAgentController/FakeController` |
| 2 | `src/dfauto/controller/bus.py` | 新增 | 迁移 `send/_next_id/_agent_alive`（从 `live_cli.py`，逻辑逐行保持；路径常量改成 `ROOT/_shots/live_bus`） |
| 3 | `src/dfauto/controller/base.py` | 新增 | `Controller` Protocol（见 §5） |
| 4 | `src/dfauto/controller/fake.py` | 新增 | `FakeBus`（临时目录 JSONL）+ `FakeController`（内存帧/动作记录） |
| 5 | `tools/live_cli.py` | 修改（薄壳） | `from dfauto.controller.bus import send, _next_id, _agent_alive`；CLI 逻辑不动 |
| 6 | `src/dfauto/fastio.py` | 修改（1 处 import） | `from live_cli import send` → `from .controller.bus import send`；`sys.path` 不再加 `tools` |
| 7 | `src/dfauto/uinav.py` | 修改（1 处 import） | 同上；`AgentIO.__init__` 内 import 改为 `from .controller.bus import send` |
| 8 | `tests/test_bus.py` | 新增 | 临时目录模拟：序号单调、结果匹配、超时、agent 未运行检测、异常行容错 |
| 9 | `tests/test_fake_controller.py` | 新增 | FakeController 的 capture/click/key/wheel 记录、health 行为 |

### 4.2 预计规模与风险
- 预计 +250~350 行（含测试），修改 3 个既有文件各 ≤6 行；
- **零业务行为变化**（只是 import 搬家）；新包无外部依赖（仅标准库 + 现有 cv2/numpy 不新增）；
- 最大风险：`fastio`/`uinav` 从 "src 依赖 tools" 变为 "src 依赖 src"，若路径处理不当会导致 tools 脚本导入失败 → 用 `tests/test_bus.py` + 工具 import smoke 覆盖。

---

## 5. 设计草图（Controller 协议与目录）

```
src/dfauto/controller/
  __init__.py      # 导出
  base.py          # 协议（只定义职责，不含游戏逻辑）
  bus.py           # 文件总线客户端（迁移实现，供 FastAgentController 与旧工具共用）
  fake.py          # FakeBus + FakeController（离线测试）
  # 后续阶段再加：
  # fast.py       # FastAgentController（组合 bus：screen_cap/screen_click/...）
  # legacy.py     # LegacySessionController（旧 winio 路径，兼容 GUI/旧 flows）
```

```python
class Controller(Protocol):
    def capture(self) -> np.ndarray: ...                  # 一次全屏/客户区截图（BGR）
    def click(self, nx: float, ny: float, *, wait: float = 0.0) -> None: ...
    def key(self, name: str, *, wait: float = 0.0) -> None: ...
    def wheel(self, notches: int, at: tuple[float, float] | None = None) -> None: ...
    def foreground(self) -> bool: ...                     # 前置/校验目标窗口
    def health(self) -> dict: ...                         # agent 存活/窗口/bus 状态
    def metrics(self) -> dict: ...                        # 最近调用耗时/次数（可选）
```

依赖方向（阶段 1 完成后）：
```
tools/* → (src) fastio / uinav / sellflow → controller.bus → 文件总线 → live_agent（进程外）
src/*   → 不再 import tools/*
```
（阶段 1 仍允许 `tools/live_cli.py` 作为 CLI 壳存在，但实现来自 `src/dfauto/controller/bus.py`。）

---

## 6. 验证方案（迁移前后行为一致性）

### 6.1 离线验证（A/B 类，可自动执行；阶段 1 验收必须全过）
1. **现有回归**：7 个脚本 70 断言全过（与阶段 0 基线一致）；
2. **新增单测**：`tests/test_bus.py`、`tests/test_fake_controller.py` 全过；
3. **导入边界**：`grep` 校验 `src/` 中不再出现 `from live_cli` / `import live_cli`（阶段前存在 2 处：`fastio.py:25`、`uinav.py:38`）；
4. **工具导入 smoke**：`python -c "import fastio, uinav, sellflow"`（src 侧）与 `python tools/<若干>.py --help`（或 `python -m py_compile`）；
5. **结构基线**：`tools/_audit_graph.py` 输出与阶段 0 完全一致（网络数据未动）；
6. **性能基线**：`tools/_audit_perception.py` 与阶段 0 数值偏差 ≤15%（证明没有引入额外开销）。

### 6.2 Agent 只读冒烟（C 类，可选、需用户在场/同意）
- 允许：`status`、`screen_cap`（只截图/只读状态）；
- 禁止：`click/clicktext/key/wheel` 等任何输入；
- 目的：确认 `controller.bus.send` 在真实 agent 上行为与旧 `live_cli.send` 一致（返回结构、超时、截图路径）。
- 若用户不在场：跳过，并在 TEST_REPORT 标记"未执行"，不阻塞阶段 1 其余验收。

### 6.3 行为等价判据（硬标准）
- 同一输入（命令/参数）下，`bus.send` 返回 dict 的键集合与旧实现一致；
- `_next_id()` 对同一 commands.jsonl 返回相同下一个 id；
- `_agent_alive()` 对同一 agent_state.json 返回相同布尔；
- `fastio`/`uinav` 的公开方法签名与返回类型不变（用 `inspect.signature` 对比快照）。

---

## 7. 迁移路线（阶段 1 → 后续阶段）

| 阶段 | 内容 | 依赖 |
|---|---|---|
| **1（本建议）** | M1：bus 收口 + Controller 协议 + Fake + 测试 | 阶段 0 基线 |
| 1.5（可选） | `fast.py`：FastAgentController 组合 bus（capture=screen_cap、click=screen_click）；`fastio` 内部改用它；对外 API 不变 | M1 通过 |
| 2 | 感知层 `Perception` 接口 + ROI 库（`data/rois.json`）+ 单例 OCR；旧 `ui_map` 降级为 legacy 适配 | 1.5 |
| 3 | UI 网络 schema v3（ROI/算法/失败出口/重试预算/边权）+ 带权导航 + 回放测试 | 2 |
| 3.5 | 总线协议 v2（增量读/ack/轮转），替换全量轮询 | 1/3 |
| 4 | 业务层收敛（flows.market_buy/sell + sellflow → services）+ Safety 接入动作路径 | 2/3 |
| 5 | 监督层（任务队列/断点/对账） | 4 |

**旧栈迁移策略**：阶段 1–3 不动 `flows/gui/session`；待阶段 4 业务收敛时，用 `LegacySessionController`
把旧栈动作接到 Controller 协议上，逐步替换而不重写。两栈在阶段 4 之前保持并跑，但**新功能只允许写在新栈**。

---

## 8. 回滚方案

### 8.1 代码级回滚（首选，分钟级）
1. 删除新增包：`src/dfauto/controller/`、`tests/test_bus.py`、`tests/test_fake_controller.py`；
2. 还原 3 个被改文件（`tools/live_cli.py`、`src/dfauto/fastio.py`、`src/dfauto/uinav.py`）：
   从快照提取并覆盖，或直接按 `docs/audit/stage0_logs/core_hashes.txt` 校验恢复后哈希一致；
3. 跑 A/B 回归（70 断言）确认恢复。

### 8.2 快照级回滚（兜底）
`Expand-Archive _backups/stage0_20261115_144119/DFAuto_stage0_snapshot.zip` → 覆盖 `src/tools/config/data/docs/tests/assets/bin`。

### 8.3 回滚判据（触发即回滚）
- A/B 回归出现任何失败；
- `src/` 导入 tools 的检查未通过；
- 工具/脚本导入失败或 CLI 行为变化；
- 性能偏差 >15%。

---

## 9. 验收标准（阶段 1 / M1）

| # | 验收项 | 判据 |
|---|---|---|
| A1 | 新增包存在且职责清晰 | `src/dfauto/controller/{__init__,base,bus,fake}.py` |
| A2 | src 无 tools 依赖 | `grep -r "from live_cli\|import live_cli" src/` 结果为空 |
| A3 | 旧接口兼容 | `tools/live_cli.py` CLI 参数/输出不变；`fastio`/`uinav` 公共签名不变（签名快照对比） |
| A4 | 新增测试通过 | `tests/test_bus.py`、`tests/test_fake_controller.py` 全过（可统计条数） |
| A5 | 既有回归通过 | 7 脚本 70 断言全过（与阶段 0 基线一致） |
| A6 | 网络/数据未动 | `tools/_audit_graph.py` 输出与阶段 0 一致；`data/ui_network.json` SHA256 不变 |
| A7 | 性能不劣化 | `tools/_audit_perception.py` 与阶段 0 偏差 ≤15% |
| A8 | Agent 只读冒烟（可选） | 若执行：`status`/`screen_cap` 正常、无任何输入命令；未执行则标记"未执行" |
| A9 | 回滚可执行 | 按 §8.1 回滚后 A/B 回归通过（演练一次） |

---

## 10. 风险与缓解

| 风险 | 等级 | 缓解 |
|---|---|---|
| import 搬家导致 tools 脚本导入失败 | 中 | 薄壳 `live_cli` + A/B 回归 + 工具 py_compile smoke |
| `sys.path` 依赖移除后，`src` 直接运行路径变化 | 中 | bus.py 用 `Path(__file__).resolve().parents[2]` 定位 ROOT；不依赖 cwd |
| 两个 `send()` 版本并存造成行为漂移 | 中 | `live_cli` 仅 re-export，不复制实现；单测覆盖 |
| 真实 agent 协议理解偏差 | 低 | 阶段 1 不改协议；C 类冒烟只读验证 |
| 误改业务代码 | 高（禁止项） | 阶段 1 禁改清单 §3.2；提交前 diff 审查 + 哈希对比 |
| 用户不在场时无法做 Agent 冒烟 | 低 | 标记未执行，不阻塞 A 类验收 |

---

## 11. 推荐的纵向试点（最小、低风险、可离线验证）

**试点：`uinav.locate()` 离线回放**（不点任何东西）
1. 用已保存的 5 张页面截图（`_shots/craft_obs/specops_045308.png`、`_shots/final_state_0515.png` 等）
   作为 fixtures，记录期望节点（specops / tradehall_sell / craft_bullets / lobby / specops_3d）；
2. 用 `FakeController.capture()` 返回这些帧，跑 `Navigator.locate()`；
3. 断言命中节点与期望一致（若当前 `locate` 准确率不满 100%，先如实记录基线，不做修复——修复属于阶段 3）；
4. 该试点在阶段 1 内可**完全离线**完成，用于验证 Controller 抽象没有改变感知/导航行为。

> 不选"交易行上架"或"制造"作为首个试点：它们需要真实游戏 + 提权 agent + 提交类动作，风险过高。

---

## 12. 阶段 1 禁止事项（再次强调）

1. 禁止改 `config.yaml`（尤其 `dry_run`、`safety.*`）；
2. 禁止改 Agent 与总线协议；
3. 禁止启动游戏 / 任何游戏内操作 / 真实资产操作；
4. 禁止"顺手"修 Safety、感知、UI 网络（属阶段 2–4）；
5. 禁止删除旧模块（可能仍被 tools/GUI 使用）；
6. 阶段 1 完成后**停止**，提交验收报告，等待用户确认阶段 2。
