# DFAuto Debug Console（D1/D2/D3/D4 只读版）

这是独立于主 GUI 的**只读可视化调试窗口**，复用现有 `GameSession`、`Perception`、
`StateGraph`、`RecognitionResult`、ROI 注册表和模板匹配；不启动自动化、不点击游戏。

## 启动

```bat
cd /d D:\DELL\Documents\DFAuto
.venv\Scripts\python.exe -m dfauto.debug_console
```

无 GUI 单次抓取（适合脚本/远程检查）：

```bat
.venv\Scripts\python.exe -m dfauto.debug_console --once
```

可选：

- `--interval 1.5`：实时刷新间隔秒数；
- `--config path\to\config.yaml`：指定配置。

## 功能

| 功能 | 状态 |
|---|---|
| 实时游戏截图 | 支持；可暂停/继续 |
| OCR 文字、置信度、归一化坐标 | 支持，左侧画面有 OCR 框 |
| ROI 区域可视化 | 支持；可勾选显示全部 ROI |
| 当前 State / confidence / evidence / recognition_source | 支持 |
| UNKNOWN / warnings / facility 未知字段 | 支持独立面板 |
| 实时日志 | 支持 |
| 单次截图/识别 | 支持；与实时独立 |
| 暂停/恢复 | 仅暂停 Debug 刷新，不影响主程序/Supervisor |
| 模板匹配结果 | “模板扫描”按钮，按语义扫描当前帧 |
| 手动 ROI 调整 | 内存生效；可保存到 `data/debug_rois.json`（不覆盖 `data/rois.json`） |
| 单步执行真实游戏动作 | **不提供**；只读 v1 |
| 业务按钮（制造/购买/出售/领取/升级） | **不提供** |

## 安全边界

- 默认只读：没有 click/key/wheel 调用；
- 不自动前台/不自动启动游戏；
- 不写入 `config/config.yaml`、`data/rois.json`、`data/ui_network.json`；
- 手动 ROI 只写独立 `data/debug_rois.json`；
- 暂停/继续只影响 Debug Console 的刷新，不改变 Supervisor 状态。

## 证据

- `--once` 会输出 JSON，包含 `state/confidence/lines/rois/metrics`；
- 窗口“保存证据”写 `_shots/debug_console/*.png` + `*.json`；
- 测试：`tests/test_debug_console_model.py`、`tests/test_debug_console_gui.py`。

## 设计参考

`docs/audit/productization_20261116/DEBUG_CONSOLE_DESIGN.md`  
`docs/audit/productization_20261116/DFAUTO_BRAIN_IMPROVEMENT_PLAN.md`

本实现对应 D1–D4（数据模型、只读窗口、模板/UNKNOWN/日志/暂停、手动 ROI）；
D5 单步 dry-run 与主 GUI“打开调试窗口”入口尚未接入。
