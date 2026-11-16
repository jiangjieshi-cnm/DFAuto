# ADR-0005：感知层接口与统一调用链（L1）

- 状态：已采纳（2026-11-15，阶段 2）
- 相关：`src/dfauto/perception.py`、`templates.py`、`fastio.py`、`uinav.py`、`sellflow.py`

## 背景

阶段 1 完成后，执行层已统一（Controller），但识别仍是分散的：fastio 自带 OCR 引擎、
uinav 又建一个 Ocr、session 第三份、模板匹配在 templates/vision/sellflow/fastio 各写一遍；
`ui_map.SCREENS` 与 `ui_network.nodes` 两套状态分类器并存。审计 §3.4/§7 要求
感知层统一为：Frame（一帧复用）→ OCR(roi_name) → match(tpl_name, roi) → state()。

## 选择

- 新增 `Perception` 作为 L1 统一入口：
  - `Frame`：截图只发生一次，OCR/模板/差分复用同一 ndarray；
  - `ocr(frame_or_img, roi="full"|name|tuple, scale, use_cache)`：ROI 名称解析 + OCR，
    返回整帧像素坐标 `TextLine`；`roi="full"` 是唯一显式整帧入口；
  - `match(frame, template_name, roi)` / `match_raw(img, tpl)`：模板匹配唯一底层入口；
  - `state_from_lines(lines, graph)`：ui_network 数据驱动的统一状态识别；
  - `metrics()`：ocr_calls/full_frame_calls/roi_ocr_calls/template_calls/P50/P95；
  - `legacy=True`：旧 `Ocr` 路径 + `ui_map.classify`（旧栈兼容）。
- 业务/导航模块通过 Perception 获取识别结果：
  - `sellflow` 改用 `Perception.ocr_dicts`（dict 兼容格式，识别由 Perception 执行）；
  - `flows` 的模板兜底改用 `Perception.templates_matcher()`；
  - `uinav.AgentIO.cap` 改用 `Perception.ocr(roi="full")`，`Navigator.locate` 委托
    `Perception.state_from_lines`（分类器单一实现）；
  - 旧 session/gui/app 只允许通过 `perception.legacy_ocr()` 取单例。

## 备选方案

1. 让业务层直接调用 `cv2`/RapidOCR：与"接口先行"冲突，弃用；
2. 保留 fastio/uinav 各自引擎、仅加协议：无法消除双 OCR/重复初始化，弃用；
3. 把 Perception 做成命名空间函数：状态/缓存/计数需实例状态，弃用。

## 理由

- 单例引擎 + 单帧复用 + 内容缓存显著减少重复推理；
- 所有 ROI/模板/状态数据都有唯一来源与校准标记，便于测试与后续阶段；
- legacy 路径可随时回退，不要求阶段 2 重写旧 GUI。

## 影响

- 业务模块直接 OCR/模板调用降为 0（验收脚本 grep 证据）；
- 旧栈仍走 legacy 路径（`session.read` 全帧），属兼容范围，阶段 4 再收敛；
- `ui_map.SCREENS` 仅作为 legacy adapter 保留（`data/state_screens.json` 为其快照）。
