# DFAuto Debug Console 开发报告（D1–D4 只读版）

- 日期：2026-11-17
- 状态：**D1–D4 已实现并验证；D5（真实单步/dry-run 预览）未接入**
- 边界：独立模块；不改 `gui.py`、不改 Controller/Perception/UI Network、不改 6J 业务、无真实键鼠动作。

## 1. 已实现能力

| 需求 | 实现 | 验证 |
|---|---|---|
| 实时游戏截图 | `DebugCapture` → `GameSession.shot()`；可暂停/恢复 | 真实 `--once` + GUI 实机 |
| OCR 文字/置信度/坐标 | `Perception.ocr`；Canvas 框 + OCR 列表 | 真实 19–21 行；模型测试 |
| ROI 可视化 | `RoiRegistry` 33 个；全部/选中叠加 | 真实截图；GUI/模型测试 |
| 当前 State | `recognize_page` + `RecognitionResult` | 真实 lobby；模型测试 |
| UNKNOWN/warnings | `unknown_reasons` + facility unknown fields | 无文本 UNKNOWN 测试 |
| 实时日志 | `after` + queue；单帧/实时日志 | GUI 测试 |
| 单次截图/识别 | 工具栏按钮；后台线程 | GUI 测试 |
| 暂停/恢复 | 只暂停 Debug 刷新；不影响主程序 | GUI/代码 |
| 模板结果 | “模板扫描”只读匹配当前帧 | GUI fake + 真实 API |
| 手动 ROI | 内存坐标校验；独立 `data/debug_rois.json`；不覆盖 `data/rois.json` | GUI 测试 |
| 保存证据 | `_shots/debug_console/*.png` + JSON | 模型测试 |

## 2. 文件

```text
src/dfauto/debug_console/
  __init__.py
  __main__.py
  model.py       # DebugSnapshot / RoiOverlay / TemplateHit（纯数据）
  capture.py     # GameSession + Perception + recognize_page（只读）
  ui.py          # 独立 Tk 窗口
docs/debug_console/README.md
tests/test_debug_console_model.py
tests/test_debug_console_gui.py
docs/testing/debug_console_real_smoke.py
```

## 3. 验证

### 离线

- `tests/test_debug_console_model.py`：**17/17 PASS**
- `tests/test_debug_console_gui.py`：**19/19 PASS**
- 覆盖：snapshot schema、UNKNOWN、ROI 映射、证据保存、窗口/控件、异步截图、手动 ROI 校验、模板扫描、关闭。

### 真实游戏

- `python -m dfauto.debug_console --once`：退出 0；state=lobby，OCR 21 行，ROI 33，960×540；JSON 正常。
- `docs/testing/debug_console_real_smoke.py`：**7/7 PASS**
  - 窗口创建、真实截图/OCR 到达、画面渲染、OCR 列表、ROI 列表、控制台截图、正常关闭。
  - 截图：`docs/testing/debug_console/real_console.png`
  - 结果：`docs/testing/debug_console/real_console_result.json`

### 安全

- 无制造/购买/出售/领取/升级按钮；
- 无 `click/key/wheel` 调用；
- 不修改 `data/rois.json`/`config/config.yaml`；
- 手动 ROI 仅写独立 `data/debug_rois.json`。

### 全量回归

- 加入 Debug Console 测试后：**47 个脚本**；
- 单轮结果：46/47 PASS，1 个 `test_e2e_mock` 因 Mock 窗口焦点丢失失败（无产品断言失败）；
- 隔离复跑 `tests/test_e2e_mock.py`：**15/15 PASS，168.1s**；日志 `docs/testing/logs/test_e2e_mock_isolated_after_debug.log`；
- 有效结果：**47/47，1146 断言**（45 个原有 1110 + Debug Console 36）；
- Debug Console 专项：模型 17/17、GUI 19/19。
- 阶段 6 后（2026-11-17 12:45）全量更新：**49 脚本 / 49 PASS / 1182 断言**，
  见 `docs/audit/DFAuto_POST_DEBUG_IMPLEMENTATION_REPORT.md` §9。

## 4. 已知限制

1. **D5 未做**：真实单步动作/UI Network 边预览未接入；v1 严格只读。
2. 主 GUI 已加“打开调试窗口”入口（阶段 6，源码模式）；EXE 模式提示使用
   `启动DebugConsole.bat`；仍有独立启动方式 `python -m dfauto.debug_console`。
3. 模板扫描按单个语义扫描，不做全语义并行。
4. 产品图标名称仍 `UNKNOWN/NOT_IMPLEMENTED`，不猜测。
5. 真实 1920×1080、真实 Agent 动作命令等边界沿用测试收尾报告中的 BLOCKED 项。

## 5. 回退锚点

- `_backups/debug_console_20261117_004532/`
- 156 文件 / 9.2 MiB；`SNAPSHOT_MANIFEST.txt` SHA256 0 不一致。
- 主 GUI/核心未改；回退只需移除 `src/dfauto/debug_console/` 与新增测试/文档，或按锚点恢复。

## 6. 下一阶段

- D5：UI Network 边 dry-run 预览（仅显示 from/to/steps/verify/retry/risk，不发键鼠）；
- 主 GUI 增加“打开调试窗口”按钮（不改现有布局）；
- 将 Debug Console 测试纳入全量 tests 门禁；
- 可选：手动 ROI 草案加载/恢复、模板多语义扫描。
