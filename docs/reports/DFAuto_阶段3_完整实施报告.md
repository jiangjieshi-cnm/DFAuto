# DFAuto 阶段 3 完整实施报告（UI 网络 v3 + 回放回归）

- 日期：2026-11-15
- 正式依据：`docs/audit/架构审计_DFAuto_2026-11-15.md` §4（UI 网络审计）、§7（L2）、
  §8 改进 2、§9 阶段 3（`:592-598`）
- 计划/进度：`docs/tasks/PHASE_3_PLAN.md`、`docs/tasks/PHASE_3_PROGRESS.md`
- 路线图：`DFAuto_ROADMAP.md`（阶段 3 已更新为 ✅ 离线验收通过）
- 结论：**阶段 3 可安全执行的验收项全部通过（结构 0 悬空/0 孤儿、带权搜索、retry/换路、
  回放 mock 全过、47/47 checks、353 断言）；"每条边 ≥3 真实帧覆盖" NOT MET（6/48，样本不足，
  如实标 UNKNOWN）；真实 Agent/GUI/真实点击/性能测试 BLOCKED。未伪造覆盖率，未执行任何游戏内操作。**

---

## 1. 做成了什么

### 1.1 UI 网络 v3（`data/ui_network.json` v3.0）

| 项 | 结果 |
|---|---|
| 节点 / 边 | 25 / 48（v2：22 / 43；新增 3 个占位节点 + 5 条结构修复边） |
| 悬空边 / 孤儿 / 不可达 | **0 / 0 / 0**（v2：3 悬空、2 孤儿、19/22 可达） |
| 节点 schema | `recognition: {algorithm, rois, threshold, max_times, on_error_next, verify, frames_real, frames_synthetic, evidence}` |
| 边 schema | `id/from/to/from_any/type/steps/timeout/retry/cost/risk/weight/verify/on_error_next/subroutine/submit=false/enabled/expect_any/require_text` |
| 权重 | `weight = cost_ms/1000 + 1.0 + 4*risk`（fixture .05 / synthetic .20 / unknown .50；通配 ESC 边 0.90） |
| 提交安全 | 所有导航边 `submit=false`；ESC/表单边标 `nav_only` + 高风险 |
| 数据来源 | v2 冻结源 `data/ui_network_v2.json`（SHA256=A96CC920… 与阶段 0 基线一致，未改）；`tools/network_migrate.py` 唯一生成器（`--check` 同步） |
| 节点识别证据 | 8 节点 `verify=fixture`（有真实回放帧）；4 节点 `algorithm=ocr_roi` 且有真实 ROI OCR 证据（craft_bullets→production.detail_body、tradehall_sell→sell.left_panel、market_sell_dialog→sell.form、facility_bullets→facility_detail.title）；其余退回 signature 并记录 evidence |
| UNKNOWN 明示 | 17 节点 unknown（含 nav_* 占位节点、无样本页面）；16 条边 network verify=unknown |

结构修复细节：
- 悬空边目标节点补齐：`nav_仓库`、`nav_特战干员`、`nav_改枪台`（`algorithm=unknown`，仅消除悬空，不冒充可识别）；
- `esc_menu`：新增"任意页 ESC → esc_menu → lobby"高风险管理边（审计 §4.5 风险备注）；
- `market_sell_dialog`：新增 `tradehall_sell → market_sell_dialog`（点仓库格打开上架表单，13:08 实机验证过流程）
  与 `market_sell_dialog → tradehall_sell`（表单存在才 ESC）；
- `market_item_detail`：新增购买列表入口边（示例坐标、无样本，UNKNOWN）。

### 1.2 带权搜索 / 重试 / 失败出口（`src/dfauto/uinav.py`）

- `find_path_weighted(src,dst)`：Dijkstra，支持 `from_any`、通配 `"*"`、`max_risk`、`allowed_verify`；
- `_run_edge_v3`：retry 预算（默认 retry=1 → 总 2 次）→ 失败按 `on_error_next`
  （边级→节点级）换路：lobby 走 home，其他节点 goto，深度上限 2；返回 `ok/rerouted/failed`；
- `goto()`：v3+weighted 时带权路径 + v3 执行，换路后重新定位重算；失败才回大厅重试；
- **回滚开关**：`Navigator(weighted=False)` 完全走旧 BFS + 旧 `_run_edge`（旧实现保留）；
- `data/edge_stats.jsonl`：空文件（监督层未运行，无伪造统计）；`load_edge_stats()` 有记录时才调权。

