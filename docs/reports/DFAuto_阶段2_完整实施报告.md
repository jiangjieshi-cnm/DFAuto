# DFAuto 阶段 2 完整实施报告（Perception 感知层抽象与统一）

- 日期：2026-11-15
- 正式依据：`docs/audit/架构审计_DFAuto_2026-11-15.md` §3（视觉识别）、§7（L1 架构）、
  §8 改进 1、§9 阶段 2（`:584-590`）
- 计划/进度：`docs/tasks/PHASE_2_PLAN.md`、`docs/tasks/PHASE_2_PROGRESS.md`
- 路线图：`DFAuto_ROADMAP.md`（阶段 2 已更新为 ✅ 完成）
- 结论：**阶段 2 可安全执行的验收项全部通过（302 断言、一键验收 33/33、识别降幅 65%、
  准确性无退化）；真实 Agent / legacy GUI 实跑 / 真实延迟 / 未校准 ROI 重标为 BLOCKED（需人工），未伪称通过。**

---

## 1. 做成了什么

### 1.1 统一感知模块 `src/dfauto/perception.py`

| 能力 | 实现 |
|---|---|
| Frame（一帧复用） | `Frame(img, ts, seq, source)`；`Perception.capture(controller)` 只调用一次截图 |
| OCR 单例 | `_engine()` 进程级单例（`RapidOCR` + `data/rapidocr_fast.yaml`，与旧 fastio 同源）；`legacy_ocr()` 旧 `Ocr` 单例 |
| ROI 名称解析 | `data/rois.json`（33 ROI；`full` 为唯一显式整帧入口）；`roi()` / `crop()` / `anchor()` |
| 模板注册 | `data/templates/index.json`（11 UI 模板 + 5 物品模板 + 语义映射）；`match()` / `match_raw()` |
| 状态识别 | `StateGraph` 由 `data/ui_network.json` 驱动（require/negative/signature/min_hits/priority）；`state_from_lines()` |
| 缓存 | 内容寻址（`md5(crop)+scale+min_score`）LRU；`use_cache=False` 测量模式；无 TTL（ADR-0007） |
| 计数/度量 | `metrics()`：ocr_calls / cache_hits / full_frame_calls / roi_ocr_calls / template_calls / P50/P95 |
| legacy 回退 | `Perception(legacy=True)` → 旧 `Ocr.read` + `ui_map.classify`（ADR-0008） |
| 校准策略 | 未校准 ROI/锚点默认抛 `PerceptionError`；`allow_uncalibrated=True` 仅供研究（ADR-0006） |

### 1.2 数据迁移（统一来源 + 校准标记）

- `data/rois.json`：33 个命名 ROI（**24 校准 / 9 未校准**；未校准 = `market.*` 占位值）；
  来源含 `anchors.py`、`ui_click_map.json`（sell.grid 等实测）、`sell_page_model.json`、`sellflow.py`。
- `data/anchors.json`：13 个场景的 probe/points/rois（含 `ui_click_map` 已实机使用的
  sell_page/specops/market_item_detail 锚点）；`lobby.department_entry`、`lobby.market_entry`、
  `market.*` 标记 `calibrated=false`。
- `data/templates/index.json`：`item_templates`（5）+ `ui_templates`（11）+ `semantics`
  （craft/replenish/abort/confirm/continue/idle/specops_tab/mode_fenghuo）。
- `data/state_screens.json`：`ui_map.SCREENS` 的 legacy 快照（11 页），旧栈专用。
- `tools/perception_migrate.py`：唯一聚合脚本；`--check` 校验与源同步（验收脚本调用）。

### 1.3 统一调用链（业务直接 OCR/模板调用 = 0）

| 消费方 | 变更 |
|---|---|
| `templates.Templates` | 保留旧 API；`match()` 每尺度委托 `Perception.match_raw`（唯一匹配入口） |
| `fastio.FastAgentIO` | OCR 委托 `Perception.ocr`（dict 兼容格式）；`find_template` 委托 `match_raw`；`_FastEngine` 兼容壳返回 Perception 引擎单例 |
| `uinav.AgentIO` | `cap()` 走 `Perception.ocr(roi="full")`（显式整帧）；`Navigator.locate` 委托 `Perception.state_from_lines` |
| `vision.Template.find` | 委托 `Perception.match_raw` |
| `session.GameSession` | 默认 OCR 改为 `perception.legacy_ocr()` 单例（legacy 路径，行为不变） |
| `flows.py` | 模板兜底 `Templates()` → `Perception.templates_matcher()` |
| `sellflow.py` | 7 处 `io.ocr` → `Perception.ocr_dicts`；2 处 `cv2.matchTemplate` → `Perception.match_raw` |
| `gui.py` / `app.py` | 环境自检 `Ocr()` → `perception.legacy_ocr()` |

