# DFAuto_ROADMAP.md — DFAuto 项目总路线图

- 版本：v1.5（2026-11-17，阶段 7 整机集成后同步；含状态文档纠偏）
- 正式依据：`docs/audit/架构审计_DFAuto_2026-11-15.md` §9「渐进式改造顺序与验收标准」（阶段 0—6）
- 当前事实源：`docs/audit/DFAuto_FULL_INTEGRATION_REPORT.md`（2026-11-17 13:45，阶段 7）、`docs/audit/DFAuto_POST_DEBUG_IMPLEMENTATION_REPORT.md` 与 `src/dfauto/` 实际代码
- 配套文档：`DSH_WORK_RULES.md`（长期开发规则）、`docs/audit/DFAuto_阶段0_工程冻结报告.md`、`docs/audit/DFAuto_阶段0_阶段1准入建议.md`
- 状态图例：✅ 已完成 ｜ 🔄 进行中 ｜ ⬜ 未开始 ｜ ⚠️ 未知/待确认

> 本文件只记录**路线与真实进度**。任何阶段/子任务未实际完成时，一律标 ⬜ 或 🔄，不得写成已完成；
> 性能/测试结论必须给出证据路径。阶段 1.5、3.5 仅为**建议拆分的可选子阶段**，不是审计 §9 的正式阶段。
> 若本文件与 `docs/audit/` 最新报告或实际代码冲突，**以报告 + 代码为准**，并及时同步本文件；
> 不得保留与事实相矛盾的历史段落（2026-11-17 状态文档纠偏时已清理 README / 使用文档中的此类段落）。

---

## 1. 项目定位

DFAuto 是面向《三角洲行动》国服特勤处的自动化智能决策与游戏操作软件。通过游戏结构导航、固定坐标操作与视觉识别验证相结合，实现周期性制造、材料采购、部门兑换、物品领取及交易行出售。结合资料网站的物品与材料价格信息，分析成本、收益和价格变化，制定购买、兑换、制造及出售计划，在成品价格预期峰值窗口择机出售，形成持续运行、结果反馈和策略优化的自动化经营闭环。

---

## 2. 路线总览

| 阶段 | 名称 | 状态 | 一句话目标 | 验收核心 |
|---|---|---|---|---|
| 0 | 冻结 + 基线（只加测量，不改行为） | ✅ 已完成（2026-11-15） | 冻结工程、建立可恢复快照与测试/性能基线 | 基线落盘、重复测量方差 <15%、不改业务代码 |
| 1 | Controller 抽象（L0） | ✅ 已完成（2026-11-15 离线验收；真实 Agent/legacy GUI 实跑 BLOCKED 待人工） | 统一执行层协议，拆掉 `src → tools` 反向依赖 | tools/GUI 冒烟通过、src 无 `from live_cli`、延迟不劣化、health 可报 agent 存活 |
| 1.5 | 总线协议与截图通道优化（**可选建议**） | ⬜ 未开始 | 降低单命令往返与总线文件线性增长 | 新通道 P50 ≤150ms / P95 ≤300ms、总线可轮转 |
| 2 | Perception 抽象（L1） | ✅ 已完成（2026-11-15 离线验收；真实 Agent/GUI/未校准 ROI 重标 BLOCKED） | 统一截图/OCR/ROI/模板/状态识别接口 | 业务层 0 直接 OCR/模板调用、识别耗时降 ≥30%、旧 GUI 仍可跑 |
| 3 | UI 网络 v3 + 回放回归 | ✅ 已完成（离线：结构/带权/回放 mock 全过；每边 ≥3 真实帧覆盖 NOT MET；真实执行 BLOCKED） | 网络 schema 补齐失败出口/重试/边权，建立回放回归 | 0 悬空/0 孤儿、回放通过率 ≥90%、失败 ≤2 次重试恢复或换路 |
| 3.5 | 截图回放回归与统一状态验证体系（**可选建议**） | ⬜ 未开始 | 把"路径能找到"升级为"每步可判定" | 固定帧集 + 期望状态表、自动覆盖表、回归门槛 |
| 4 | 业务层收敛（L3） | ✅ 离线完成并验收（真实提交 BLOCKED） | buy/sell/craft/exchange 各只保留 1 份实现 | services 四业务单入口、SubmitGate、前后验证、dry-run；证据 `docs/tasks/PHASE_4_PROGRESS.md`、`tests/test_services_*.py` |
| 5 | 监督层（L5） | 🟢 5A-5E 离线完成（真实执行 BLOCKED） | 任务队列/检查点/看门狗/资产对账 | kill 后恢复且不重复提交、失败自停、对账 0 差异 |
| 6 | 真实运行能力验证（Runtime Validation） | 🟢 6A/6B/6D/6E/6F/6G PASS；6H PASS_WITH_WARNINGS；6I 制药台/防具台 REAL_GAME_PASS | 真实 Windows 启动/感知/受控导航/设施只读验证/页面识别收敛 | 技术中心、制药台、防具台真实验证；网络 26/51；6I 测试 44/44；全量 tests 37/37；0 资产/0 对局 |
| 6（原经济层） | 经济层（L4）纯化 + 调度 | ✅ 离线完成并验收（真实行情/真实执行未验证） | planner 去 I/O、行情唯一入口、独立 scheduler、fixed-quote 确定性 | `economy.market.fetch_market` 统一入口；`generate_plan(market_loader=...)`/`window_client=...` 可注入；`dfauto.scheduler` + `TaskBatch`；`test_economy_scheduler` 23/23；`test_gui_debug_entry` 13/13 |
| 7 | 整机集成与真实闭环验证 | 🟢 真实 dry-run 闭环 PASS；真实资产提交 BLOCKED | Planner→Scheduler→Supervisor→TaskQueue→ServiceAdapter→Service→Controller→Perception→State→Checkpoint | 真实 960×540 15/15、1920×1080 16/16；真实 craft dry-run 任务 blocked 于材料不足、0 提交；1920 只读 7/7；EXE v0.1.5 自检 0；全量 49/49 |

---

