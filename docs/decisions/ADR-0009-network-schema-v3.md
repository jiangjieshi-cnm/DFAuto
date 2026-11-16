# ADR-0009：UI 网络 schema v3（节点识别字段 + 边执行字段）

- 状态：已采纳（2026-11-15，阶段 3）
- 相关：`data/ui_network.json` v3.0、`data/ui_network_v2.json`（冻结源）、`tools/network_migrate.py`

## 背景

审计 §4 与 §9 阶段 3 指出：v2 网络 43 条边中 `timeout/retry/on_fail/on_error/weight/cost/max_times`
覆盖全为 0/43；节点 ROI 0/22、无算法/阈值/失败出口；存在 3 条悬空边、2 个孤儿节点、
19/22 可达。导航失败只能"一律回大厅"，无法局部恢复。

## 选择

v2 → v3 字段（保持 v2 字段与工具兼容，全部新增字段均为可选：

节点：
```
recognition: {
  algorithm: "ocr_roi" | "signature" | "unknown",
  rois: [已校准 ROI 名], threshold: int(=min_hits), max_times: int,
  on_error_next: 节点名|null, verify: "fixture"|"synthetic"|"unknown",
  frames_real: int, frames_synthetic: int, evidence: str
}
```
边：
```
id, from(可为 null 当 from_any), to, type, steps,
timeout(s), retry(int, 总尝试=retry+1), cost(ms), risk(0~1), weight,
verify("fixture"|"synthetic"|"unknown"), on_error_next, subroutine,
submit(恒 false), enabled, expect_any, require_text
```
- `weight = cost_ms/1000 + 1.0 + 4*risk`；`risk`：fixture .05 / synthetic .20 / unknown .50；
  通配 ESC 边 risk=0.90（高风险，搜索时尽量避开）。
- 结构修复：新增 3 个占位节点（nav_仓库/nav_特战干员/nav_改枪台，algorithm=unknown）；
  esc_menu 增加"任意页 ESC → esc_menu → lobby"高风险管理边；
  market_sell_dialog 增加"出售页 ↔ 上架表单"交互边；market_item_detail 增加购买页入口边。
- `data/ui_network_v2.json` 冻结为迁移源（SHA256=A96CC920…，与阶段 0 基线一致）；
  `network_migrate.py` 是唯一生成器，`--check` 校验同步；v2 数据不被原地破坏。
- 节点 `ocr_roi` 证据规则：只允许与节点语义匹配的校准 ROI 前缀，且必须在该节点
  **真实回放帧**上真实 OCR 出签名 token；不满足则退回 `signature`，不虚报。

## 备选方案

1. 原地修改 v2 文件：无法对比/回滚，弃用；
2. 新文件 v3 但删除 v2 字段：旧工具/审计脚本依赖，弃用；
3. 让网络直接引用未校准 market ROI：违反阶段 2/3 安全约束，弃用；
4. 为凑 0 悬空/0 孤儿而编造节点 signature：会伪造识别能力，弃用（占位节点明确 algorithm=unknown）。

## 影响

- 25 节点/48 边：0 悬空、0 孤儿、全节点可达；`submit=false` 全部导航边；
- 节点 verify：8 fixture / 17 unknown（未知节点明确标记）；
- 边 verify：32 synthetic / 16 unknown（无真实转移验证，如实标注）；
- 旧 `uinav` 代码路径仍可读 v3（新增字段可选），回滚只需换回 v2 文件。
