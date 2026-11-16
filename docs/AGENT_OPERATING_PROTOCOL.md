# AGENT_OPERATING_PROTOCOL.md — DFAuto 长期 Agent 工作规范

- 版本：v1.0（2026-11-15，阶段 1 建立）
- 适用范围：任何接手 `D:\DELL\Documents\DFAuto` 开发的 AI Agent / 开发者
- 上位规则：`DSH_WORK_RULES.md`（本文件是其执行层细化，不改变其约束）
- 配套文件：`docs/tasks/*`（阶段计划/进度）、`docs/decisions/*`（ADR）、
  `docs/PROJECT_STATE.json`（当前状态）、`docs/RISK_REGISTER.md`（风险）、
  `DFAuto_ROADMAP.md`（阶段路线与真实进度）

> 每份文件唯一职责：本文件规定"怎么工作"；`tasks/PHASE_*` 记录"阶段怎么拆/做到哪"；
> ADR 记录"为什么这样设计"；`PROJECT_STATE.json` 只放机器可读状态；风险登记表只放风险。
> 不要把同一信息复制到多份文件。

---

## 1. 任务单位

1. 以**完整阶段**为任务单位（路线图的阶段 0—6；可选子阶段 1.5/3.5 仅在用户确认后执行）。
2. 阶段内自主拆分子任务（子任务编号 S1、S2…），写入 `docs/tasks/PHASE_N_PLAN.md`。
3. 不得把阶段任务缩减为"只改一个文件/一个小功能"；也不得擅自扩大阶段范围。
4. 不得提前进入下一阶段（阶段结束后停止，等待用户授权）。

## 2. 执行循环

每个子任务按固定循环执行：

```
读相关规则/审计/状态 → 明确目标与影响面 → 备份/记录基线 → 实施
→ 测试（静态/离线）→ 修复 → 更新 PHASE_N_PROGRESS（含证据路径）→ 进入下一子任务
```

- 每完成一个子任务，立即保存代码、更新进度文件、执行相关测试；
- 不要求每步向用户汇报；普通技术问题自主决策；
- 阶段结束统一更新路线图、阶段计划/进度、项目状态、风险表和实施报告。

## 3. 自主决策边界

**自主处理**（不询问）：
- 实现细节、模块内部结构、命名、测试组织方式；
- 非关键失败的处理顺序、日志/证据组织；
- 与现有代码风格一致的渐进重构（不改变外部行为）；
- 在阶段范围内发现的直接相关问题修复。

**必须暂停并请求授权**：
- 重大架构变更且可能影响现有业务流程；
- 删除/覆盖/重置含重要数据的文件，或不可逆操作；
- 真实游戏资产操作：购买、出售、上架、制造、收货、兑换、中止；
- 结果不确定时可能造成重复资产操作的提交；
- 需要启动游戏 / 发送真实输入命令的验证；
- 修改 `config.yaml` 的 `dry_run`/`safety.*`，或删除旧模块/旧接口。

**非关键问题的处理**：记录为 `UNKNOWN`（信息不足）或 `BLOCKED`（需外部条件/授权），
写入 `PHASE_N_PROGRESS.md` 与 `PROJECT_STATE.json`，继续其他独立工作；不得伪装通过。

## 4. 每次改动前必须明确

1. 修改目标与验收判据；
2. 涉及模块与调用方（用 grep 找真实调用点，不猜）；
3. 测试方式（A 静态 / B 离线 / C Agent / D 实机）与副作用；
4. 回滚方式（备份/快照位置、恢复命令、恢复判据）。

## 5. 测试与证据

1. 测试分类严格区分：A 静态、B 离线、C Agent、D 实机；**只自动执行 A/B**。
2. C/D 类先分析副作用与风险，未经用户明确授权不得执行；无法安全执行的标 `BLOCKED`，
   并在报告中给出**人工验证步骤**，不得写成"通过"。
3. 新增/修改测试不得删除或弱化已有断言；测试脚本必须可一条命令重跑。
4. 阶段验收尽量收敛为一条命令（阶段 1：`python tools/stage1_accept.py`）。
5. 证据落盘：测试日志、性能对比、SHA256 前后清单、恢复演练记录，统一放
   `docs/audit/stageN_logs/`。
