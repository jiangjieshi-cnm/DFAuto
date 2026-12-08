# DFAuto 阶段 1 / M1 实施报告（总线收口 + Controller 协议 + Fake）

- 日期：2026-11-15
- 依据：`docs/audit/DFAuto_阶段0_阶段1准入建议.md` §4（M1 改动清单）
- 任务范围：**仅 M1**。未实施阶段 1 其余任务（`FastAgentController` / `LegacySessionController`），未改动其他模块。
- 结论：**M1 完成并通过本次全部离线验收**；阶段 1 整体仍为"进行中"。

---

## 1. 修改文件清单

### 1.1 新增（纯新增，可独立删除回滚）

| 文件 | 行数 | 内容 |
|---|---|---|
| `src/dfauto/controller/__init__.py` | 48 | 导出已实现接口；**不导出**尚未实现的 `FastAgentController` / `LegacySessionController` |
| `src/dfauto/controller/base.py` | 64 | `Controller` 协议（capture/click/key/wheel/foreground/health/metrics）+ `ControllerError` |
| `src/dfauto/controller/bus.py` | 193 | 迁移 `send / next_id / agent_alive`；`BusClient` + `BusPaths`；默认实例模块级函数与 `BUS/CMDS/RESULTS/STATE` 常量 |
| `src/dfauto/controller/fake.py` | 122 | `FakeBus`（内存总线）+ `FakeController`（预设帧/动作记录/health） |
| `tests/test_bus.py` | 160 | 22 断言：路径、序号单调、损坏行容错、结果匹配、超时、agent 未运行检测、目录隔离、旧接口兼容 |
| `tests/test_fake_controller.py` | 123 | 27 断言：协议 isinstance、capture/click/key/wheel/foreground/health/metrics、FakeBus、导出边界 |

### 1.2 修改（3 个既有文件）

| 文件 | 变更 | 说明 |
|---|---|---|
| `tools/live_cli.py` | 137 → 86 行（净 −51） | 改为**薄壳**：从 `dfauto.controller.bus` 重导出 `send/_next_id/_agent_alive/BUS/CMDS/RESULTS`；CLI 参数、`_print_res`、`main` 行为不变（`--help` 冒烟通过） |
| `src/dfauto/fastio.py` | 3 行 | `from live_cli import send` → `from dfauto.controller.bus import send`；删除 `sys.path` 的 `tools/` 插入 |
| `src/dfauto/uinav.py` | 3 行 | `AgentIO.__init__` 内改为 `from .controller.bus import send`；删除 `sys.path` 的 `tools/` 插入 |

- 项目无 git（未初始化，遵循规则）；修改前备份：`_backups/m1_pre_20261115_154635/`（3 文件 + SHA256）。
- 修改后快照（含新增文件，用于恢复演练/回滚）：`_backups/m1_post_20261115_155328/`（9 文件 + SHA256）。

### 1.3 与准入建议的差异（均在用户本次指示范围内，已记录）

1. 准入建议 §4.1 原列"`__init__.py` 导出 `Controller/FastAgentController/FakeController`"；本次按用户明确要求 **不导出尚未实现的 `FastAgentController`**，`__init__` 只导出已实现接口，并由 `test_fake_controller.py` 断言"未导出"。
2. `BusClient` 增加**可注入测试接缝** `clock/sleep/proc_alive`（默认值等价原实现的 `time.time/time.sleep/OpenProcess`），否则"agent 未运行检测"分支无法在离线测试中快速覆盖；默认路径与旧 `live_cli.send` 行为一致。
3. `live_cli.py` 采用薄壳重写（准入建议允许"改薄壳"），所以 diff 为 77 行而非 ≤6 行；删除的实现移入 `controller/bus.py`，公共名保持不变。

---

## 2. 设计要点（行为保持）

- **协议层**：`Controller` 为 `typing.Protocol`（`runtime_checkable`），坐标归一化 0~1，`capture()` 返回 BGR ndarray；不含任何游戏业务语义。
- **总线迁移**：`BusClient.send/next_id/agent_alive` 与旧 `live_cli` 逐行同逻辑（全量读 results、`seen` 占位、20s 无更新 + agent 不在线 → "代理未运行"、超时文案保持一致）；路径常量改为 `ROOT/_shots/live_bus`（`Path(__file__).resolve().parents[3]`）。**未做增量读/轮转优化**（留阶段 1.5/3.5）。
- **依赖方向**：`src` 不再 import `tools/live_cli`；`tools` 仍可 `from live_cli import send`（薄壳兼容，16 个工具脚本无需改动）。
- **Fake**：`FakeBus` 与 `BusClient` 同形接口（send/next_id/agent_alive），`FakeController` 实现协议；纯内存、不读写真实总线、不启动游戏。

---