验收 grep：业务模块（flows/automation/sellflow/planner/gui/app/session）直接
`Ocr(`/`RapidOCR(`/`Templates(`/`matchTemplate(` = **0**；`cv2.matchTemplate(` 仅
`src/dfauto/perception.py` 一处（`stage2_accept.py` 校验）。

### 1.4 视觉测试样本库与测试

- `tests/fixtures/screens/`：**6 张已有实机截图**（overview/facility_detail/3 张生产页/sell_page）
  + `index.json`（源路径、SHA256、legacy Ocr 基线文本、ui_map/perception 状态、未知页面清单）。
  未启动游戏、未伪造样本；缺失页面（7 个 ui_map 页面、18 个 ui_network 节点）标 UNKNOWN。
- 新增测试：`test_perception.py`（33）、`test_vision_regression.py`（45）、
  `test_perception_compat.py`（19）；
- 全量 16 脚本 **302 断言**（旧回归 70 + M1 49 + 阶段 1 86 + 阶段 2 97）全绿。

---

## 2. 修改/新增文件

**新增代码**：`src/dfauto/perception.py`；`tools/perception_migrate.py`、
`tools/build_vision_fixtures.py`、`tools/stage2_perf.py`、`tools/stage2_accept.py`；
`tests/test_perception.py`、`tests/test_vision_regression.py`、`tests/test_perception_compat.py`；
`tests/fixtures/screens/*`；`data/{rois,anchors,state_screens}.json`。
**修改代码**：`src/dfauto/{templates,fastio,uinav,session,flows,sellflow,vision,gui,app}.py`、
`data/templates/index.json`（9 个被改 src 文件，见 `stage2_logs/sha256_diff.md`）。
**未改**：`config/config.yaml`、`data/ui_network.json`、`tools/live_agent.py`、
`anchors.py`/`ui_map.py`/`ocr.py`（数据源保持只读）、`controller/*`。

---

## 3. 验收结果（审计 §9 阶段 2 + 补充）

| # | 验收项 | 结果 | 证据 |
|---|---|---|---|
| A1 | 业务模块直接 OCR/模板调用 = 0 | ✅ | `stage2_accept.py` 检查 PASS |
| A2 | 识别耗时基线下降 ≥30% | ✅ **65.0%**（P50 1423→498ms） | `docs/audit/stage2_logs/perf_stage2.json` |
| A3 | 整帧识别调用次数 = 0（除非显式 roi="full"） | ✅ 命名 ROI 场景 `full_frame_calls=0`；显式 full 单独计数 | perf JSON + test_perception/perception_compat |
| A4 | 旧 GUI 仍可运行（LegacySessionController + 兼容 adapter） | ⚠️ 导入 smoke 通过；**实跑 BLOCKED** | `tests/test_perception_compat.py`（GameSession/legacy Ocr 单例）、`stage2_logs/safety_evidence.log` |
| A5 | 现有离线回归全过 | ✅ 302/302（70+49+86+97） | `stage2_accept_log.txt` |
| A6 | 新增视觉测试通过 | ✅ vision_regression 45 断言（6 张 fixture） | 同上 |
| A7 | ROI 坐标映射测试 | ✅ 逐框检查落在整帧 ROI 内 + 局部坐标不泄漏 | test_perception / test_vision_regression |
| A8 | legacy=True 回退测试 | ✅ 与旧 `Ocr.read` 文本/框一致 | test_perception、stage2_accept 子进程校验 |
| A9 | 重要旧接口签名兼容 | ✅ fastio/uinav/templates/session 旧 API 保留（test_adapter_compat + test_templates） | stage1 测试仍全绿 |
| A10 | 识别准确性无明显退化 | ✅ fixture Jaccard **0.968** / 召回 **0.993** / 状态一致 | perf JSON `accuracy` |
| A11 | 修改前后 SHA256 齐全 | ✅ 151→159 文件，修改 9 / 新增 8 / 删除 0 | `sha256_manifest_{before,after}.txt`、`sha256_diff.md` |
| A12 | 回滚步骤与恢复演练 | ✅ 单文件 `fastio.py` 恢复→导入→回归 21/21 | `restore_drill.log` |
| A13 | 一键验收 | ✅ `python tools/stage2_accept.py` → **33/33 checks PASS** | `accept_result.json` |

---

## 4. 性能与准确性

**方法**：基线 = 阶段 0 `_audit_perception.py` 的整帧 OCR 中位数（1423ms，取自
`docs/audit/stage0_logs/_audit_perception.py.log`）；当前 = Perception 命名 ROI（出售表单面板 OCR）
+ 一次模板校验，`use_cache=False`，5 轮取 P50/P95；准确性 = 6 张 fixture 全帧 OCR 与 legacy 基线对比。