## 3. 各阶段详情（正式依据：审计 §9）

> 说明：下列每阶段的**主要工作 / 验收标准 / 回滚方案**均以审计报告 §9 原文为准（仅做条目化整理，不增删验收口径）；
> **目标**一栏由该阶段"内容"归纳，便于阅读。审计原文行号：`架构审计_DFAuto_2026-11-15.md:571-618`。

### 阶段 0：冻结 + 基线（只加测量，不改行为）— ✅ 已完成

- **目标**：停止新功能，冻结当前工程，建立可恢复快照、测试基线与性能基线，为后续改造提供"改造前"证据。
- **主要工作**（审计 §9）：
  - 停止新功能；
  - 把审计用 `tools/_audit_*.py` 固化（审计建议固化为 `tools/bench_{perception,io,graph}.py`）；
  - 建立 `tests/fixtures/screens/`（代表性页面帧）与基线报告（截图/OCR/模板/点击 P50/P95）。
- **验收标准**（审计 §9）：基线报告落盘；同一命令 3 次重复测量方差 <15%；不改任何业务代码。
- **回滚方案**（审计 §9）：无（只新增）。
- **实际完成情况（2026-11-15）**：
  - 交付 `DSH_WORK_RULES.md`、`docs/audit/DFAuto_阶段0_工程冻结报告.md`、`docs/audit/DFAuto_阶段0_阶段1准入建议.md`；
  - 工程快照：`_backups/stage0_20261115_144119/`（253 文件 zip + SHA256 + VERIFY OK），36 核心文件 SHA256 复核 0 不一致；
  - 测试基线：7 个离线脚本 70 断言全绿，日志 `docs/audit/stage0_logs/`；性能基线（OCR/模板/IO/网络）同上目录；
  - Safety 实际调用链已查明（`Safety.acquire()` 0 调用、`automation.py:41` 保存未用、限频实际在 `session.py` 等），结论只读、未改业务代码。
  - ⚠️ 备注：审计建议的"固化为 `tools/bench_*.py`、建立 `tests/fixtures/screens/`"未在阶段 0 落地（阶段 0 保留了只读 `_audit_*.py` 原样）；如需严格按 §9 补齐，列入阶段 1.5/3.5 可选任务，不计入已完成。

### 阶段 1：Controller 抽象（L0）— ✅ 已完成（2026-11-15，离线验收通过）

- **目标**：引入统一执行层协议（截图/点击/按键/滚轮/前台/健康），把文件总线客户端从 `tools/` 收口到 `src/`，消除 `src → tools/live_cli` 反向依赖；旧 tools 与 legacy GUI 行为不变。
- **主要工作**（审计 §9）：
  1. 新增 `src/dfauto/controller/{base,bus,fast,legacy}.py`；
  2. `FastAgentIO` / `uinav.AgentIO` 改为实现 `Controller`；
  3. 拆掉 `src → tools/live_cli` 反向依赖（把 `send/_next_id` 迁入 `controller/bus.py`）。
- **验收标准**（审计 §9）：现有 tools 与 legacy GUI 全部仍可运行（冒烟）；src 内无 `from live_cli`；截图/点击延迟不劣于现状；`Controller.health()` 能报告 agent 存活。
- **回滚方案**（审计 §9）：保留旧 `fastio.py` 兼容层一个版本。
- **实际进度（2026-11-15）**：
  - ✅ M1（上一任务）：总线收口 + 协议 + Fake，119 断言（70+22+27）。
  - ✅ 阶段 1 正式完成：
    - `controller/fast.py`：`FastAgentController`（screen_cap→客户区裁剪、screen_click、key、wheel、前台回退、只读 health、metrics）；
    - `controller/legacy.py`：`LegacySessionController`（包装旧 GameSession，不改 `flows/gui/session/automation`，哈希验证 0 变化）；
    - `FastAgentIO` 的 L0 方法委托 `FastAgentController`（OCR/模板等 L1 保留，公共签名不变）；`uinav.AgentIO` 增加 `capture/foreground/health/metrics` 协议方法；
    - 新增测试：`test_fast_controller` 27、`test_legacy_controller` 15、`test_controller_contract` 23、`test_adapter_compat` 21；合计断言 **205**（70+49+86）全绿；
    - 一键验收：`python tools/stage1_accept.py` → **22/22 PASS**（含依赖边界、`_audit_graph.py` 一致性、全量编译、CLI 冒烟、config/ui_network 哈希、性能代理）；
    - 协作体系：`docs/AGENT_OPERATING_PROTOCOL.md`、`docs/tasks/PHASE_1_*`、`docs/decisions/ADR-0001~0004`、`docs/PROJECT_STATE.json`、`docs/RISK_REGISTER.md`。
  - ⛔ BLOCKED（需人工，不阻塞离线完成）：真实 Agent 只读冒烟（无游戏窗口/未授权）、legacy GUI 实际运行、真实截图/点击延迟对比 —— 见 `docs/tasks/PHASE_1_PROGRESS.md` §5 人工步骤。
  - 证据：`docs/audit/DFAuto_阶段1_完整实施报告.md`、`docs/audit/stage1_logs/`、`_backups/stage1_pre_20261115_160609/`、`_backups/stage1_post_20261115_161510/`。
- **回滚**：删除 `controller/{fast,legacy}.py` 与 4 个新测试；从 `_backups/stage1_pre_*/` 恢复 `fastio.py`、`uinav.py`、`controller/{__init__,bus,fake}.py`、`tests/test_fake_controller.py`；重跑 `tools/stage1_accept.py`（回滚后对应 M1 基线，70+49 断言）。

### 阶段 1.5：总线协议与截图通道优化（**可选建议子阶段**）— ⬜ 未开始

