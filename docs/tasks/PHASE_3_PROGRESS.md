# PHASE_3_PROGRESS.md — 阶段 3 执行进度

- 最后更新：2026-11-15 18:25（阶段 3 收尾）
- 计划：`docs/tasks/PHASE_3_PLAN.md`；正式依据：审计 §4/§7/§8 改进 2/§9 阶段 3
- 状态：✅ 完成 ｜ 🔄 进行中 ｜ ⬜ 待处理 ｜ ⚠️ UNKNOWN ｜ ⛔ BLOCKED

## 1. 子任务进度

| # | 子任务 | 状态 | 证据 |
|---|---|---|---|
| T1 | 读规则/状态/审计 §4/uinav；备份/SHA256；perf_bench 副作用检查 | ✅ | `docs/audit/stage3_logs/sha256_pre_stage3.txt`；B3 结论见 §4 |
| T2 | 回放帧库（已有截图离线构建） | ✅ | `tests/fixtures/nav_frames/`（16 新帧 + 6 stage2 帧 = **22 真实帧 / 8 节点**）；`nav_frames_build.log` |
| T3 | 网络 v2→v3 迁移 + 结构修复 + ROI 证据 + 权重/校验 | ✅ | `data/ui_network.json` v3.0（25 节点/48 边；0 悬空/0 孤儿/全可达）；`node_recognition_evidence.json`；`network_migrate.log` |
| T4 | uinav 带权搜索 + retry/on_error_next + 旧 BFS 回滚开关 | ✅ | `src/dfauto/uinav.py`；`data/edge_stats.jsonl`（空，无伪造统计） |
| T5 | 回放回归 harness + 覆盖率报告（real/synthetic/UNKNOWN） | ✅ | `src/dfauto/nav_replay.py`、`tools/nav_replay.py`；`replay_report.json`、`replay_coverage.md` |
| T6 | 新增测试 + 旧测试全量回归 | ✅ | network_v3 19 + nav_weighted 13 + nav_replay 19 = **51 断言**；累计 **353** 全绿 |
| T7 | 一键验收 / SHA256 / 恢复演练 | ✅ | `tools/stage3_accept.py` **47/47 checks PASS**；`sha256_diff.md`；`restore_drill.log` |
| T8 | 文档/ADR/状态/风险/路线图/报告 | ✅ | `PHASE_3_PLAN/PROGRESS`、ADR-0009~0011、`PROJECT_STATE.json`、`RISK_REGISTER.md`、`DFAuto_ROADMAP.md`、`DFAuto_阶段3_完整实施报告.md` |

## 2. 最近一次成功验证

- 时间：2026-11-15 18:21（Asia/Shanghai）
- 命令：`python tools/stage3_accept.py`
- 结果：**47/47 checks PASS；19 个测试脚本 353 条断言全绿**
- 记录：`docs/audit/stage3_logs/accept_result.json`、`stage3_accept_log.txt`
- 关键项：v3 结构 0 悬空/0 孤儿/全可达；schema 字段齐全；submit=false；节点 ROI 仅校准；
  `network_migrate --check` 同步；v2 冻结源 SHA256 未变；回放 locate 100%（22/22）、
  mock 边回放 100%、带权路径 6/6；业务零直接 OCR/模板；`config.yaml` 未变；
  无真实 Agent 命令/无游戏窗口。

## 3. 回放覆盖率（真实/合成/UNKNOWN 分明）

| 指标 | 结果 |
|---|---|
| 真实回放帧 | 22（`tests/fixtures/nav_frames/index.json`，SHA256 校验） |
| 有真实帧的节点 | 8 / 25（lobby, specops, craft_bullets, facility_bullets, tradehall_ammo, tradehall_sell, market_sell_dialog, exchange_hub） |
| 仅合成行的节点 | 14（signature 合成，明确标注 synthetic） |
| UNKNOWN 节点 | 3（nav_仓库/nav_特战干员/nav_改枪台，无 signature/无样本） |
| 真实端点边 | 7 / 48（其中真实帧 ≥3 的仅 **6 条**：E016-E019、E044、E045） |
| 仅合成行可回放的边 | 41 / 48（mock 验证路由，不代表真实界面覆盖） |
| UNKNOWN 边 | 0（按"起点无可回放行"定义；但网络 schema 中 verify=unknown 的边 16 条，见 v3 validation） |
| 每条边 ≥3 真实帧覆盖 | **NOT MET（6/48）** —— 样本不足，按用户要求不伪造覆盖；需更多实机截图 |