| 指标 | 结果 |
|---|---|
| 阶段 0 整帧 P50 | 1423 ms |
| 阶段 2 命名 ROI 场景 P50 / P95 | **498 ms / 518 ms**（降幅 **65.0%**） |
| 调用计数 | ocr_calls=6（1 预热+5 轮×1 ROI）；`full_frame_calls=0` |
| 当前整帧参考（显式 roi="full"） | 3621 ms（本机本次采样，仅参考） |
| 模板匹配 | P50 27.75ms / P95 66.87ms（合成画布 10 次） |
| 准确性 | Jaccard 0.968 / 召回 0.993 / 状态一致 |
| 真实截图/点击延迟 | **BLOCKED**（需游戏窗口/真实 Agent；本阶段未发送命令） |

> 说明：不同 ROI 的裁剪尺度会影响 RapidOCR 预处理（部分小 ROI 会被放大），因此性能场景
> 选用真实业务中已验证的 `sell.form` 面板；阶段 3 可继续用命名 ROI + 状态网络优化。

---

## 5. BLOCKED / UNKNOWN

### BLOCKED（需人工/授权，禁止伪称通过）

| # | 项 | 人工验证步骤 |
|---|---|---|
| B1 | 真实 Agent 只读冒烟 | 开游戏窗口后：`python tools/live_cli.py status`；构造 `FastAgentController()` 后 `Perception.capture(ctl)` + `health()`，只读不点击 |
| B2 | legacy GUI 实际运行 | 游戏窗口可见时 `python app.py`，仅观察日志/干跑（不提交） |
| B3 | 真实截图/点击延迟对比 | 游戏窗口下 `python tools/perf_bench.py`，与阶段 0 报告 §5 对比 P50/P95 |
| B4 | 未校准 market ROI/锚点实机重标 | 交易行界面按 `tools/ui_survey.py` 流程重采后更新 `data/rois.json`/`anchors.json` 并置 `calibrated=true` |

### UNKNOWN

U1 未校准区域（9 ROI + market 锚点）实际可靠坐标；U2 缺少截图样本的 7 页面/18 节点识别能力
（fixtures index 已列 UNKNOWN）；U3 旧 GUI legacy 全帧路径耗时/准确率未实机对比；
U4 `ui_network` 与 `ui_map` 状态语义差异待阶段 3 统一。

---

## 6. SHA256 / 回滚

- 修改前清单：`docs/audit/stage2_logs/sha256_manifest_before.txt`（151 文件）
- 修改后清单：`docs/audit/stage2_logs/sha256_manifest_after.txt`（159 文件）
- 差异：**修改 9 / 新增 8 / 删除 0**（`sha256_diff.md`）；`config.yaml`、`ui_network.json` SHA256 未变
  （`stage2_accept.py` 校验）。
- 恢复点：`_backups/stage2_pre_20261115_163415/`（15 文件+SHA256）、
  `_backups/stage2_post_20261115_171500/`（24 文件+fixtures）、阶段 0/1 快照兜底。
- 恢复演练：`docs/audit/stage2_logs/restore_drill.log`（`fastio.py` 恢复→导入→回归 21/21）。
- 回滚步骤：
  1. 删除 `perception.py`、3 个新测试、4 个新工具、`tests/fixtures/`、3 个新数据文件；
  2. 从 `_backups/stage2_pre_*` 恢复 9 个被改 src 文件与 `data/templates/index.json`（SHA256 校验）；
  3. 重跑 `python tools/stage1_accept.py`（回到阶段 1 基线：22/22、205 断言）；
  4. 兜底：阶段 0/1 快照。不涉及数据/配置/游戏资产。

---

## 7. 安全边界

未启动游戏、未执行任何游戏内操作、未发送真实 Agent 命令
（`_shots/live_bus/commands.jsonl` 最后写入仍为 2026-11-15 13:08:53）；未初始化 Git；
`config.yaml`/`ui_network.json`/`tools/live_agent.py` 未改。真实 Agent/GUI/延迟验证均标 BLOCKED。

## 8. 结论

阶段 2 按审计 §9 的**可安全执行部分完成**：统一感知接口、ROI/锚点/模板数据与校准策略、
业务层零直接 OCR/模板调用、识别耗时降 65%、准确性无退化、302 断言与 33/33 验收通过。
阶段 2 标记完成（离线验收）；实机相关 4 项 BLOCKED 待人工。**已停止，等待人工审查与阶段 3 授权；
未开始阶段 1.5/3/3.5。**