> 非审计 §9 正式阶段。来源：审计 §8 第 3 项「重做总线协议与截图通道」。仅在用户确认拆分时执行；未执行前阶段 1 仍按原路线推进。
- **建议目标**：单命令往返 410ms → ≤150ms；总线文件不随会话线性增长；PNG 截图通道与轮询开销治理。
- **建议工作**：结果增量读/ack 轮转、截图通道优化（PNG 耗时 151ms 的替代方案）、失败清理；不改变 Agent 命令集合与 JSONL 协议语义（如需改变，先做兼容层）。
- **建议验收**：新通道延迟 P50 ≤150ms / P95 ≤300ms；总线文件大小有上限；旧接口兼容测试仍全绿。
- **回滚**：保留旧轮询实现，开关切换。

### 阶段 2：Perception 抽象（L1）— ✅ 已完成（2026-11-15，离线验收通过）

- **目标**：建立统一感知接口（帧/OCR 单例/ROI 名解析/模板注册/状态识别），消除业务层直接 OCR/模板调用与双 OCR 重复实现。
- **主要工作**（审计 §9）：
  1. 新增 `perception.py`（Frame / OCR 单例 / ROI 名解析 / 模板注册 / 状态识别统一）；
  2. `data/rois.json`、`data/anchors.json`、`data/templates/index.json` 从 `anchors.py`/`ui_click_map` 迁出；
  3. 删除 `fastio._FastEngine` 与 `ui_map.SCREENS` 的重复分类器（后者降级为 legacy 适配）。
- **验收标准**（审计 §9）：业务模块 0 直接 OCR/模板调用；识别耗时基线下降 ≥30%（整帧识别调用次数为 0，除非显式 `roi="full"`）；旧 GUI 仍可跑（经 LegacySessionController + 兼容 adapter）。
- **回滚方案**（审计 §9）：Perception 提供 `legacy=True` 时回退旧 `Ocr` 路径。
- **实际进度（2026-11-15）**：
  - ✅ `src/dfauto/perception.py`：Frame / OCR 单例（fast 配置，与旧 fastio 同源）/ 命名 ROI / 模板注册 /
    状态识别（ui_network 唯一事实源）/ 内容寻址缓存 / metrics / `legacy=True` 旧 Ocr 回退；
  - ✅ 数据迁移：`data/rois.json`（33 ROI，24 校准 / 9 未校准，未校准接口默认拒绝）、
    `data/anchors.json`、`data/templates/index.json`（11 UI + 5 物品 + 语义映射）、
    `data/state_screens.json`（ui_map legacy 快照）；`tools/perception_migrate.py --check` 防漂移；
  - ✅ 统一调用链：`templates/fastio/uinav/vision` 的识别委托 Perception；`sellflow` 用 `Perception.ocr_dicts`；
    `flows` 模板兜底改用 `Perception.templates_matcher()`；`session/gui/app` 用 `perception.legacy_ocr()` 单例；
    `uinav.Navigator.locate` 委托 `Perception.state_from_lines`；业务模块直接 OCR/模板调用 = 0，
    `cv2.matchTemplate` 仅 `perception.py` 一处；
  - ✅ 视觉样本库 `tests/fixtures/screens/`（6 张已有实机截图 + legacy 基线索引；缺样本页面标 UNKNOWN）；
  - ✅ 测试：新增 97 断言（perception 33 / vision_regression 45 / perception_compat 19），
    全量 302 断言（70+49+86+97）全绿；`python tools/stage2_accept.py` → **33/33 checks PASS**；
  - ✅ 性能/准确性：命名 ROI 识别 P50 **498ms** vs 阶段 0 整帧 **1423ms**（**降幅 65.0%**），
    隐式整帧识别 **0**；fixture 准确性 Jaccard 0.968 / 召回 0.993 / 状态一致（`perf_stage2.json`）；
  - ⛔ BLOCKED（需人工）：真实 Agent 只读冒烟、legacy GUI 实跑、真实截图/点击延迟、未校准 market ROI 重标；
    UNKNOWN 页面/节点已在 fixture 索引标注，未伪造。
  - 证据：`docs/audit/DFAuto_阶段2_完整实施报告.md`、`docs/audit/stage2_logs/`、
    `_backups/stage2_pre_20261115_163415/`、`_backups/stage2_post_20261115_171500/`。
- **回滚**：删除 `perception.py` 与阶段 2 新增测试/工具/fixtures，从 `_backups/stage2_pre_20261115_163415/`
  恢复 9 个被改 src 文件与 `data/templates/index.json`，重跑 `tools/stage1_accept.py`。

### 阶段 3：UI 网络 v3 + 回放回归 — ✅ 已完成（2026-11-15，离线验收通过；覆盖率缺口 UNKNOWN）

- **目标**：把 UI 网络从"静态坐标边"升级为带 ROI/算法/失败出口/重试预算/边权的可自愈网络，并建立截图回放回归。
- **主要工作**（审计 §9）：
  1. 更新 schema（节点 `algorithm/ROI/阈值/max_times/on_error_next`；边 `timeout/retry/weight/verify/subroutine`）；
  2. 修正悬空边/孤儿节点；给 `market_item_detail` / `market_sell_dialog` 建"交互边"；BFS → 带权搜索；
  3. 新增 `data/edge_stats.jsonl`（监督层写）；建立截图回放测试 `tests/test_nav_replay.py`。
