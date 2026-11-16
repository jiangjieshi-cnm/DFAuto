# PHASE_3_PLAN.md — 阶段 3（UI 网络 v3 + 回放回归）实施计划

- 版本：v1.0（2026-11-15，阶段 3 启动）
- 正式依据：`docs/audit/架构审计_DFAuto_2026-11-15.md` §4（UI 网络审计）、§7（L2）、
  §8 改进 2、§9 阶段 3（`:592-598`）
- 上游：阶段 2 已完成（`docs/audit/DFAuto_阶段2_完整实施报告.md`，用户已接受离线交付）
- 进度：`docs/tasks/PHASE_3_PROGRESS.md`；报告：`docs/audit/DFAuto_阶段3_完整实施报告.md`

## 1. 目标（审计 §9 阶段 3）

1. UI 网络 schema v3：节点补 `algorithm/roi/阈值/max_times/on_error_next`；
   边补 `timeout/retry/weight/verify/subroutine`（以及 `cost/risk/on_error_next/submit/enabled`）；
2. 修复悬空边/孤儿节点；补齐 `market_item_detail`、`market_sell_dialog` 交互路径；
   BFS → 带权搜索；新增 `data/edge_stats.jsonl`（监督层写，本阶段为空文件，不伪造）；
3. 建立截图回放回归：严格区分真实截图 / 合成测试帧 / UNKNOWN，缺样本页面/节点标 UNKNOWN，
   不伪造覆盖率。

## 2. 子任务与依赖

| # | 子任务 | 依赖 | 状态 |
|---|---|---|---|
| T1 | 读取规则/状态/审计§4/uinav 代码；备份与 SHA256 基线；B3 perf_bench 副作用检查 | 阶段 2 | ✅ |
| T2 | 回放帧库：从已有截图离线构建 nav_frames（不启动游戏），记录 OCR 基线/节点 | T1 | ✅ 22 帧/8 节点 |
| T3 | `tools/network_migrate.py`：v2→v3 schema、结构修复、ROI 证据、权重、校验 | T2 | ✅ |
| T4 | `uinav.py`：带权搜索、retry/on_error_next、v2 回滚开关；`data/edge_stats.jsonl` 空文件 | T3 | ✅ |
| T5 | `src/dfauto/nav_replay.py` + `tools/nav_replay.py`：回放/覆盖率（real/synthetic/UNKNOWN） | T3/T4 | ✅ |
| T6 | 测试：network_v3 / nav_weighted / nav_replay（含旧测试全量回归） | T3~T5 | ✅ 51 断言 |
| T7 | 一键验收 `tools/stage3_accept.py`、SHA256、恢复演练 | T6 | ✅ |
| T8 | 文档/ADR/进度/项目状态/风险/路线图/报告 | T7 | ✅ |

## 3. 修改范围

**新增**：`tools/network_migrate.py`、`tools/build_nav_frames.py`、`tools/nav_replay.py`、
`tools/stage3_accept.py`、`src/dfauto/nav_replay.py`、
`tests/test_network_v3.py`、`tests/test_nav_weighted.py`、`tests/test_nav_replay.py`、
`tests/fixtures/nav_frames/*`、`data/node_recognition_evidence.json`、`data/edge_stats.jsonl`（空）、
阶段 3 文档/ADR/日志。

**修改**：`data/ui_network.json`（v3；v2 冻结为 `data/ui_network_v2.json`）、
`src/dfauto/uinav.py`、`DFAuto_ROADMAP.md`、`DSH_WORK_RULES.md`、`README_开发日志.txt`、
`docs/AGENT_OPERATING_PROTOCOL.md`。

**禁止**：
- 改业务/提交逻辑（买/卖/制造/兑换）、Agent 协议、`config.yaml`、`tools/live_agent.py`；
- 启动游戏/真实 Agent 命令/真实键鼠；
- 未校准 ROI/锚点用于自动点击；
- 阶段 1.5/3.5/阶段 4 工作。

## 4. 验收标准（审计 §9 阶段 3 + 补充）

1. 结构校验 0 悬空 / 0 孤儿；
2. 回放回归中**每条边至少 3 帧覆盖**（真实帧才算；本阶段重新判定，见 §5 风险）：
3. 导航回放通过率 ≥90%（首轮）；
4. 一次边失败可在 ≤2 次重试内恢复或按 `on_error_next` 换路（不再一律 home）；
5. 旧 `_run_edge` 保留、开关可回退 BFS（`weighted=False`）；
6. 现有离线回归全过（阶段 3 累计 353 断言）；
7. 缺失样本页面/节点标 UNKNOWN，覆盖率不伪造；未校准坐标不用于自动点击；
8. SHA256 前后记录、恢复演练、一键验收。

## 5. 风险与已知限制

| 风险/限制 | 应对 |
|---|---|
| 实机截图样本不足：无法给每条边凑齐 3 帧真实覆盖 | 回放帧库从已有 376 张候选截图离线挑选（22 帧/8 节点）；**其余边如实标 synthetic/UNKNOWN，报告"每条边 ≥3 真实帧覆盖 NOT MET"**，不伪造 |
| v3 结构修复新增节点的识别能力未验证（nav_* 等） | 节点 `recognition.algorithm=unknown`、`verify=unknown`；不参与真实识别覆盖 |
| 带权搜索/重试逻辑错误导致错误换路 | 单测（Dijkstra vs 暴力枚举、retry/on_error_next、回滚开关）+ mock 回放；真实执行 BLOCKED |
| ESC/出售表单路径有安全风险（审计 §4.5） | 边标 `nav_only`、`submit=false`、高风险权重；回放中全部 mock，不发送真实按键 |
| `perf_bench.py` 会发送真实点击 | 仅静态检查（发现 `io.click` 两处），**未执行**；B3 仍需单独授权 |
| 回放帧 OCR 基线随引擎变化 | 帧索引记录 OCR 行基线；locate 回放只做可重复性验证，不声称人工标注准确率 |

## 6. 回滚方案

1. 删除阶段 3 新增文件（工具/测试/nav_replay/nav_frames/edge_stats/证据缓存）；
2. 恢复 `data/ui_network.json` ← `data/ui_network_v2.json`（v2 冻结源，SHA256=A96CC920…）；
3. 恢复 `src/dfauto/uinav.py` ← `_backups/stage3_pre_*/src_dfauto_uinav.py`；
4. 重跑 `python tools/stage2_accept.py`（阶段 2 验收历史基线；注意其图/哈希子项在阶段 3 有意失效，
   仅在回滚后恢复有效）或按阶段 2 报告命令重跑测试；
5. 兜底：阶段 0/1/2 快照。

## 7. 验证与证据

- 一键验收：`python tools/stage3_accept.py`（19 脚本 / 353 断言 / 47 checks）；
- 回放：`python tools/nav_replay.py` → `docs/audit/stage3_logs/replay_report.json`、`replay_coverage.md`；
- 迁移：`python tools/network_migrate.py --check`；
- 结构/回归测试：`tests/test_network_v3.py`、`test_nav_weighted.py`、`test_nav_replay.py`；
- SHA/演练/安全：`docs/audit/stage3_logs/{sha256_manifest_*,sha256_diff.md,restore_drill.log,safety_evidence.log}`。