6. 每次修改前后记录关键文件 SHA256（`_backups/stageN_{pre,post}_*/SHA256.txt`）。

## 6. 文档与状态维护

| 时机 | 必须更新 |
|---|---|
| 开始阶段 | `docs/tasks/PHASE_N_PLAN.md`、`docs/PROJECT_STATE.json` |
| 每完成子任务 | `docs/tasks/PHASE_N_PROGRESS.md`（完成项/测试证据/恢复点） |
| 发生重要设计选择 | `docs/decisions/ADR-xxxx-*.md`（仅真实决策，不凑数） |
| 发现风险 | `docs/RISK_REGISTER.md`（严重度/影响/应对/状态） |
| 阶段结束 | `DFAuto_ROADMAP.md`、`docs/audit/DFAuto_阶段N_完整实施报告.md`、`PROJECT_STATE.json`、`PHASE_N_PROGRESS.md` |
| 规则变化 | `DSH_WORK_RULES.md`；长期协作方式变化才改本文件 |

## 7. 效率约定

- 不重复全项目扫描：先读 `PROJECT_STATE.json` → `PHASE_N_PROGRESS.md` → 已有审计/报告，只读任务相关代码；
- 不复述已验证结论；不把文档数量当目标；
- 报告保持简洁，细节写入 docs。

## 8. 安全红线（与 DSH_WORK_RULES §6 一致）

- 不启动游戏、不做游戏内真实操作、不做真实资产操作（除非用户逐项授权）；
- 不盲目重试结果不确定的提交；
- 不修改与当前阶段无关的配置/业务逻辑；
- 不删除重要文件、不覆盖已有备份、不初始化 Git、不执行 reset/clean/checkout；
- 任何不可逆或高风险行为先暂停请求授权。

---

## 9. 阶段 2 追加：感知层约定（长期有效）

1. 识别统一入口 `perception.Perception`：Frame（一帧复用）→ OCR(roi 名) → 模板(注册名) → 状态(ui_network)。
2. 业务/导航模块不得直接创建 OCR/模板引擎；`cv2.matchTemplate` 只允许出现在 `perception.py`。
3. ROI 用语义名（`data/rois.json`），整帧识别只允许显式 `roi="full"`；未校准 ROI/锚点默认拒绝。
4. 模板用注册名（`data/templates/index.json`），匹配结果坐标为整帧像素/归一化坐标，不得把局部坐标当整帧坐标。
5. 缓存只允许内容寻址（同像素同结果）；性能测量必须关闭缓存并报告 P50/P95 与调用次数。
6. legacy 路径（`legacy=True` / `perception.legacy_ocr()`）只用于旧 GUI/旧栈兼容，新代码不得新增 legacy 依赖。
7. 感知数据由 `tools/perception_migrate.py` 聚合生成，修改源数据后必须重跑并 `--check`；
   视觉样本由 `tools/build_vision_fixtures.py` 从已有截图生成，缺样本标 UNKNOWN，禁止伪造。

---

## 10. 阶段 3 追加：UI 网络与回放约定（长期有效）

1. `data/ui_network.json` 为 v3 唯一事实源；v2 冻结源 `data/ui_network_v2.json` 不得修改；
   任何网络数据变更必须通过 `tools/network_migrate.py` 并 `--check` 同步。
2. 节点/边字段新增必须保持旧字段兼容；所有导航边 `submit=false`，提交动作不属于导航网络。
3. 导航默认走带权搜索（`find_path_weighted`）；`weighted=False` 仅用于回滚/对照。
4. 回放必须区分 real（真实截图）/synthetic（合成行）/UNKNOWN；UNKNOWN 不得计入覆盖，
   缺样本时如实报告 NOT MET（ADR-0011），不得为凑覆盖率伪造帧或重复计数。
5. 所有回放动作必须 mock；未经单独授权不得运行会发送真实点击的工具
   （`tools/perf_bench.py` 已确认含 `io.click`，禁止默认执行）。
6. `data/edge_stats.jsonl` 由监督层写；空文件表示"无统计"，不得伪造记录。