- **验收标准**（审计 §9）：结构校验 0 悬空/0 孤儿；回放回归中每条边至少 3 帧覆盖；导航回放通过率 ≥90%（首轮）；一次边失败可在 ≤2 次重试内恢复或按 `on_error_next` 换路（不再一律 home）。
- **回滚方案**（审计 §9）：保留旧 `_run_edge` 实现，开关切换。
- **实际进度（2026-11-15）**：
  - ✅ `data/ui_network.json` v3.0：25 节点 / 48 边；**0 悬空 / 0 孤儿 / 全节点可达**；
    节点补 `recognition`（algorithm/rois/threshold/max_times/on_error_next/verify/frames/evidence），
    边补 `id/type/timeout/retry/cost/risk/weight/verify/on_error_next/subroutine/submit=false/enabled`；
    v2 冻结源 `data/ui_network_v2.json`（SHA256=A96CC920…，未被破坏），`tools/network_migrate.py --check` 同步；
  - ✅ 结构修复：3 条悬空边补齐目标节点（nav_仓库/nav_特战干员/nav_改枪台，algorithm=unknown）；
    esc_menu（任意页 ESC → 侧边栏 → 大厅，高风险权重）、market_sell_dialog（出售页↔上架表单）、
    market_item_detail（购买页入口）交互边补齐；全部导航边 `submit=false`；
  - ✅ `uinav.py`：`find_path_weighted`（Dijkstra，支持 from_any/通配/max_risk/allowed_verify）+
    `_run_edge_v3`（retry 预算 + on_error_next 换路，不再一律 home）；`weighted=False` 保留旧 BFS/_run_edge 回滚开关；
    `data/edge_stats.jsonl` 空文件（监督层未运行，无伪造统计）；
  - ✅ 回放回归：从已有截图离线构建 **22 真实帧 / 8 节点**（`tests/fixtures/nav_frames/`，
    未启动游戏）；`tools/nav_replay.py` → locate 真实帧 **100%（22/22）**、mock 边回放 100%、
    带权路径回放 6/6；严格区分 real/synthetic/UNKNOWN；
  - ⚠️ **每条边 ≥3 真实帧覆盖 NOT MET（仅 6/48，E016-E019/E044/E045）**：样本不足，
    其余 41 条仅 synthetic、UNKNOWN 不计覆盖（ADR-0011，不伪造）；
  - ✅ 测试：新增 51 断言（network_v3 19/nav_weighted 13/nav_replay 19），累计 **353** 全绿；
    `python tools/stage3_accept.py` → **47/47 checks PASS**；
  - 证据：`docs/audit/DFAuto_阶段3_完整实施报告.md`、`docs/audit/stage3_logs/`、
    `_backups/stage3_pre_20261115_180852/`、`_backups/stage3_post_20261115_182500/`。
- **回滚**：删除阶段 3 新增文件；`data/ui_network.json` ← `data/ui_network_v2.json`；
  `uinav.py` ← `_backups/stage3_pre_*/src_dfauto_uinav.py`；重跑阶段 2 验收（历史基线）。

### 阶段 3.5：截图回放回归与统一状态验证体系（**可选建议子阶段**）— ⬜ 未开始

> 非审计 §9 正式阶段。来源：审计 §8 第 5 项「建立"状态验证 + 截图回放回归"体系」。仅作为阶段 3 的可选拆分建议。
- **建议目标**：固定截图集 + 期望状态表，让每次改造可验证、可回滚；节点/边覆盖自动生成。
- **建议工作**：`tests/fixtures/screens/` 固定帧集、期望状态表、覆盖表生成脚本、回归门槛（≥95%）；可与阶段 3 的 `test_nav_replay.py` 合并。
- **建议验收**：固定截图集可离线回放；覆盖表自动生成；回归门槛可执行。
- **回滚**：纯新增测试与数据，删除即回滚。

### 阶段 4：业务层收敛（L3）— ✅ 离线验收通过（真实提交 BLOCKED）

- **目标**：把分散的 buy/sell/craft/exchange 实现收敛为单一服务层，统一成功判据与提交闸门。
- **主要工作**（审计 §9）：把 `flows.market_buy/market_sell`、`sellflow`、`tools/sell_*` 收敛为 `services/{buy,sell,craft,exchange}.py`；统一成功判据与提交闸门；删除重复实现（报价/倒计时/列表滚动/弹窗处理公共化）。
- **验收标准**（审计 §9）：每种业务只有 1 份实现；dry-run 与实跑差异仅在提交一步；每个提交点都有"提交前/后验证"；回归测试覆盖 buy/sell 的 dry-run 路径 100%。
- **回滚方案**（审计 §9）：服务层与旧 flows 并存一个版本，配置开关。
- **实施结果（2026-11-15）**：新增 `src/dfauto/services/`（base + buy/sell/craft/exchange + compat），统一 5 态结果与 `SubmitGate`（提交前检查/隔离提交/提交后验证）；旧 `flows`/`sellflow`/`tools` 保留并由 compat 适配；buy/sell dry-run 与全服务模块 trace 行覆盖 100%。证据：`docs/audit/DFAuto_阶段4_完整实施报告.md`、`docs/audit/stage4_logs/`。
- **未闭环（保持原状）**：真实提交/Agent/GUI 为 BLOCKED；上架成功验证原语缺失为 UNKNOWN；旧直连入口仍可绕过闸门（阶段 5 评估）；不修改阶段 3 遗留结论。

### 阶段 5：监督层（L5）— 🟢 5A-5E 离线实施完成；真实执行待独立实机授权

