# PHASE_2_PLAN.md — 阶段 2（Perception 感知层抽象与统一）实施计划

- 版本：v1.0（2026-11-15，阶段 2 启动）
- 正式依据：`docs/audit/架构审计_DFAuto_2026-11-15.md` §3（视觉识别）、§7（目标架构 L1）、
  §8 改进 1、§9 阶段 2（`:584-590`）
- 上游：阶段 1 已完成（`docs/audit/DFAuto_阶段1_完整实施报告.md`）
- 进度：`docs/tasks/PHASE_2_PROGRESS.md`；报告：`docs/audit/DFAuto_阶段2_完整实施报告.md`

## 1. 目标

在不重写旧 GUI/旧业务、不启动游戏的前提下，建立统一感知层：

- `src/dfauto/perception.py`：Frame（一帧复用）+ OCR 单例 + 命名 ROI + 模板注册 +
  状态识别（ui_network 唯一事实源）+ 内容寻址缓存 + 计数/测量模式；
- 数据迁移：`data/rois.json`、`data/anchors.json`、`data/templates/index.json`
  （+ legacy 快照 `data/state_screens.json`），全部带 `calibrated/source`；
- 消除重复实现：fastio `_FastEngine` → Perception 引擎；模板匹配入口仅 perception；
  `ui_map.SCREENS` 降级为 legacy 适配；业务模块直接 OCR/模板调用 = 0；
- 兼容：`legacy=True` 回退旧 `Ocr`；`FastAgentIO/AgentIO/templates.Templates`
  公开签名不变；旧 GUI 经 LegacySessionController + legacy adapter 继续工作；
- 视觉测试样本库 + 回归/ROI 映射/兼容/性能测试，一条命令验收。

## 2. 子任务与依赖

| # | 子任务 | 依赖 | 状态 |
|---|---|---|---|
| P1 | 读取审计/代码，备份与 SHA256 基线 | 阶段 1 | ✅ |
| P2 | `perception.py`（Frame/OCR 单例/ROI/模板/状态/缓存/legacy/计数） | P1 | ✅ |
| P3 | `tools/perception_migrate.py` 生成 rois/anchors/state_screens/templates index | P2 | ✅ |
| P4 | 消费方统一：templates/fastio/uinav/session/flows/sellflow/gui/app/vision | P2/P3 | ✅ |
| P5 | 视觉样本库 `tests/fixtures/screens` + 基线索引（不启动游戏） | P3 | ✅ |
| P6 | 新增测试：perception / vision_regression / perception_compat | P4/P5 | ✅ |
| P7 | 性能/准确性对比 `tools/stage2_perf.py` + 一键验收 `tools/stage2_accept.py` | P6 | ✅ |
| P8 | SHA256 前后清单、恢复演练、文档/报告/路线图/状态/风险 | P7 | ✅ |

## 3. 修改范围

**新增**：`src/dfauto/perception.py`、`tools/perception_migrate.py`、
`tools/build_vision_fixtures.py`、`tools/stage2_perf.py`、`tools/stage2_accept.py`、
`tests/test_perception.py`、`tests/test_vision_regression.py`、`tests/test_perception_compat.py`、
`tests/fixtures/screens/*`、`data/{rois,anchors,state_screens}.json`、
阶段 2 文档/ADR/日志。

**修改**：`src/dfauto/{templates,fastio,uinav,session,flows,sellflow,vision,gui,app}.py`、
`data/templates/index.json`、`DFAuto_ROADMAP.md`、`DSH_WORK_RULES.md`、`README_开发日志.txt`。

**禁止**（阶段 2）：
- 改游戏业务操作逻辑/提交行为（上架/购买/制造/兑换路径与闸门）；
- 改 Agent 通信协议、`tools/live_agent.py`、`config/config.yaml`、`data/ui_network.json`；
- 启动游戏/任何游戏内操作/真实 Agent 输入；
- 阶段 3 UI 网络 v3、阶段 3.5 回放体系、阶段 1.5 总线协议优化。

## 4. 验收标准（审计 §9 阶段 2 + 本次补充）

1. 业务模块直接 OCR/模板调用 = 0；
2. 识别耗时基线下降 ≥30%（与阶段 0 整帧基线对比，可重复测量）；
3. 整帧识别调用次数 = 0，除非显式 `roi="full"`；
4. 旧 GUI 仍可运行（经 LegacySessionController + 兼容 adapter；实跑 BLOCKED，导入 smoke 通过）；
5. 现有离线回归全过（旧 70 + M1 49 + 阶段 1 86 + 阶段 2 97 = **302** 断言）；
6. 新增视觉测试、ROI 坐标映射测试、legacy=True 回退测试通过；
7. 重要旧接口签名兼容；识别准确性无明显退化（fixture Jaccard/召回 + 状态一致）；
8. 修改前后 SHA256 记录齐全、恢复演练完成；
9. 不删除/弱化测试（验收脚本内置断言数下限）。

## 5. 风险与应对

| 风险 | 应对 |
|---|---|
| 改 OCR 引擎/调用链导致准确性退化 | 以 legacy Ocr 为准确率基线做 fixture 回归；新引擎与基线 Jaccard≥0.90、召回≥0.85 |
| 坐标映射错误（局部坐标当整帧） | ROI OCR 返回整帧坐标；单测/回归逐框检查 ROI 边界 |
| 未校准数据被用于点击 | `roi(name)`/`anchor()` 默认拒绝未校准；测试覆盖 |
| 缓存过期导致误识别 | 只做**内容寻址**缓存（同像素同结果），不做时间缓存；测量模式可关闭 |
| 旧接口断裂 | 只委托/薄壳，不改签名；兼容测试 + 全量 py_compile + `live_cli --help` |
| 性能测量受机器波动 | 同轮次对比 + 阶段 0 日志基线；输出 P50/P95/调用计数；真实延迟 BLOCKED |

## 6. 回滚方案

1. 删除 `src/dfauto/perception.py`、3 个新测试、4 个新工具、`tests/fixtures/`、
   阶段 2 新增 `data/{rois,anchors,state_screens}.json`（`api` 恢复）；
2. 从 `_backups/stage2_pre_20261115_163415/` 恢复 15 个被改文件（SHA256 校验）：
   `templates.py/fastio.py/uinav.py/session.py/flows.py/sellflow.py/gui.py/app.py/vision.py/
   anchors.py/ui_map.py/ocr.py/data/templates/index.json/tools/build_templates.py/tests/test_templates.py`；
3. 重跑 `python tools/stage1_accept.py`（应回到阶段 1 基线：22/22、205 断言）；
4. 兜底：阶段 0 快照 / 阶段 1 后快照 `_backups/stage1_post_20261115_161510/`。

## 7. 测试与证据

- 16 个脚本 302 断言：`python tools/stage2_accept.py`；
- 视觉样本与基线：`tests/fixtures/screens/index.json`（6 张实机截图，含 SHA256 与 legacy 基线）；
- 性能/准确性：`docs/audit/stage2_logs/perf_stage2.json`；
- SHA256：`docs/audit/stage2_logs/sha256_manifest_{before,after}.txt`、`sha256_diff.md`；
- 恢复演练：`docs/audit/stage2_logs/restore_drill.log`。