### 1.3 回放回归（严格分级）

- 帧库：`tests/fixtures/nav_frames/`（16 新帧 + 6 阶段 2 帧 = **22 真实帧 / 8 节点**，
  全部来自已有截图，未启动游戏；索引含源路径/SHA256/OCR 基线/录制节点）；
- `src/dfauto/nav_replay.py` + `tools/nav_replay.py`：
  - `real`：真实截图 OCR 行，locate 回放 **100%（22/22）**；
  - `synthetic`：节点 signature 合成行，仅验证路由/重试/换路（**不代表真实覆盖**）；
  - `unknown`：无真实帧也无 signature 的节点/边，**不计入任何覆盖率**；
  - 动作全部 `ReplayIO` mock（未发送真实键鼠）；报告 disclaimer 明确声明；
- 覆盖率（`replay_coverage.md`）：真实端点边 **7/48**，其中真实帧 ≥3 的仅 **6 条**
  （E016-E019、E044、E045）；41 条仅 synthetic；**"每条边 ≥3 真实帧覆盖" NOT MET**——
  样本不足，按要求不伪造（待 B5 补截图）。

---

## 2. 新增/修改文件

**新增**：`tools/network_migrate.py`、`tools/build_nav_frames.py`、`tools/nav_replay.py`、
`tools/stage3_accept.py`、`src/dfauto/nav_replay.py`、
`tests/test_network_v3.py`、`tests/test_nav_weighted.py`、`tests/test_nav_replay.py`、
`tests/fixtures/nav_frames/*`（16 帧 + index）、`data/node_recognition_evidence.json`、
`data/ui_network_v2.json`（v2 冻结源）、`data/edge_stats.jsonl`（空）、
`docs/tasks/PHASE_3_{PLAN,PROGRESS}.md`、`docs/decisions/ADR-0009~0011`、本报告、`stage3_logs/*`。

**修改**：`data/ui_network.json`（v2→v3）、`src/dfauto/uinav.py`、
`DFAuto_ROADMAP.md`、`DSH_WORK_RULES.md`、`README_开发日志.txt`、`docs/AGENT_OPERATING_PROTOCOL.md`、
`docs/PROJECT_STATE.json`、`docs/RISK_REGISTER.md`。

**未改**：`config/config.yaml`、`tools/live_agent.py`、业务/提交逻辑（flows/sellflow/automation）、
`data/ui_network_v2.json`（冻结源）、`data/rois.json`/`anchors.json`（阶段 2 数据）、
阶段 2 的 `perception.py` 与 `stage2_accept.py`（历史产物）。

---

## 3. 验收结果（PASS / FAIL / BLOCKED / UNKNOWN）

### ✅ PASS（可安全执行项，47/47 checks，353 断言）

| 验收项 | 证据 |
|---|---|
| 0 悬空 / 0 孤儿 / 全节点可达（25 节点） | `test_network_v3.py`、`stage3_accept.py` |
| 节点/边 schema 字段齐全、权重公式、submit=false、ROI 仅校准 | 同上 |
| 迁移同步（`network_migrate --check`）、v2 冻结源 SHA256 未变 | 同上 |
| 带权搜索 = 暴力最短路（12 组随机图）；from_any/通配/max_risk/allowed_verify | `test_nav_weighted.py` |
| retry 预算内恢复、on_error_next 换路、无出口 failed、深度限制 | 同上 |
| 回滚开关 `weighted=False` 走旧 BFS，旧 `_run_edge` 行为保持 | 同上 |
| 回放 locate 真实帧 100%（22/22）；mock 边回放 100%；带权路径 6/6 | `replay_report.json` |
| real/synthetic/UNKNOWN 分级；UNKNOWN 不计覆盖；覆盖率如实标 NOT MET | `test_nav_replay.py` |
| 旧测试全绿（70+49+86+97+51=353） | `stage3_accept_log.txt` |
| 一键验收 47/47 | `accept_result.json` |
| 业务零直接 OCR/模板、src 无 tools 反向依赖、config 未变、py_compile、CLI 冒烟 | 同上 |
| SHA256 前后记录、v2↔v3 恢复演练、回归 19/19 | `sha256_diff.md`、`restore_drill.log` |
| 未向真实 Agent 总线写入、未启动游戏 | `safety_evidence.log` |

### ❌ FAIL（明确未达标项，如实报告，不掩盖）