- **目标**：建立任务队列/检查点/看门狗/资产对账与结构化事件日志，实现失败自停与断点恢复。
- **主要工作**（审计 §9）：TaskQueue + Checkpoint（jsonl：任务/已完成/待验证）+ Watchdog（连续失败/超时/急停）+ Reconciler（资产对账：上架数量、余额、交易记录）+ 结构化事件日志。
- **验收标准**（审计 §9）：任务中途 kill 后可恢复且**不重复提交**；超时/连续失败自动停止并 dump；每日对账与游戏内数据一致（误差 0 笔）。
- **回滚方案**（审计 §9）：监督层可降级为"只记录不干预"。
- **规划结果（2026-11-15）**：完成架构审计、L5 模块边界、任务/操作状态机、JSONL WAL+快照、提交幂等/UNKNOWN_HOLD、看门狗、对账框架、旧入口治理、测试矩阵与 5A–5E 实施计划。证据：`docs/tasks/PHASE_5_PLAN.md`、`docs/tasks/PHASE_5_PROGRESS.md`、`docs/decisions/ADR-0014~0019`、`docs/audit/DFAuto_阶段5_规划与架构审计报告.md`。
- **实施状态（2026-11-15 更新）**：5A–5E 已离线实施；`src/dfauto/supervisor/` 存在并通过 5A–5D 验收。5E 将 GUI F9 接到 `SupervisorRuntime`，旧业务提交点接入统一守卫，工具/总线默认拒绝真实提交。真实执行仍未授权。
- **验收分级**：离线 O1–O12（fake/崩溃注入/损坏注入/对账算法）与实机 R1–R5 严格区分；kill 恢复不重复提交、超时/连续失败自停、每日对账 0 差异的实机项仍 BLOCKED。
- **子阶段**：5A 任务模型/事件日志/队列 → 5B Checkpoint/hooks/幂等 → 5C Watchdog/模式 → 5D Reconciler → 5E 旧入口守卫/Safety/集成；每段独立验收/回滚，5E 改动旧提交点需单独授权。
- **下一步**：6A/6B/6D/6E（受控）已通过，测试后回 lobby；6E 超时/重试/异常恢复、`dept_hub` 签名、`home()` ESC×6 全链路仍 NOT TESTED；真实交易不得开始。
- **实施进度（2026-11-15，追加）**：5A 任务模型/状态机/事件日志/串行队列/Executor/ServiceAdapter/Plan→Task、5B WAL+快照+恢复+提交 hooks+幂等/UNKNOWN_HOLD、5C watchdog/模式/dump、5D Reconciler 均已离线实现；新增 203 断言通过，阶段 4 回归 63/63、549 断言保持。证据：`docs/audit/DFAuto_阶段5A-5D_离线实施报告.md`、`docs/audit/stage5a_logs/`。
- **5E 状态（2026-11-15 完成）**：E0–E7 离线实施 PASS。SupervisorRuntime 为唯一执行入口；16 个提交点全部接线；工具/总线真实动作默认拒绝；统一 SafetyLedger；GUI F9 接管、默认 OFF、dry-run 锁定、ENFORCE 不开放。证据：`docs/audit/DFAuto_阶段5E_完整实施报告.md`、`docs/audit/stage5e_logs/accept_result.json`、ADR-0022。真实执行仍 BLOCKED。
- **未验证/未实现**：真实 Agent/GUI/真实提交/真实 kill 恢复/真实资产对账/真实 ENFORCE 仍 BLOCKED；fsync/锁语义、watchdog 阈值、资产读取语义仍 UNKNOWN。阶段 5E 离线测试不等于实机通过。

### 阶段 6：真实运行能力验证（Runtime Validation）— 🟢 6A/6B/6D/6E/6F/6G PASS；6H PASS_WITH_WARNINGS；6I 设施真实通过

- **目标**：验证 DFAuto 能否在真实 Windows 环境与《三角洲行动》国服中启动、感知与（经授权后）有限操作；暂停经济规划/利润策略/新功能开发。
- **执行分级**：6A 启动能力 → 6B 真实感知（只读）→ 6C 只读导航/路径规划 → 6D 有限低风险操作（需单独授权）→ 6E 短时间连续运行（需单独授权）。
- **6A 结果（2026-11-15，实际执行）**：环境/依赖/配置/日志/Controller/Perception/Supervisor/UI Network/GUI 启动退出均 PASS；修复“无持久化运行日志”问题；`启动.bat` UAC 未实际执行，标记 NOT TESTED。
- **6B 结果（2026-11-15 23:22，用户手动启动游戏）**：检测到 PID 164900/窗口 0xe05fa（960×540）；现有 LegacySessionController 截图完整（尺寸匹配、非黑屏）；OCR 18 行；页面 `mode_select`；24 个 calibrated ROI 可用、9 个未校准按设计拒绝；连续 3 帧状态一致。**PASS**。
- **6C 审计（2026-11-15 23:35–23:40）**：UI Network 25 节点/48 边，唯一候选 `mode_select→lobby(E009)`；但 mode_select 验证 unknown、E009 synthetic、两步同坐标、retry=1 且失败自动 home，严格 fixture 路径为空；当前窗口不前台。判定 **NO_SAFE_PATH，未点击**。
- **6C–6E 执行尝试（23:45–00:08）**：非管理员被 UIPI；管理员点击生效后出现活动弹窗/`specops_3d`；用户授权 ESC/TAB 后 TAB→lobby、ESC→页面（分类器曾报 mode_select）。实际截图一度为 3D lobby，分类器误判；6D 因目标“精选”不存在 0 点击 BLOCKED；6E 只读 10 帧 PARTIAL。无资产操作、未进入对局。
- **6D/6E 正式执行（2026-11-16 00:16–00:19，PASS）**：执行前实际为 3D lobby（classifier lobby/score 1.0/evidence 行前备战），未重复 ESC×6。管理员前台精确 OCR 点击 `特勤处` 1 次（`0.4391,0.0509`），lobby→特勤处部门页（classifier specops/score 3.0）；6E 连续 10 帧只读，10/10 specops，0 点击/0 按键；测试后单次 ESC 回 lobby（classifier lobby/score 1.0）。**6D PASS；6E PASS（受控范围；超时/重试/异常恢复 NOT TESTED）**。
- **6F 进入特勤处只读验证（2026-11-16 00:33–00:35，PASS）**：大厅单击 `特勤处`→部门页，再单击 `进入特勤处`→3D 第一人称特勤处（classifier specops_3d/score 1.0）；进入后连续 10 帧只读，10/10 specops_3d，0 点击/0 按键；未点设施/生产/开始游戏。**PASS**。当前停留 3D 特勤处；TAB 可回大厅，本轮未执行。
- **6G 设施导航审计（2026-11-16 00:49–00:56，0 次真实设施点击）**：修正 6F 首次 FAIL 的三层判定（页面分类/OCR 关键词/帧稳定性），`tests/test_stage6g_validation.py` 15/15 PASS；发现 `facility_bullets` signature 仅“满级”导致技术中心误分类、E016 坐标实为工作台、`facility_pharma/armor` unknown、入口边 retry=1、返回边 synthetic 等 5 项问题；技术中心首个操作计划提交，制药台/防具台禁止导航。
- **6G 技术中心首次只读导航（2026-11-16 01:03，PASS）**：管理员前台，2 次点击（大厅 `特勤处`→部门页；`技术中心`→详情）+2 次 ESC（详情→部门→大厅）；标题 ROI=`技术中心`、3 帧稳定；读取名称/等级，槽位/状态/材料/时间/产品名 UNKNOWN；最终 lobby；**2 点击/2 ESC，0 资产/0 对局/0 home/0 重试**。
- **6H 页面识别与设施导航体系收敛（2026-11-16 01:10–02:20，PASS_WITH_WARNINGS）**：新增 `facility_tech`，`facility_bullets` 收窄为工作台；统一 `RecognitionResult/recognize_page`；设施信息读取 name/level，其余 UNKNOWN；UI Network 26 节点/51 边、E016 文本定位、3 条真实边、设施边 retry=0；全量 tests 36/36 脚本 PASS。历史 Stage 1–5E accept 因 6H 有意网络变更/游戏运行环境/旧 manifest 部分失败，未改断言掩盖。**本阶段 0 真实游戏输入**。
- **6I 设施真实页面验证（2026-11-16 02:29–02:31，REAL_GAME_PASS）**：制药台、防具台均真实进入；标题 ROI=`制药台`/`防具台`，3 帧稳定，单次 ESC 返回 specops；各 facility name/level 可读，槽位/状态/材料/时间/产品名 UNKNOWN；网络更新 26/51，facility_pharma/armor fixture，E020/E023/E024/E027 fixture/retry=0；6I 测试 44/44。**0 资产/0 对局/0 home/0 重试**。
- **证据**：`docs/audit/overnight_20261116/OVERNIGHT_FINAL_REPORT.md`、`OVERNIGHT_EVIDENCE.json`、`overnight_pharma_result.json`、`overnight_armor_result.json`、`data/ui_network.json`。
- **本轮停止**：不自动开始 6J；制药台/防具台业务信息读取仍 UNKNOWN；不进入对局/资产操作。

