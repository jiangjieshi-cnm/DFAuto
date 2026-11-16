# ADR-0006：ROI / 锚点数据体系与校准策略

- 状态：已采纳（2026-11-15，阶段 2）
- 相关：`data/rois.json`、`data/anchors.json`、`tools/perception_migrate.py`、
  `src/dfauto/perception.py`（RoiRegistry / anchor）

## 背景

锚点与 ROI 分散在 `anchors.py`（27 个 ROI、101 处坐标，13 处标注待校准）、
`ui_click_map.json`（40KB 实测坐标）、`sell_page_model.json`（出售页实测几何）、
`sellflow.py`（出售页 4 个面板 ROI）。审计 §3.5 建议合并为 `data/anchors.json`
（`page.element` 命名）与 `data/rois.json`，保留来源与校准状态；
未校准点默认禁用于兜底点击。

## 选择

- `data/rois.json`：`{version, client_size, sources, rois: {name: {roi:[x0,y0,x1,y1],
  calibrated, source, note}}}`；命名 `页面.元素`（如 `production.action_roi`、`sell.grid`）；
  `full` 为保留的显式整帧入口。
- `data/anchors.json`：`{facility_names, action_text, scenes: {scene: {probe, points,
  rois, source}}}`；points 带 `x/y/calibrated/source/note`；嵌套 tabs 扁平化为
  `tabs.战斗部门` 等；`ui_click_map` 中已实机使用过的 sell_page/specops 锚点合并进来。
- **校准策略**：
  - `anchors.py` 明确注释"待校准"的（`lobby.department_entry`、`lobby.market_entry`、
    `market.*` 全部占位值）标记 `calibrated=false`；
  - `Perception.roi(name)` / `anchor(scene, point)` 默认**拒绝**未校准项并抛出
    `PerceptionError`；只有显式 `allow_uncalibrated=True` 才能读取（读取用于研究/调试，
    不得用于可靠点击）；
  - 未校准数据仍保留在数据文件中，不删除（保留来源与后续校准入口）。
- `tools/perception_migrate.py` 是唯一生成脚本（`--check` 校验与源同步，测试覆盖）；
  数据由源（anchors.py/ui_click_map/sell_page_model/sellflow）聚合，避免手工维护漂移。

## 备选方案

1. 直接在 anchors.py 上改：旧代码大量引用，风险高且无法标注校准状态，弃用；
2. 删除未校准数据：丢失后续校准线索，弃用；
3. 运行时动态从旧文件解析：无缓存/校验成本，弃用。

## 理由

- 校准状态是一等字段，"未校准不得默认用于可靠点击"可在接口层强制，而不是靠约定；
- `--check` 防止代码与数据漂移（验收脚本调用）；
- 命名 ROI 让业务层不出现数字坐标（后续阶段 3 网络节点可引用 ROI 名）。

## 影响

- 阶段 3 可直接在 ui_network 节点/边引用 ROI 名；
- 未校准的 market 区域要用于自动点击前必须先在实机上重标并改 `calibrated=true`
  （人工步骤，列入阶段 2 UNKNOWN/BLOCKED 清单）。