## 4. B3：`tools/perf_bench.py` 副作用检查（只读静态检查，未执行）

- 结论：**该脚本会发送真实点击**：`perf_bench.py:23` 与 `:38` 均有
  `io.click(0.5, 0.5, ...)`（游戏客户区中心），并通过 AgentIO/FastAgentIO 真实执行；
  另有 `io.cap`/`io.shot`（截图）与 OCR。
- 风险：若游戏窗口存在且 Agent 在线，执行会造成**真实鼠标点击**（可能误触 UI），
  且截图/OCR 会写 `_shots`。
- 处置：**本阶段未执行**；B3 真实性能测试仍需用户单独授权（建议在人工在场、
  游戏在安全界面时进行，并明确只点无副作用区域）。
- 证据：`stage3_accept.py` 中 "perf_bench.py 静态检查确认会发送点击（未执行，需单独授权）" PASS。

## 5. 恢复位置

| 用途 | 位置 |
|---|---|
| 阶段 3 前备份 | `_backups/stage3_pre_20261115_180852/`（7 文件+SHA256） |
| 阶段 3 后快照 | `_backups/stage3_post_20261115_182500/`（12 文件 + nav_frames） |
| 阶段 0/1/2 兜底 | `_backups/stage0_*`、`stage1_post_*`、`stage2_post_*` |
| SHA256 前后/差异 | `docs/audit/stage3_logs/sha256_manifest_{before,after}.txt`、`sha256_diff.md` |
| 恢复演练 | `docs/audit/stage3_logs/restore_drill.log`（v2↔v3 切换 + 回归 19/19） |
| 网络哈希 | `docs/audit/stage3_logs/network_v3.sha256`；v2 冻结源 `data/ui_network_v2.json` |

## 6. UNKNOWN

| # | 项 | 说明 |
|---|---|---|
| U1 | 每条边 ≥3 真实帧覆盖未达成（6/48） | 已有截图不足；需用户后续提供/采集更多实机截图，重跑 `build_nav_frames.py` → `network_migrate.py` → `nav_replay.py` |
| U2 | 新增占位节点 nav_仓库/nav_特战干员/nav_改枪台 的识别与路径 | 无样本/无 signature，`recognition.algorithm=unknown`；仅消除悬空边，不参与覆盖 |
| U3 | 边执行的真实性 | 回放全部为 mock 动作；真实点击/转移未验证（禁止实机操作） |
| U4 | 节点 `ocr_roi` 识别仅 4 个节点有 ROI 证据 | 其余节点退回 signature 文本规则（如实记录 evidence） |
| U5 | `data/edge_stats.jsonl` 为空 | 监督层尚未运行，权重为静态估计；接入统计后需重新校准权重 |
| U6 | `market_item_detail` / `market_sell_dialog` 的真实交互坐标 | 新边使用示例/已观察坐标，但无回放帧的转移未验证；`market_item_detail` 无真实帧 |

## 7. BLOCKED（需人工/授权）

| # | 项 | 人工验证步骤 |
|---|---|---|
| B1 | 真实 Agent 只读冒烟 | 游戏窗口可见时 `python tools/live_cli.py status`；`Perception.capture(FastAgentController())` 只读 |
| B2 | legacy GUI 实际运行 | 游戏窗口可见时 `python app.py`，仅观察干跑 |
| B3 | 真实性能测试（**perf_bench 会点击**） | 需用户单独授权；建议人工在场、游戏在安全界面，明确允许一次无副作用点击后执行并记录 P50/P95 |
| B4 | 未校准 market ROI/锚点重标 | 交易行界面按 `tools/ui_survey.py` 重采后更新 `data/rois.json`/`anchors.json` 并置 calibrated=true |
| B5 | 更多实机回放帧（提升边覆盖） | 在安全界面下按 `tools/build_nav_frames.py` 候选目录采集截图；不得为凑覆盖率伪造 |

## 8. 阶段 2 验收脚本的说明

`tools/stage2_accept.py` 中"`ui_network.json` SHA256 未变 / `_audit_graph.py` 与阶段 0 基线一致"
两项是阶段 2 的**历史不变量**；阶段 3 有意把 `ui_network.json` 升级到 v3，因此这两项在阶段 3
之后不再成立（历史阶段 2 验收记录保留，不修改）。当前验收以 `tools/stage3_accept.py` 为准，
并以 `data/ui_network_v2.json`（冻结源 SHA256=A96CC920…）证明 v2 数据未被破坏、v3 为显式迁移。