### 阶段 7：整机集成与真实闭环验证（2026-11-17）— 🟢 真实 dry-run 闭环 PASS；真实资产提交 BLOCKED

- **目标**：把 Planner→Scheduler→Supervisor→TaskQueue→ServiceAdapter→Service→Controller→Perception→State→Checkpoint 在真实游戏客户端上串成一条链，验证「看得懂、编排得到、提交前能停」。
- **修改范围**：`services/compat.py`（生产页未选配方时 `read_state` 按 `idle` 继续选配方，修复真实链路卡在 `unknown_hold`）、版本 0.1.4→0.1.5、EXE 重建；新增真实探针与全链脚本 `docs/testing/full_chain_real.py`、`real_1920_probe.py`。
- **明确禁止事项**：真实购买/出售/上架/制造提交/兑换提交；进入对局；修改游戏资产；把 dry-run 结果冒充真实成交。
- **实际完成内容**：真实 960×540 **15/15**、1920×1080 **16/16** 全链 dry-run；真实只读 **23/23** 与 **7/7**；唯一 craft 任务 `blocked`（材料不足）、`submitted=false`；WAL/snapshot/recovery 事件正确落盘；EXE v0.1.5 `--version`/`--selftest` exit 0；全量 **49/49 脚本 / 1182 断言**。
- **测试证据**：`docs/audit/DFAuto_FULL_INTEGRATION_REPORT.md` §2/§3/§8；`docs/testing/full_chain/20261117_131927/result.json`（960）、`20261117_132155/result.json`（1920）；`docs/testing/logs/offline_suite_summary.json`。
- **未解决问题**：真实资产提交 **BLOCKED**；Buy/Sell/Exchange 真实端到端 **NOT_RUN**（其 dry-run 会打开确认弹窗再取消，风险高于 Craft，本轮未执行）；真实进程 kill/重启恢复、真实资产对账 **NOT_RUN**；Debug Console 任务进度页 **PARTIAL**；上架成功识别原语、产品图标名称识别、余额精度、9 个 ROI 校准、每边 ≥3 真实帧（4/51）未完成；正式发布 gate 与 Git 远端未建立。
- **回滚方式**：Git 标签 `full-integration-20261117`；`_backups/full_integration_20261117_133837/`（17 文件 + SHA256 全匹配）。
- **验收条件**：全链能在两种分辨率下跑到提交前且检查点正确落盘；`submitted=false` 且真实资产提交计数 0；全量离线回归全通过；EXE 自检通过。**不把「跑到提交前」写成「完成一笔制造」**。

#### 7.1 半自动（ASSIST）模式（2026-11-18）

- **动机**：GUI 的 dry-run 连 `click_norm` 都被 `session.dry_run` 拦住，等于"看得见、碰不到"；用户需要的是"程序把前期做完，最后一下自己点"，而不是全自动真实提交。
- **设计**：`IO 放开、提交锁死`。`gui_supervisor` 在 assist 下以 `GameSession(dry_run=False)` 构造（准备动作真实执行），但 `ServiceAdapter`/`SubmitGate` 仍 `dry_run=True`，新增 `ServiceStatus.ASSIST` 分支：完整编排 → 到提交点 → **不调用 submit、不清理现场** → 返回 `ASSIST`。`executor.allow_real` 与 `SubmitAuthority.real_enabled` 保持 False。
- **修改范围**：`services/base.py`（ASSIST 状态、`gate.assist`、`ServiceContext.build(assist=)`）、`services/{buy,sell,craft,exchange}.py`（assist 下跳过 cancel/close 清理）、`supervisor/adapter.py`、`supervisor/executor.py`（`assist → DONE`）、`supervisor/runtime.py`（`start(offset=)` 分段续跑）、`gui_supervisor.py`、`gui.py`（半自动按钮 + 单步推进 + 计划指纹游标）、`config.py`（`automation.assist`、`safety.allow_department_exchange`、`safety.allow_craft`）。
- **顺带修复**：`SubmitGate._ALLOW_KEYS` 缺 `craft` 导致制造永远无法授权；`allow_department_exchange` 在默认配置中缺失。两者均为闸门取值恒 False 的死结，默认值仍为 `false`（不放开真实提交）。
- **测试**：新增 `tests/test_services_assist.py`（39 断言）：assist 绝不 submit、不清理现场、默认 dry-run 行为不变、`assist` 在 `dry_run=False` 时失效、executor 状态映射、runtime offset 续跑。
- **边界**：ASSIST 不等于实跑。真实提交仍需 5E 的 ENFORCE 链路（未开放）。

