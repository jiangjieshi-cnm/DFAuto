# ADR-0011：回放回归的"真实帧 / 合成帧 / UNKNOWN"分级与覆盖率诚实性

- 状态：已采纳（2026-11-15，阶段 3）
- 相关：`src/dfauto/nav_replay.py`、`tools/nav_replay.py`、`tools/build_nav_frames.py`、
  `tests/fixtures/nav_frames/index.json`

## 背景

审计 §9 阶段 3 要求"回放回归中每条边至少 3 帧覆盖"，用户要求"严格区分真实截图、合成测试帧和
模拟结果；缺少样本的页面或节点标记 UNKNOWN，不得伪造覆盖率"。现实约束：本阶段禁止启动游戏，
只有已有截图可用；48 条边不可能都凑齐 3 帧真实覆盖。

## 选择

三级证据分类，任何统计都按级别分别报告，**UNKNOWN 不计入覆盖**：

- `real`：来自 `tests/fixtures/nav_frames/` 的**真实实机截图**；
  帧索引记录源路径、SHA256、OCR 行基线（Perception 统一 OCR）、录制的 `expected_node`；
  回放时 verify 帧 SHA256，防伪造；
- `synthetic`：由节点 `signature` 文本生成的合成 OCR 行（明确 `kind=synthetic`），
  只用于验证路由/重试/换路逻辑，**不代表真实界面覆盖**；
- `unknown`：既无真实帧也无 signature 的节点（nav_* 占位节点等），
  不参与任何覆盖率/通过率统计。

覆盖率定义（文档化，避免歧义）：
- 边 `real`：两端节点均有 ≥1 帧真实帧（帧数取 min）；`real_frames ≥3` 才记为"真实达标"；
- 边 `synthetic`：至少一端无真实帧，但两端有可用 OCR 行（signature 合成）；
- 边 `unknown`：起点无可回放行。
- 动作全部由 `ReplayIO` mock（记录但不执行）；报告 disclaimer 明确"未启动游戏/未发送真实键鼠"。

`tools/nav_replay.py` 输出 `replay_report.json` + `replay_coverage.md`；验收脚本检查
"每条边 ≥3 真实帧"必须如实反映（未达标时 `pass.each_edge_real_3_frames=false`），
且 UNKNOWN 边帧数为 0。当前结果：22 真实帧/8 节点；real 边 7 条，其中 ≥3 帧 6 条
（E016-E019、E044、E045）；其余 41 条仅 synthetic；判定 **NOT MET** —— 不伪造、不算通过。

## 备选方案

1. 用真实截图重复拼凑多帧：同一帧重复计数属于伪造，弃用；
2. 全部用合成帧当"覆盖"：违反用户要求，弃用；
3. 不建回放、只做结构测试：审计明确要求回放回归，弃用；
4. 为凑 3 帧启动游戏截图：本阶段禁止游戏操作，弃用（B5 待人工/后续）。

## 理由

- 现有截图可给出 8 个节点的真实识别证据（22 帧 locate 100%），足以做回归；
- 覆盖率缺口被显式记录为 UNKNOWN/NOT MET，后续补截图即可提升，不会被误读为已验证；
- mock 动作与真实动作分离，避免"回放通过 = 实机可用"的错误推断。

## 影响

- 阶段 3 报告区分 PASS/FAIL/BLOCKED/UNKNOWN，覆盖率结论为"部分真实覆盖，未达每边 3 帧"；
- 后续补充实机截图后重跑 `build_nav_frames.py → network_migrate.py → nav_replay.py` 即可更新；
- 真实点击执行/API 行为仍需人工验证（B1/B3）。