## 3. 验收结果

| # | 验收项 | 结果 | 证据 |
|---|---|---|---|
| A1 | 原有 70 条离线断言全部通过 | ✅ 70/70（26+7+12+6+5+7+7），7 脚本 exit=0，0 FAIL | `docs/audit/stage1_m1_logs/test_*.log` |
| A2 | 新增测试全部通过 | ✅ 49/49（test_bus 22 + test_fake_controller 27） | 同上，`test_bus.py.log`、`test_fake_controller.py.log` |
| A3 | `src` 中不存在 `from live_cli` 反向依赖 | ✅ 仅注释提及；无 import；`sys.path` 不再插入 `tools/` | `grep from live_cli src` 无匹配；`fastio.py:24`、`uinav.py:37` |
| A4 | `_audit_graph.py` 输出与实施前一致 | ✅ 逐字节一致（pre/post 文本相等） | `docs/audit/stage1_m1_logs/graph_pre.log` vs `graph_post.log` |
| A5 | 关键操作性能偏差 ≤15% | ✅ 见 §4（同一会话 A/B：代价主导的 OCR 项 −0.9%~+5.4%；`next_id` 0%） | `stage1_m1_logs/perception_*.log`、`bus_next_id_*.log` |
| A6 | 完成单文件恢复演练 | ✅ 从阶段 0 快照恢复 `tools/live_cli.py`（hash 与 pre 备份一致）→ 旧 CLI `--help` 正常 → 恢复 M1 版（hash 与 post 备份一致） | 见 §5 |
| A7 | 路线图与原始审计路线一致 | ✅ 阶段 0—6 名称/顺序/验收/回滚逐条对应审计 §9（`:571-618`）；1.5/3.5 标注为"可选建议" | `DFAuto_ROADMAP.md` §5 一致性表 |
| A8 | 未越界（禁改模块/游戏/资产） | ✅ 禁改模块未动；未启动游戏、未发任何 Agent 命令、未做真实购买/上架/制造/兑换 | 36 核心文件复核仅 3 个计划内文件变化；`config.yaml`、`data/ui_network.json` hash 未变 |

补充完整性证据：
- `docs/audit/stage0_logs/core_hashes.txt` 36 文件复核：**仅 3 个变化** = `src/dfauto/fastio.py`、`src/dfauto/uinav.py`、`tools/live_cli.py`（均为计划内）。
- `data/ui_network.json` SHA256 = `A96CC920...573A`（与阶段 0 基线相同）；`config/config.yaml` SHA256 = `2020DB57...151E`（未修改）。
- `_audit_graph.py` 复跑输出：节点/边统计、3 悬空、2 孤立、19/22 可达 与阶段 0 基线完全一致。

---

## 4. 性能对比（关键操作）

**方法**：同一会话内 A/B 背靠背测量，消除机器状态漂移——临时从 `_backups/m1_pre_*/fastio.py` 恢复旧 import 链跑一次 `_audit_perception.py`，再恢复 M1 版立刻跑一次（两次代码仅差 1 行 import，其余完全相同）。另测真实总线文件（1090 条命令）上 `next_id()` 耗时。

| 操作 | M1 前（旧 import 链） | M1 后（新 import 链） | 偏差 | 判定 |
|---|---|---|---|---|
| OCR 全帧 959×540（fast cfg） | med 1700 ms | med 1684 ms | −0.9% | ✅ |
| OCR ROI 网格 scale2 | med 558 ms | med 540 ms | −3.2% | ✅ |
| OCR ROI 顶栏 scale2 | med 1842 ms | med 1941 ms | +5.4% | ✅ |
| OCR ROI 小面板 scale3.2 | med 501 ms | med 479 ms | −4.4% | ✅ |
| OCR ROI 表头 scale3 | med 1431 ms | med 1447 ms | +1.1% | ✅ |
| template 全帧（~20–30ms 小操作） | med 31 ms | med 24 ms | −7 ms（相对值受噪声主导） | ✅（绝对差 ≤7ms） |
| template 网格ROI | med 5 ms | med 4 ms | −1 ms | ✅ |
| frame_diff 全帧 | med 19 ms | med 17 ms | −2 ms | ✅ |
| 总线 `next_id()`（真实 1090 条命令） | 5.98 ms（5 次中位） | 5.98 ms（5 次中位） | 0% | ✅ |

**结论**：M1 未改动任何 OCR/模板/像素差分实现（只改 import 来源），代价主导操作偏差在 ±6% 内，满足 ≤15%；`next_id` 0% 偏差。模板等 <30ms 操作存在明显运行间噪声（单次 min/max 波动），绝对差 ≤7ms，不构成性能回退。未做真实 Agent 往返（`send` 端到端）性能测试（需启动/占用 agent，属 C 类，本次禁止）。

