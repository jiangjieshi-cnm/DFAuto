# DFAuto 阶段 1 完整实施报告（Controller 抽象）

- 日期：2026-11-15
- 正式依据：`docs/audit/架构审计_DFAuto_2026-11-15.md` §9 阶段 1（`:577-582`）
- 计划/进度：`docs/tasks/PHASE_1_PLAN.md`、`docs/tasks/PHASE_1_PROGRESS.md`
- 路线图：`DFAuto_ROADMAP.md`（阶段 1 已更新为 ✅ 完成）
- 结论：**阶段 1 可安全执行的验收项全部通过（离线 205 断言、一键验收 22/22）；真实 Agent / legacy GUI 实跑 / 真实延迟验证为 BLOCKED（需人工），未伪称通过。**

---

## 1. 本阶段做成了什么

### 1.1 执行层统一（Controller 三后端）

| 实现 | 文件 | 说明 |
|---|---|---|
| `Controller` 协议 | `src/dfauto/controller/base.py` | 7 能力：capture/click/key/wheel/foreground/health/metrics；归一化坐标、BGR 客户区帧、只读 health |
| `FastAgentController` | `src/dfauto/controller/fast.py`（新增） | 提权 Agent 后端：`screen_cap`→客户区裁剪、`screen_click`、`key`、`wheel`、本地置前→Agent `cap` 回退、只读 health、metrics |
| `LegacySessionController` | `src/dfauto/controller/legacy.py`（新增） | 包装旧 `GameSession`（winio 直连），**不改 flows/gui/session**；错误语义见 ADR-0003 |
| `FakeController`/`FakeBus` | `src/dfauto/controller/fake.py` | 离线替身；新增 health/metrics 统一字段、`respond(responder=...)` 动态响应 |
| 总线客户端 | `src/dfauto/controller/bus.py` | 新增只读 `read_state()`/`state_age()`（health 用，无副作用） |

### 1.2 旧接口适配（不重写旧栈）

- **FastAgentIO**：L0 方法（shot/click/key/wheel/refresh_rect/ensure_rect/is_foreground/ensure_foreground/force_foreground）委托 `FastAgentController`；OCR/模板/像素/差分/`settle`/`timings`/`summary` 保留（L1 留阶段 2）；新增 `capture/foreground/health/metrics` 满足协议；公共签名经 `inspect.signature` 快照断言不变（ADR-0002）。
- **uinav.AgentIO**：保留 `cap/click/double_click/key/wheel` 旧导航命令语义；新增 `capture/foreground/health/metrics` 按需委托同一 `FastAgentController`。
- **依赖方向**：`src` 中无 `from live_cli` / `import live_cli`，无 `sys.path` 注入 `tools`；`tools/live_cli.py` 仍为 CLI 薄壳。
- **旧栈零改动**：`flows/gui/session/automation/safety/anchors/ui_map/planner`、`tools/live_agent.py`、`config/config.yaml`、`data/ui_network.json` 哈希均未变化（见 §6）。

### 1.3 健康/错误语义

`FastAgentController.health()`（只读，不发命令）返回：
`backend / ok / agent_alive / agent_pid / agent_alive_flag / state_age_s / window_ok / window / foreground / bus_dir / last_error`；
`ok = agent_alive && window_ok`。真实环境只读检查结果（无游戏窗口）：
`agent_alive=True`（pid 129040）、`window_ok=False`、`ok=False` —— 正确区分"Agent 存活但不可用"。
离线模拟覆盖：Agent 断连（ok=False）、窗口不可用、status 失败、capture 失败等。
动作错误语义：Fast 后端静默记录 `last_error`（兼容旧 fastio）；Legacy 后端透传 `SessionError`（兼容旧 flows）；`capture` 失败统一 `ControllerError`。

### 1.4 协作体系（长期辅助资料）

`docs/AGENT_OPERATING_PROTOCOL.md`、`docs/tasks/PHASE_1_PLAN.md`、`docs/tasks/PHASE_1_PROGRESS.md`、
`docs/decisions/ADR-0001~0004`、`docs/PROJECT_STATE.json`、`docs/RISK_REGISTER.md`；
`DSH_WORK_RULES.md` §9/§11 与 `README_开发日志.txt` §14 已指向这些文件（各自职责唯一）。

---

## 2. 修改/新增文件清单

### 新增（8 个代码/脚本 + 治理文档）
- 代码：`src/dfauto/controller/fast.py`、`src/dfauto/controller/legacy.py`
- 测试：`tests/test_fast_controller.py`、`tests/test_legacy_controller.py`、`tests/test_controller_contract.py`、`tests/test_adapter_compat.py`
- 工具：`tools/stage1_accept.py`（一键离线验收）、`tools/stage1_perf.py`（性能代理）
- 文档：`docs/AGENT_OPERATING_PROTOCOL.md`、`docs/tasks/PHASE_1_{PLAN,PROGRESS}.md`、`docs/decisions/ADR-0001~0004`、`docs/PROJECT_STATE.json`、`docs/RISK_REGISTER.md`、本报告

