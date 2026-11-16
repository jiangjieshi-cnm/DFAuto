# PHASE_2_PROGRESS.md — 阶段 2 执行进度

- 最后更新：2026-11-15 17:00（阶段 2 收尾）
- 计划：`docs/tasks/PHASE_2_PLAN.md`；正式依据：审计 §3/§7/§8/§9 阶段 2
- 状态标记：✅ 完成 ｜ 🔄 进行中 ｜ ⬜ 待处理 ｜ ⚠️ UNKNOWN ｜ ⛔ BLOCKED

## 1. 子任务进度

| # | 子任务 | 状态 | 证据 |
|---|---|---|---|
| P1 | 读取审计/代码、备份、SHA256 基线 | ✅ | `_backups/stage2_pre_20261115_163415/`、`docs/audit/stage2_logs/sha256_manifest_before.txt` |
| P2 | `src/dfauto/perception.py` | ✅ | Frame/OCR 单例/ROI/模板/状态/内容缓存/legacy/计数；`tests/test_perception.py` 33 断言 |
| P3 | 数据迁移（rois/anchors/state_screens/templates index） | ✅ | `tools/perception_migrate.py`；`--check` PASS；33 ROI（24 校准/9 未校准） |
| P4 | 消费方统一（templates/fastio/uinav/session/flows/sellflow/vision/gui/app） | ✅ | 业务模块直接 OCR/模板调用 = 0；`cv2.matchTemplate` 仅 perception.py |
| P5 | 视觉样本库 + 基线索引 | ✅ | `tests/fixtures/screens/` 6 张实机截图 + `index.json`（SHA256/legacy 基线/UNKNOWN 页面） |
| P6 | 新增测试（perception/vision_regression/compat） | ✅ | 33+45+19 = 97 断言；连同旧回归共 302 |
| P7 | 性能/准确性对比 + 一键验收 | ✅ | `tools/stage2_perf.py`（ROI P50 498ms，降幅 65.0%，整帧=0，Jaccard 0.968/召回 0.993）；`tools/stage2_accept.py` |
| P8 | SHA256/恢复演练/文档/报告/路线图/状态/风险 | ✅ | `docs/audit/stage2_logs/`、`docs/audit/DFAuto_阶段2_完整实施报告.md` |

## 2. 最近一次成功验证

- 时间：2026-11-15 16:57（Asia/Shanghai）
- 命令：`python tools/stage2_accept.py`
- 结果：**33/33 checks PASS；16 个测试脚本共 302 条断言通过**
- 记录：`docs/audit/stage2_logs/accept_result.json`、`stage2_accept_log.txt`
- 关键子项：
  - 旧回归 70/70、M1 49/49、阶段 1 86/86、阶段 2 97/97
  - 业务模块直接 OCR/模板调用 = 0；`cv2.matchTemplate` 仅 `perception.py`
  - 命名 ROI 识别不计整帧（隐式整帧 = 0）；`legacy=True` 与旧 Ocr 输出一致
  - `config.yaml`/`ui_network.json` SHA256 未变；`_audit_graph.py` 与阶段 0 基线一致
  - 感知数据与源同步；视觉样本库 SHA256 一致；缺失页面已标 UNKNOWN

## 3. 性能 / 准确性（离线）

| 指标 | 阶段 0 基线 | 阶段 2 当前 | 结论 |
|---|---|---|---|
| 识别耗时（典型任务） | 整帧 OCR P50 = 1423 ms | 命名 ROI OCR + 模板校验 P50 = **498 ms** | **降幅 65.0%**（≥30% 达标） |
| 整帧识别次数（隐式） | 每次整帧 | **0**（仅显式 `roi="full"` 计数） | 达标 |
| OCR 调用计数（5 轮） | — | 6 次（1 预热 + 5 轮，每轮 1 ROI） | 可复现 |
| OCR 准确性 | legacy Ocr 基线 | Jaccard 0.968 / 召回 0.993 / 状态一致 | 无明显退化 |
| 模板匹配耗时 | 阶段 0 全帧 18ms | P50 27.75ms / P95 66.87ms（合成画布 10 次） | 与基线同级（输入为整帧，含多次尺度） |
| 真实截图/点击延迟 | 阶段 0 链路 ~410ms 合成 | **BLOCKED**（需游戏窗口/真实 Agent） | 未测，不伪称通过 |

## 4. 恢复位置

| 用途 | 位置 |
|---|---|
| 阶段 2 前备份（15 文件 + SHA256） | `_backups/stage2_pre_20261115_163415/` |
| 阶段 2 后快照（代码/数据/测试） | `_backups/stage2_post_*`（见实施报告） |
| 阶段 1 后快照（兜底） | `_backups/stage1_post_20261115_161510/` |
| 阶段 0 全量快照 | `_backups/stage0_20261115_144119/DFAuto_stage0_snapshot.zip` |
| SHA256 前后清单/差异 | `docs/audit/stage2_logs/sha256_manifest_{before,after}.txt`、`sha256_diff.md` |
| 恢复演练记录 | `docs/audit/stage2_logs/restore_drill.log` |

## 5. UNKNOWN

| # | 项 | 说明 |
|---|---|---|
| U1 | 未校准区域（market.* / 9 个 ROI、market 锚点）的可靠坐标 | 数据保留但接口默认拒绝；需实机重标后才能用于自动点击（阶段 3/4 前） |
| U2 | 部分页面/状态缺少截图样本（7 个 ui_map 页面、18 个 ui_network 节点） | 已在 fixtures index 标 UNKNOWN，未伪造；有实机截图后补充并重跑 `build_vision_fixtures.py` |
| U3 | 旧 GUI legacy 全帧路径的耗时/准确率是否与阶段 0 完全一致 | 仅导入 smoke + 离线 fixture 覆盖；实跑属 BLOCKED |
| U4 | `ui_network` 状态识别 vs `ui_map` 状态识别的语义差异 | 两套数据源长期并存（新/旧），阶段 3 网络 v3 时统一 |

## 6. BLOCKED（需人工/授权）

| # | 项 | 人工验证步骤 |
|---|---|---|
| B1 | 真实 Agent 只读冒烟 | 开游戏窗口后：`python tools/live_cli.py status`；`python -c "from dfauto import perception; print(perception.default().state(perception.default().capture(__import__('dfauto.controller', fromlist=['FastAgentController']).FastAgentController())))"`（只读，不点） |
| B2 | legacy GUI 实际运行 | 游戏窗口可见时 `python app.py`，仅观察日志/干跑，不提交 |
| B3 | 真实截图/点击延迟对比 | 游戏窗口下用 `tools/perf_bench.py` 记录 P50/P95，与阶段 0 报告 §5 对比 |
| B4 | 未校准 ROI/锚点实机重标 | 在交易行界面按 `tools/ui_survey.py` 流程重新采集后更新 `data/rois.json`（标 calibrated=true） |

## 7. 待处理 / 下一步

- 无进行中项。阶段 2 已停止，等待人工审查与阶段 3 授权。
- 后续（未授权不得开始）：阶段 3 UI 网络 v3、阶段 3.5 回放体系、阶段 4 业务收敛。