---

## 5. 单文件恢复演练记录（A6）

1. 演练对象：`tools/live_cli.py`（M1 中变更最大的既有文件）。
2. 从阶段 0 快照 `_backups/stage0_20261115_144119/DFAuto_stage0_snapshot.zip` 解出 `tools/live_cli.py`：
   - 快照内 hash `AF444206199633D89F9E660B3381C94EA1E0AFDE683D4962A773AB317BD01E8A`；
   - 与 `_backups/m1_pre_20261115_154635/SHA256.txt` 记录一致 → 覆盖前状态可精确恢复。
3. 将快照文件写回 `tools/live_cli.py`，hash 复核一致；运行 `python tools/live_cli.py --help` 正常（旧 CLI 可用）。
4. 用 `_backups/m1_post_20261115_155328/live_cli.py` 恢复 M1 薄壳版，hash `D15C3B54DAC1EA484C574B2D29B67D380BD211B4F814CD3E136FFE83B4E71F36` 与 post 备份清单一致。
5. 演练后复查：`test_bus.py` 兼容用例（`live_cli.send is controller.bus.send` 等）通过。

---

## 6. 遗留问题 / UNKNOWN

| # | 项 | 状态 | 说明 |
|---|---|---|---|
| L1 | `FastAgentController` / `LegacySessionController` | ⬜ 未开始 | 按用户指示本次不实现、不导出；阶段 1 剩余工作 |
| L2 | `FastAgentIO` / `uinav.AgentIO` 正式实现 `Controller` 协议 | ⬜ 未开始 | 本次仅改 import，未改类结构（避免超范围） |
| L3 | 真实 Agent 总线往返性能与 `health()` 实机语义 | ⚠️ 未验证 | 需 agent 空闲 + 用户在场，属 C 类；本次只做离线临时目录/Fake 测试 |
| L4 | `tools/*` 中 16 处 `from live_cli import ...` | ⚠️ 暂保留 | 薄壳兼容期有意保留；后续可在阶段 1 剩余工作统一改指向 `dfauto.controller.bus` |
| L5 | 总线全量轮询（`seen=0` 占位） | ⚠️ 未优化 | 与旧实现保持一致；优化列入阶段 1.5/3.5 可选建议 |
| L6 | 阶段 0 遗留：审计 §9 建议的 `tools/bench_*.py` 固化、`tests/fixtures/screens/` | ⚠️ 未落地 | 已在路线图阶段 0 "实际完成情况"备注，不计入已完成 |
| L7 | 真实游戏内回归 | ⚠️ 未执行 | 本次约束禁止启动游戏/游戏内操作；M1 为纯搬家，离线回归已覆盖导入与总线行为 |

---

## 7. 回滚方式（精确步骤）

1. 删除新增目录与测试：`src/dfauto/controller/`、`tests/test_bus.py`、`tests/test_fake_controller.py`。
2. 恢复 3 个既有文件（任选其一）：
   - 快速：从 `_backups/m1_pre_20261115_154635/` 复制 `live_cli.py`、`fastio.py`、`uinav.py` 回原位；
   - 快照：从 `_backups/stage0_20261115_144119/DFAuto_stage0_snapshot.zip` 解出 `tools/live_cli.py`、`src/dfauto/fastio.py`、`src/dfauto/uinav.py`。
3. 校验恢复：三文件 SHA256 应等于 `_backups/m1_pre_20261115_154635/SHA256.txt`（`fastio.py=66CB78...F444`、`live_cli.py=AF4442...E8A`、`uinav.py=EDA6D1...BB`）。
4. 回归确认：重跑 7 个离线脚本，必须仍为 70/70；`python tools/_audit_graph.py` 输出与阶段 0 基线一致。
5. 说明：M1 为纯新增/import 搬家，回滚不涉及任何数据、配置或游戏资产；`config.yaml`、`data/` 全程未改。

---

## 8. 证据文件索引

- 前置备份：`_backups/m1_pre_20261115_154635/`（3 文件 + SHA256）
- 后置快照：`_backups/m1_post_20261115_155328/`（9 文件 + SHA256）
- 测试/测量日志：`docs/audit/stage1_m1_logs/`
  - `test_*.py.log`（7 个回归脚本）
  - `graph_pre.log` / `graph_post.log`
  - `perception_pre.log`、`perception_post.log`、`perception_post_r2/r3.log`、`perception_ab_oldimport.log`、`perception_ab_newimport.log`
  - `bus_next_id_pre.log` / `bus_next_id_post.log`
- 路线图：`DFAuto_ROADMAP.md`
- 准入依据：`docs/audit/DFAuto_阶段0_阶段1准入建议.md`
- 审计正式路线：`docs/audit/架构审计_DFAuto_2026-11-15.md` §9