### 修改（6 个既有代码文件，详见 `docs/audit/stage1_logs/sha256_diff.md`）
- `src/dfauto/controller/{__init__,bus,fake}.py`、`src/dfauto/fastio.py`、`src/dfauto/uinav.py`、`tests/test_fake_controller.py`
- 文档：`DFAuto_ROADMAP.md`、`DSH_WORK_RULES.md`、`README_开发日志.txt`

### 明确未改
`config/config.yaml`、`data/ui_network.json`、`tools/live_agent.py`、`flows/gui/session/automation/safety/anchors/ui_map/planner.py`（SHA256 对照阶段 0 基线一致）。

---

## 3. 测试与验收结果

### 3.1 一键验收（可重复执行）

```bash
python tools/stage1_accept.py
```

**结果：22/22 checks PASS；13 个测试脚本 205 条断言全绿**（`docs/audit/stage1_logs/accept_result.json`）。
验收项包括：13 个测试脚本（含断言数下限）、src 依赖边界、协议导出/health/metrics 结构、
`_audit_graph.py` 与阶段 0 一致、全量 py_compile（151 文件）、`live_cli --help`、
`config.yaml`/`ui_network.json` SHA256 未变、性能代理。

### 3.2 断言明细（不得删除/弱化的下限已写入验收脚本）

| 类别 | 脚本 | 断言 |
|---|---|---|
| 旧回归 | test_ammo / test_windows / test_planner / test_store / test_templates / test_flows_static / test_real_screens | 26+7+12+6+5+7+7 = **70** |
| M1 | test_bus / test_fake_controller | 22+27 = **49** |
| 阶段 1 新增 | test_fast_controller / test_legacy_controller / test_controller_contract / test_adapter_compat | 27+15+23+21 = **86** |
| 合计 | 13 脚本 | **205** |

> M1 的 3 条"尚未实现、不得导出"断言随阶段 1 实现被等价替换为"必须导出"断言，
> 总数仍为 27，原因与依据见 `docs/decisions/ADR-0004-test-boundary-export-update.md`。

### 3.3 关键验收对照（审计 §9 阶段 1）

| 验收项 | 结果 | 证据 |
|---|---|---|
| 现有 tools 仍可运行 | ✅ A/B 类：全量 py_compile + `live_cli --help` + fastio/uinav/AgentIO 导入 smoke | `stage1_accept_log.txt`、`test_adapter_compat.py` |
| legacy GUI 仍可运行 | ⛔ **BLOCKED**：仅导入 smoke（`import dfauto.gui` OK）；GUI 实跑需人工 | `docs/audit/stage1_logs/legacy_import_smoke.log`、§5 手册 |
| src 无 `from live_cli` 反向依赖 | ✅ 无匹配；无 `sys.path` 注入 tools | stage1_accept 检查项 |
| 截图/点击延迟不劣于基线 | ✅ 离线代理：命令序列与旧 fastio 一致、点击绝对开销 ~2.3µs、截图 −13.6%；⛔ 真实延迟 BLOCKED | `docs/audit/stage1_logs/perf_stage1.json` |
| `Controller.health()` 报告 Agent 存活 | ✅ 离线模拟 + 真实环境只读检查（agent_alive=True、window_ok=False） | `docs/audit/stage1_logs/real_health_readonly.log` |
| M1 119 断言保持 | ✅ 70+22+27 全过 | stage1_accept 测试项 |
| 新增测试/Fake/兼容有测试证据 | ✅ 86 断言 + 契约/适配测试 | 同上 |
| 修改前后 SHA256 记录 | ✅ 143→151 文件，修改 6 / 新增 8 / 删除 0 | `sha256_manifest_before.txt`、`_after.txt`、`sha256_diff.md` |
| 恢复演练 | ✅ 单文件 `fastio.py` 恢复→导入→回归 21/21 | `docs/audit/stage1_logs/restore_drill.log` |
| 不删除/弱化测试 | ✅ 断言数下限写入验收脚本（低于下限 FAIL） | `tools/stage1_accept.py` |

---

## 4. 性能对比（离线代理）