---

## 4. 执行原则（与 DSH_WORK_RULES.md 一致）

1. 每阶段结束系统仍可运行；每阶段只动一类问题；每阶段都有可回滚点。
2. 小阶段、可验收、可回滚；每阶段完成后停止，等待用户确认下一阶段。
3. 测试分类 A/B/C/D（静态/离线/Agent/实机），只自动执行 A、B；C 类先查副作用，D 类禁止自动执行。
4. 不启动游戏、不做游戏内真实操作、不做真实购买/上架/制造/兑换（除非用户明确授权并单独确认）。
5. 不得把规划当已实现；本文件中所有 ✅ 必须有证据路径（报告/日志/备份）。

---

## 5. 一致性检查：与审计 §9 的对应关系

| 本文件章节 | 审计原文 | 一致性 |
|---|---|---|
| 阶段 0 | §9 阶段 0（`:571-575`） | 目标/工作/验收/回滚一致；补充实际交付证据；备注"bench 固化未落地" |
| 阶段 1 | §9 阶段 1（`:577-582`） | 目标/工作/验收/回滚一致；M1 进度为新增事实，未改变原验收口径 |
| 阶段 2 | §9 阶段 2（`:584-590`） | 一致 |
| 阶段 3 | §9 阶段 3（`:592-598`） | 一致 |
| 阶段 4 | §9 阶段 4（`:600-605`） | 一致 |
| 阶段 5 | §9 阶段 5（`:607-612`） | 一致 |
| 阶段 6 | 用户 2026-11-15 重定义为 Runtime Validation（6A/6B 本轮）；原 §9 经济层顺延 | 6A/6B 结果与证据见 `docs/PHASE_6_TEST_REPORT.md` |
| 阶段 1.5 / 3.5 | 不在 §9 | 明确标注为"可选建议子阶段"，不改变正式路线 |
| 路线原则 | §9 开头原则（`:569`） | 一致（"每阶段结束系统仍可运行；每阶段只动一类问题；每阶段都有可回滚点"） |

---

## 6. 进度变更记录

