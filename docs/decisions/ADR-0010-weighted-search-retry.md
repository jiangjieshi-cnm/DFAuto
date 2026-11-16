# ADR-0010：带权搜索、重试/失败出口与 v2 回滚开关

- 状态：已采纳（2026-11-15，阶段 3）
- 相关：`src/dfauto/uinav.py`（`find_path_weighted` / `_run_edge_v3` / `goto`）、
  `data/edge_stats.jsonl`

## 背景

v2 `Navigator.goto` 使用 BFS + `_run_edge` 单次尝试；任何边失败即回大厅重算（审计 §4.4/§4.5）。
阶段 3 要求"BFS→带权搜索"，"一次边失败 ≤2 次重试内恢复或按 on_error_next 换路"，
同时保留旧 `_run_edge` 实现以便回滚。

## 选择

- **带权搜索**：`find_path_weighted(src,dst)` 用 Dijkstra，边权取 v3 `weight`
  （预计耗时秒 + 基础开销 + 风险罚）；支持 `from_any` 与通配 `"*"` 起点；
  支持 `max_risk` / `allowed_verify` 过滤（供测试/保守模式）。
- **导航执行**：`goto()` 在 v3 网络且 `weighted=True` 时用带权路径 + `_run_edge_v3`；
  `weighted=False` 时完全走旧 BFS + `_run_edge`（回滚开关，构造参数）。
- **重试/失败出口**：`_run_edge_v3` 按 `edge.retry`（默认 1 → 总 2 次）重试；
  最终失败后 `on_error_next`（边级→节点级）换路：lobby 走 `home()`，
  其他节点走 `goto(target)`，换路深度上限 2 防递归；返回 `ok/rerouted/failed`。
  `goto` 在 `rerouted` 后重新定位并重算路径（不再一律 home）。
- **边统计**：`data/edge_stats.jsonl` 由监督层写；本阶段创建**空文件**（无伪造记录）。
  `load_edge_stats()` 存在记录时按失败率调整权重；空文件为 no-op。
- **安全边界**：所有边 `submit=false`；ESC/出售表单边标记 `nav_only` 与高风险权重。

## 备选方案

1. 用 BFS/DFS + 手工跳数：无法表达耗时/风险，弃用；
2. A* + 启发式：无可靠距离估计，收益低，弃用；
3. 失败即回大厅（v2 行为）：审计明确要求局部恢复，弃用（但保留为回滚路径）；
4. 引入 networkx：无必要新增依赖，弃用。

## 理由

- 权重字段与 schema 同源，便于后续用真实统计在线校准；
- 重试/换路逻辑通过 mock IO 单测（retry 命中、rerouted、failed、深度限制），
  不依赖真实游戏；
- 回滚开关保证 v2 网络+BFS 随时可用，符合"保留旧 `_run_edge`"要求。

## 影响

- 导航失败可局部恢复（回放 mock 验证通过率 100%），真实点击执行仍 BLOCKED；
- `edge_stats.jsonl` 为空期间权重为静态估计（UNKNOWN，见阶段 3 进度表 U5）；
- `goto` 的日志/路径格式带上边 id 与权重，便于问题定位。