| 项目 | 手写旧路径 | Controller 路径 | 差异 |
|---|---|---|---|
| 点击（FakeBus，纯 Python 开销） | med 2.5 µs | med 4.8 µs | +2.3 µs（绝对开销，可忽略；真实点击由总线/Agent 主导） |
| 截图（含临时 PNG 写读，FakeBus） | med 2915.6 µs | med 2518.4 µs | −13.6% |
| 命令序列（capture/click/key/wheel） | — | `["screen_cap","screen_click","key","wheel"]` | 与旧 fastio 一致，**不新增总线往返** |
| 导入耗时（min-of-3） | — | controller.fast 438ms / fastio 420ms / uinav 370ms | 无异常（本机冷启动，含 cv2/numpy） |

**真实 Agent 截图/点击延迟：BLOCKED**（当前无游戏窗口；本次禁止发送真实输入命令）。
判定口径与证据：`docs/audit/stage1_logs/perf_stage1.json`。

---

## 5. BLOCKED / UNKNOWN 与人工验证步骤

### BLOCKED（需人工/授权，禁止伪称通过）

| # | 项 | 人工验证步骤 |
|---|---|---|
| B1 | Agent 只读冒烟（`status`/`screen_cap`） | 1) 启动游戏、窗口可见；2) `python tools/live_cli.py status`；3) `python -c "from dfauto.controller import FastAgentController; print(FastAgentController().health())"`；4) 期望 `agent_alive=True`、`window_ok=True`（若游戏未开则为 False 属正常）；5) 确认未发送 click/key/wheel |
| B2 | legacy GUI 实际运行 | 1) 游戏窗口可见；2) `python app.py`；3) 仅观察日志/干跑模式（不要授权真实提交）；4) 记录截图与日志 |
| B3 | 真实截图/点击延迟对比 | 1) `python tools/perf_bench.py`（旧工具）；2) 与阶段 0 基线对比；3) 记录 P50/P95；4) 确认无明显劣化 |
| B4 | 真实游戏内业务流程回归 | 由用户手动执行（本阶段未做任何游戏内操作） |

### UNKNOWN

U1 真实 Agent 往返延迟/返回结构；U2 真实窗口下 `screen_click/key/wheel` 行为差异；
U3 `AgentIO.capture` 与旧 `cap` 的客户区差异。详见 `docs/tasks/PHASE_1_PROGRESS.md` §4。

---

## 6. 文件完整性 / 回滚

### 6.1 SHA256

- 修改前清单：`docs/audit/stage1_logs/sha256_manifest_before.txt`（143 文件）
- 修改后清单：`docs/audit/stage1_logs/sha256_manifest_after.txt`（151 文件）
- 差异摘要：**修改 6 / 新增 8 / 删除 0**，全部为计划内文件（`sha256_diff.md`）。
- 未改动的关键文件：`config/config.yaml`（`2020DB57…151E`）、`data/ui_network.json`（`A96CC920…573A`）
  与阶段 0 基线一致（`stage1_accept.py` 校验通过）。

### 6.2 恢复点

| 用途 | 位置 |
|---|---|
| 阶段 1 前备份（11 文件 + SHA256） | `_backups/stage1_pre_20261115_160609/` |
| 阶段 1 后快照（16 文件 + SHA256） | `_backups/stage1_post_20261115_161510/` |
| 阶段 0 全量兜底 | `_backups/stage0_20261115_144119/DFAuto_stage0_snapshot.zip` |
| 恢复演练记录 | `docs/audit/stage1_logs/restore_drill.log`（fastio.py 恢复→导入→回归 21/21） |

### 6.3 回滚步骤

1. 删除 `src/dfauto/controller/fast.py`、`legacy.py` 与 4 个新测试、`tools/stage1_perf.py`；
2. 从 `_backups/stage1_pre_20261115_160609/` 恢复 `fastio.py`、`uinav.py`、
   `controller/{__init__,bus,fake}.py`、`tests/test_fake_controller.py`（SHA256 校验）；
3. 文档可选：从备份恢复 `DFAuto_ROADMAP.md`、`DSH_WORK_RULES.md`，删除本阶段新增治理文档；
4. 重跑验证：`python tools/stage1_accept.py`（回滚后应回到 M1 基线：70+49 断言、1.5/2 阶段未开始）；
5. 兜底：阶段 0 快照全量恢复。不涉及任何数据/配置/游戏资产。

---

## 7. 当前状态

- 阶段 1：**离线验收通过，标记完成**；真实 Agent/GUI/延迟 3 项 BLOCKED（需人工），不影响离线结论。
- 阶段 1.5、阶段 2...：未开始，等待用户授权；本阶段未做总线协议优化/Perception 改造。
- 安全边界：未启动游戏、未执行游戏内操作、未发送真实 Agent 命令（`commands.jsonl` 最后写入仍为 13:08:53）、
  未初始化 Git、未改 `config.yaml`/`ui_network.json`。