| 日期 | 变更 | 证据 |
|---|---|---|
| 2026-11-15 | 阶段 0 完成（冻结/快照/测试基线/Safety 核查/性能基线/阶段 1 准入建议） | `docs/audit/DFAuto_阶段0_工程冻结报告.md`、`docs/audit/stage0_logs/`、`_backups/stage0_20261115_144119/` |
| 2026-11-15 | 阶段 1 / M1 完成（Controller 协议 + 总线收口 + Fake + 测试；移除 src→tools 反向依赖） | `docs/audit/DFAuto_阶段1_M1_实施报告.md`、`docs/audit/stage1_m1_logs/`、`_backups/m1_pre_20261115_154635/`、`_backups/m1_post_20261115_155328/` |
| 2026-11-15 | 阶段 1 完成（FastAgentController / LegacySessionController / FastAgentIO·AgentIO 协议适配 / 205 断言 / 一键验收 22/22 / 协作体系文档；真实 Agent·GUI 实跑 BLOCKED） | `docs/audit/DFAuto_阶段1_完整实施报告.md`、`docs/audit/stage1_logs/`、`_backups/stage1_pre_20261115_160609/`、`_backups/stage1_post_20261115_161510/` |
| 2026-11-15 | 阶段 2 完成（perception.py 统一感知层 / ROI·锚点·模板数据迁移与校准 / 业务零直接 OCR·模板 / 识别降幅 65% / 302 断言 / 一键验收 33/33；真实 Agent·GUI·延迟·未校准 ROI 重标 BLOCKED） | docs/audit/DFAuto_阶段2_完整实施报告.md、docs/audit/stage2_logs/、_backups/stage2_pre_20261115_163415/、_backups/stage2_post_20261115_171500/ |
| 2026-11-15 | 阶段 3 完成（UI 网络 v3：0 悬空/0 孤儿/全可达 / 带权搜索 / retry·on_error_next / 回放框架 / 353 断言 / 一键验收 47/47；每边 ≥3 真实帧覆盖 NOT MET，真实执行 BLOCKED） | docs/audit/DFAuto_阶段3_完整实施报告.md、docs/audit/stage3_logs/、_backups/stage3_pre_20261115_180852/、_backups/stage3_post_20261115_182500/ |
| 2026-11-16 | 6D/6E 尝试：实际页面为 3D lobby，但分类器误判 mode_select；6D “精选”不存在 0 点击 BLOCKED；6E 只读 10 帧 PARTIAL；需更新签名后重验 | `docs/PHASE_6_TEST_REPORT.md`、`docs/audit/stage6_logs/6c_navigation_audit.md`、`6c_lobby_admin.log`、`6c_admin_retry_summary.json` |
| 2026-11-16 | 6D/6E 正式执行：确认 lobby 后单次点击 `特勤处`→部门页（6D PASS）；10/10 帧只读稳定（6E 受控 PASS）；单次 ESC 回 lobby；0 对局/0 资产 | `docs/PHASE_6_TEST_REPORT.md`、`docs/audit/stage6_logs/6de_lobby_specops_result.json`、`6de_return_lobby_once_result.json`、`6de_lobby_after_click_20261116_001656.png` |
| 2026-11-16 | 6F 进入特勤处只读验证：2 次点击进入 3D 特勤处；10/10 帧只读稳定；0 资产/0 对局；当前 3D 特勤处 | `docs/PHASE_6_TEST_REPORT.md`、`docs/audit/stage6_logs/6f_specops_verification_summary.json`、`6f_specops_readonly_only_result.json`、`6f_specops_ro_before_20261116_003430.png` |
| 2026-11-16 | 6G 设施导航审计：修正 6F 三层判定（15/15）；发现 facility_bullets 误分类技术中心等 5 项；提交技术中心计划；0 次真实设施点击 | `docs/audit/stage6_logs/6g_facility_nav_audit.md`、`6g_first_facility_plan.md`、`6g_page_contracts.json`、`6g_6f_revalidation_result.json` |
| 2026-11-16 | 6G 技术中心首次只读导航：2 点击/2 ESC；标题 ROI=技术中心；3 帧稳定；最终 lobby；0 资产/0 对局/0 home/0 重试 | `docs/audit/stage6_logs/6g_tech_readonly_result.json`、`6g_tech_02_detail_after_20261116_010306.png` |
| 2026-11-16 | 6H 页面识别收敛：facility_tech 新增、facility_bullets 收窄、统一识别结果、设施信息 UNKNOWN 规则、真实截图 44/44、全量 tests 36/36；0 真实游戏输入 | `docs/audit/stage6_logs/6h_implementation_report.md`、`6h_offline_evidence.json`、`6h_all_tests_summary.json` |
| 2026-11-16 | 6I 通宵设施真实验证：制药台/防具台 REAL_GAME_PASS；网络 26/51；6I 44/44；全量 tests 37/37；0 资产/0 对局 | `docs/audit/overnight_20261116/OVERNIGHT_FINAL_REPORT.md`、`overnight_pharma_result.json`、`overnight_armor_result.json` |
| 2026-11-17 | 经济层（L4）纯化 + 调度离线验收：`economy.market` 统一行情入口、planner 依赖注入、独立 `scheduler.TaskBatch`、fixed-quote 确定性；真实行情/真实执行未验证 | `docs/audit/DFAuto_PHASE6_ECONOMY_SCHEDULER.md`、`docs/audit/DFAuto_POST_DEBUG_IMPLEMENTATION_REPORT.md` |
| 2026-11-17 | 阶段 7 整机集成：真实 dry-run 全链 960 15/15、1920 16/16；真实只读 23/23 与 7/7；EXE v0.1.5；全量 49/49 脚本 / 1182 断言；真实提交 0 | `docs/audit/DFAuto_FULL_INTEGRATION_REPORT.md`、`docs/testing/full_chain/`、`_backups/full_integration_20261117_133837/` |
| 2026-11-17 | 状态文档纠偏（仅文档）：补齐本文件 §3 阶段 7 详情与头部版本；修正 README 阶段 5 矛盾段落与验证表、PROJECT_STATE.json 停在 6I 的状态/safety、两份使用文档「关闭干跑」过时指引、风险表头部与 R-08；不改代码/配置/闸门/历史 audit 报告 | `_backups/doc_sync_20261117_144017/`（改前副本 + SHA256SUMS.txt） |
| 2026-11-18 | 新增 ASSIST 半自动：IO 放开、提交锁死（ASSIST 状态 + 保留现场 + 单步推进 + offset 续跑）；顺带修 `craft` 授权键与 `allow_department_exchange` 缺失；全量 50/50 / 1219 断言 | `tests/test_services_assist.py`、`docs/audit/assist_mode_20261118/WORK_LOG.md` |
| 2026-11-18 | **实战调试：解除离线/否定真实提交硬锁**，改为唯一入口 `config.live_enabled(cfg)`（`safety.live_trading` + `automation.dry_run=false`）；GUI/Supervisor/TaskExecutor/SubmitGate 全跟随；真实模式强制 ENFORCE。**交易行购买实机打通并成交 3 笔**（×1 @4200、×1 @4200、×2 @8400），逐笔经交易记录增量核验 ok | `src/dfauto/config.py`、`src/dfauto/flows.py`、`src/dfauto/services/{buy,compat}.py`、`tools/live_runner.py`、`logs/market_buy_records_ok_原木木板.txt` |
| 2026-11-18 | 实机缺陷修复 4 项：① 搜索框残留字符 → 「×」清空 + ASCII 激活 + Unicode 直输；② 数量盲点「+」被点到 23 → 读回校验 `_market_set_qty`；③ 账号「跳过购买确认」无弹窗 → 金额核对提前到点击前，点购买条才是提交；④ 交易记录数量是同物品累计值（23→24→25）→ 改为提交前后增量核验；另修金额 OCR 多尺度投票（`8,400` 在 scale=2.0 被读成 `8,480`） | `src/dfauto/flows.py`、`src/dfauto/anchors.py`（`buy_bar` ROI）、`tests/test_services_buy_sell.py`（81 断言）、`tests/test_services_compat.py`（40 断言） |
| 2026-11-18 | **购买改为 T0/T1 记录比对 + 全屏 1920×1080 重标**：提交前拍交易记录基线（累计数量 + 整页指纹），提交一次后立刻回记录页比对增量；记录行解析改为结构化定位（以「买入」为锚取上邻名称/下邻数量），**移除硬编码像素偏移**（960 与 1080 行距差一倍，全屏必然 miss）；`_parse_money` 支持带前缀的千分位点（`平均单价：4.200`→4200，此前读成 4）；商品格同档取最左（避免点到详情面板里的同名标题）；锚点按全屏重标（出售 tab 0.131→0.169，旧值会点空）。全屏实机再成交 5 单/6 件（累计 10 单/12 件、50,400 币），记录 23→35 吻合；e2e mock 恢复 15/15，全量 50/50 | `src/dfauto/flows.py`、`src/dfauto/anchors.py`、`docs/使用说明.md` §2.5、`tests/test_e2e_mock.py` |

---

## 7. 维护规则

- 每完成一个阶段/子任务，更新 §2 总览状态、§3 对应阶段"实际进度"、§6 变更记录；同步更新配套实施报告。
- 阶段 1.5、3.5 只有在用户明确同意拆分后才从"建议"转为正式子阶段；否则保持可选标注。
- 新增验收口径必须先写入对应阶段详情并提供可复现命令；不得事后放宽验收标准。
- 状态文档（README、`PROJECT_STATE.json`、使用文档、风险表）必须与 `docs/audit/` 最新报告同步；发现与事实矛盾的历史段落应删除或明确标注为历史状态，不得保留成当前状态。`docs/audit/` 下的历史报告是证据，**不得回改**以迎合新结论。