| 项 | 实际结果 | 原因/后续 |
|---|---|---|
| 回放回归"每条边至少 3 帧覆盖"（审计 §9） | **NOT MET：6/48 边**（真实帧 ≥3） | 已有实机截图只有 8 节点 22 帧；需人工补截图（B5）后重跑构建/迁移/回放；不得伪造 |

### ⛔ BLOCKED（需人工/授权）

| 项 | 原因 |
|---|---|
| B1 真实 Agent 只读冒烟 | 需游戏窗口 + 授权；本阶段未发送任何真实命令 |
| B2 legacy GUI 实际运行 | 需人工在场（D 类） |
| B3 真实性能测试 | `tools/perf_bench.py` **会发送真实点击**（静态检查：`io.click` 两处）；未经单独授权不得执行 |
| B4 未校准 market ROI/锚点重标 | 需实机采集 |
| B5 补充实机回放帧 | 需人工在安全界面截图；不得为凑覆盖率伪造 |

### ⚠️ UNKNOWN（能力/覆盖缺口，明示）

U1 每边 3 帧覆盖缺口（6/48）；U2 nav_* 占位节点识别能力；U3 边执行真实性（仅 mock）；
U4 节点 `ocr_roi` 证据仅 4 节点，其余 signature；U5 `edge_stats` 为空，权重为静态估计；
U6 market_item_detail/market_sell_dialog 的转移坐标无回放帧验证。

---

## 4. 关键说明

1. **v2 数据未破坏**：`data/ui_network_v2.json` SHA256=A96CC920…（与阶段 0 基线一致）；
   v3 由 `tools/network_migrate.py` 生成，`--check` 校验；每次验收记录 v3 SHA256
   （`stage3_logs/network_v3.sha256`，本次 7F939E0B…）。
2. **阶段 2 验收脚本的历史不变量**：`stage2_accept.py` 中"ui_network 哈希未变/阶段 0 图基线"
   两项在阶段 3 有意失效；阶段 2 历史记录保留不改（详见 `PHASE_3_PROGRESS.md` §8）。
   当前验收以 `tools/stage3_accept.py` 为准。
3. **回放不是实机验证**：所有动作 mock；真实帧只用于识别/路径结构；不得据此推断实机可点。
4. **安全**：未启动游戏、未发送真实键鼠/Agent 命令（总线最后写入仍为 13:08:53）、未初始化 Git。

---

## 5. 回滚方式

1. 删除阶段 3 新增文件（工具/测试/nav_replay/nav_frames/edge_stats/证据缓存/文档）；
2. 恢复 `data/ui_network.json` ← `data/ui_network_v2.json`（SHA256=A96CC920…）；
3. 恢复 `src/dfauto/uinav.py` ← `_backups/stage3_pre_20261115_180852/src_dfauto_uinav.py`；
4. 重跑阶段 2 基线：`python tools/stage2_accept.py`（回滚后其图/哈希子项恢复有效）；
5. 兜底：阶段 0/1/2 快照。不涉及数据/配置/游戏资产。

---

## 6. 修复/回滚演练与 SHA256

- 修改前：`docs/audit/stage3_logs/sha256_manifest_before.txt`（159 文件）
- 修改后：`docs/audit/stage3_logs/sha256_manifest_after.txt`（167 文件）
- 差异：修改 1（`uinav.py`）/ 新增 8（nav_replay/3 测试/4 工具）/ 删除 0（`sha256_diff.md`）；
  另 data 变更：`ui_network.json`（v3）、`node_recognition_evidence.json`、`edge_stats.jsonl`、
  `ui_network_v2.json` 快照、`tests/fixtures/nav_frames/`。
- 恢复演练：`restore_drill.log` —— 从 v2 恢复校验 hash → `_audit_graph.py` 可运行 →
  恢复 v3 校验 hash → `test_network_v3.py` 19/19。
- 备份：`_backups/stage3_pre_20261115_180852/`、`_backups/stage3_post_20261115_182500/`。

## 7. 结论

阶段 3 在允许的离线范围内完成：网络 v3 结构修复、带权搜索、retry/失败出口、回放框架与
分级覆盖率全部交付并通过验收；审计 §9 中"每边 ≥3 帧覆盖"因样本不足明确 NOT MET（UNKNOWN），
真实执行类项目 BLOCKED。**已停止，等待人工审查与阶段 4 授权；未开始阶段 1.5/3.5/4。**
