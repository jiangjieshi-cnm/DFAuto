# 阶段 6 计划：真实运行能力验证（Runtime Validation，6A–6I）

> 状态：**6A/6B/6D/6E/6F/6G PASS；6H PASS_WITH_WARNINGS；6I 制药台/防具台 REAL_GAME_PASS；6I 测试 44/44。**
> 本阶段只验证真实 Windows 环境启动、感知与经授权后的有限操作，不验证经济策略，不执行真实交易。
> 本轮范围：完成 6I 通宵设施真实验证与工程收敛；不开始 6J。

## 1. 目标与边界

### 1.1 本阶段目标

1. 确认真实 Windows 环境、Python venv、依赖、入口、配置、日志、Controller、Perception、Supervisor、UI Network 可初始化。
2. 在**不执行游戏操作**的前提下，验证真实游戏窗口、截图、OCR、页面识别、ROI 与证据写入能力。
3. 所有结论必须来自真实执行；Fake/Mock/Replay 不能冒充真实运行结果。

### 1.2 硬边界

- 不启动游戏；游戏未运行就记录 **BLOCKED**，不得伪造。
- 不发送真实键鼠、不点击、不执行购买/出售/兑换/制造/领取/上架。
- 不向真实 Agent 总线发送动作命令；只读文件/pid 检查允许。
- 不运行未经人工授权的真实点击测试。
- 不把 1–5E 的离线验收当作实机通过。

## 2. 子阶段范围

| 子阶段 | 内容 | 本轮执行 |
|---|---|---|
| 6A | 环境/入口/配置/日志/Controller/Perception/Supervisor/UI Network/退出 | **执行** |
| 6B | 真实游戏窗口、截图、页面识别、OCR、ROI、稳定性、证据 | **PASS（真实窗口 960×540；只读）** |
| 6C | 真实 UI 导航（只读观察/路径规划；点击需另行授权） | **管理员点击/弹窗/ESC/TAB 已审计；最终回 lobby** |
| 6D | 有限低风险操作（需用户明确授权） | **PASS：1 次点击 lobby→特勤处部门页；0 资产** |
| 6E | 短时间连续运行 | **PASS（受控范围）：10/10 帧只读稳定；0 输入** |
| 6F | 进入特勤处只读验证 | **PASS：2 次点击进入 3D 特勤处；10/10 帧只读稳定；0 资产** |
| 6G | 设施导航审计 + 技术中心首次只读导航 | **PASS：2 点击/2 ESC；最终 lobby；0 资产/0 对局** |
| 6H | 页面识别与设施导航体系收敛 | **PASS_WITH_WARNINGS：离线代码/网络/设施信息/真实截图回归；全量 tests 36/36** |
| 6I | 通宵设施真实验证与工程收敛 | **PASS_WITH_WARNINGS：制药台/防具台 REAL_GAME_PASS；6I 测试 44/44；0 资产** |

## 3. 验收标准

### 6A

- `python -m dfauto.app --version` 退出码 0，输出环境/项目根/配置。
- `--selftest` 0 项 FAIL；允许“游戏窗口未检测到”作为信息项。
- GUI 可构造并正常退出（Mock/自动关闭，不执行 F9）。
- 配置真实加载，`automation.dry_run=True`。
- 日志初始化可写、可幂等重复调用；日志包含启动版本/配置。
- Controller 可构造；只读 health 可返回；不发送动作命令。
- Perception 可初始化 ROI/模板/OCR；UI Network 可加载节点边。
- Supervisor 组件可初始化（不启动、不执行任务）。
- 异常参数/坏配置有可读错误或安全回退。

### 6B

- 找到真实《三角洲行动》窗口；截图、OCR、页面识别、ROI、稳定性、证据写入逐项 PASS。
- 任一条件不具备时明确 BLOCKED，不得用 fixture/截图回放替代。

## 4. 执行方式

```bat
cd /d D:\DELL\Documents\DFAuto
.venv\Scripts\python.exe -m dfauto.app --version
.venv\Scripts\python.exe -m dfauto.app --selftest
.venv\Scripts\python.exe tools\stage6_runtime_probe.py
```

真实 GUI：
```bat
cd /d D:\DELL\Documents\DFAuto
启动.bat
```
（会请求管理员权限；本阶段未实际经过 UAC，故 `启动.bat` 本身记为 NOT TESTED，而等价 GUI 入口已实际启动/退出。）

## 5. 测试结果分类

- **PASS**：实际执行并通过。
- **FAIL**：实际执行但失败。
- **BLOCKED**：环境/游戏/权限条件不满足，无法执行。
- **NOT TESTED**：本轮未执行。

## 6. 停止条件

完成 6C 只读审计后停止：
- 不执行 6C 点击；不进入 6D/6E；
- 不启动真实交易；
- 不继续经济规划/利润策略开发。

## 7. 6B 实测结果与残余限制

- 用户手动启动《三角洲行动》国服；检测到 `DeltaForceClient-Win64-Shipping.exe`（PID 164900）和窗口 `hwnd=0xe05fa`（960×540 客户区）。
- 通过现有 `LegacySessionController` 成功截图；尺寸/黑屏/空白/句柄校验通过；OCR 18 行；页面识别 `mode_select`；ROI 24 个 calibrated 可用，9 个 `market.*` 未校准按设计拒绝；连续 3 帧状态一致。
- 残余限制：截图后端依赖游戏在前台/未最小化；`mode_select` 无专用 ROI；Agent 响应能力仍 NOT TESTED。
- 6C 只读审计为 NO_SAFE_PATH；用户随后单独授权 lobby 与一次自动切前台，执行 1 次点击但仍 mode_select（UIPI FAIL/BLOCKED）；不重试、不绕过；任何后续点击仍需修复/提权后重新授权。


## 8. 6C 只读导航审计结果（2026-11-15 23:35–23:40）

- 当前起始：`mode_select`（6B 实测）；审计时游戏窗口未在前台，实时复核 BLOCKED；未自动切前台。
- 建议目标：`lobby`；候选路径 `mode_select → lobby`（E009）。
- 结论：**NO_SAFE_PATH**。原因：
  1. `mode_select` 节点 `verify=unknown/frames_real=0`，E009 `verify=synthetic`；
  2. E009 两步 click 坐标完全相同 `(0.11,0.845)`，note 与坐标无法对应；当前帧 OCR `前往游玩` 中心约 `(0.098,0.908)`；
  3. `retry=1` 且失败 `on_error_next=lobby` 会自动重试/调用 `home()`（ESC/点击/锚点），不符合失败停止；
  4. “前往游玩”可能触发匹配/对局，需人工确认真实行为；
  5. 严格 `allowed_verify={"fixture"}` 查询无路径。
- **未提交可执行点击授权**；详见 `docs/audit/stage6_logs/6c_navigation_audit.md`。


## 9. 6C 管理员重试结果（2026-11-15 23:50）

- 用户授权“以管理员身份重新授权重试”；UAC 提权成功。
- 点击前 `mode_select`；OCR `前往游玩` 单次点击；无重试。
- 点击后出现活动弹窗 `reward_popup`/UNKNOWN，未命中 lobby；未进入对局。
- 未点击“继续/前往参与”，无资产操作；判定 **FAIL/UNKNOWN**。
- 需人工关闭弹窗或补充弹窗识别/关闭边后重新审计；E009 仍需单步验证/`retry=0` 修复。


## 10. 关闭弹窗后再尝试（2026-11-15 23:56）

- 活动弹窗已自行消失/页面已推进到 `specops_3d`；脚本未找到弹窗、且初始不是 mode_select，因此 **0 次点击**，未执行 lobby 点击。
- 当前状态 `specops_3d`（3D 行动准备），不是 lobby；未点击“开始游戏”，未进入对局。
- 需人工恢复到 mode_select，或另行授权 ESC/TAB 返回后再测试。


## 11. ESC/TAB 返回 mode_select（2026-11-16 00:03，PASS）

- 用户授权自动切前台一次并使用 ESC/TAB。
- 初始 `specops_3d`；`tab` → `lobby`；`esc` → `mode_select`；连续 3 帧稳定。
- 0 次点击、0 资产操作、未进入对局；已回到 mode_select，等待单次 lobby 点击授权。


## 12. 6D/6E 尝试（2026-11-16 00:07–00:08）

> 历史失败尝试；正式执行结果见 §13（6D PASS / 6E 受控 PASS）。

- 6D：分类器误判当前 3D 大厅为 `mode_select`；目标“精选”标签不存在，0 点击，BLOCKED。
- 6E：只读 10 帧连续采集通过；分类器仍误判 lobby 为 mode_select；页面切换/重试/恢复 NOT TESTED；结论 PARTIAL。
- 关键修复：更新 lobby/mode_select 签名（当前 UI 变化），重新验证状态识别后再跑 6D/6E。

## 13. 6D/6E 正式执行（2026-11-16 00:16–00:19，PASS）

用户授权“先执行大厅 ESC/点击回档，确保回大厅，再跑 D/E”。执行时实际已在真实 3D 大厅（分类器 `lobby`/score 1.0/evidence `行前备战`），因此未重复 ESC×6/锚点点击；以截图+OCR+状态确认大厅后执行 D/E。

| 步骤 | 操作/结果 |
|---|---|
| 6D | 管理员前台精确 OCR 定位 `特勤处`，单次点击 `(0.4391,0.0509)`；lobby→特勤处部门页；分类器 `specops`/score 3.0；**PASS** |
| 6E | 连续 10 帧只读截图/OCR/状态；10/10 `specops`；0 点击/0 按键；**PASS（受控范围）** |
| 返回 | 单次 ESC；部门页→`lobby`/score 1.0/evidence `行前备战`；**PASS** |
| 安全 | 未进入对局、未点 `开始游戏`、资产操作 0、重试 0 |

证据：`6de_lobby_before_20261116_001656.png`、`6de_lobby_after_click_20261116_001656.png`、`6de_lobby_6e_cycle_0..9_20261116_001656.png`、`6de_return_after_20261116_001822.png`、`6de_lobby_specops_result.json`、`6de_return_lobby_once_result.json`。

限制：6E 的超时/重试/异常恢复 NOT TESTED；特勤处部门页仍被分类器归为 `specops`，`dept_hub` 语义需后续补签名；`home()` ESC×6 全链路未执行。

## 14. 6F 进入特勤处只读验证（2026-11-16 00:33–00:35，PASS）

用户授权“进入特勤处做只读验证”。

| 步骤 | 操作/结果 |
|---|---|
| 进入 | 大厅单击 `特勤处` 1 次 → 部门页；再单击 `进入特勤处` 1 次 → 3D 第一人称特勤处；分类器 `specops_3d`/score 1.0；**PASS** |
| 只读 | 进入后连续 10 帧截图/OCR/状态；10/10 `specops_3d`；0 点击/0 按键；画面 mean 47.78–47.98；**PASS** |
| 安全 | 未点击设施/生产/`开始游戏`；未进入对局；资产操作 0；重试 0 |
| 当前 | 停留 3D 特勤处；TAB 可回大厅，本轮未执行 |

首次进入脚本的 OCR 自定义 3D 规则过严（OCR 仅 3 行），进入后误报 FAIL；分类器+截图确认已进入，未再点击；随后纯只读补测 PASS。证据：`6f_specops_verification_summary.json`、`6f_specops_readonly_only_result.json`、`6f_specops_ro_before_20261116_003430.png`、`6f_specops_specops3d_enter2_20261116_003347.png`。

## 15. 6G 设施导航审计 + 第一个设施计划（2026-11-16 00:49–00:56，0 次真实设施点击）

| 项 | 结果 |
|---|---|
| 6F FAIL 修正 | 根因为自定义页面识别绑定非必要 OCR 关键词；新增三层判定模块；15/15 回归 PASS |
| UI Network 审计 | 发现 facility_bullets 误分类技术中心、E016 坐标实为工作台、pharma/armor unknown、retry=1、返回边 synthetic 等 5 项问题 |
| 设施方案 | 技术中心可计划；制药台/防具台无真实样本，禁止导航 |
| 第一个设施 | 技术中心；2 次点击 + 2 次 ESC；逐段截图；`retry=0`；失败即停 |
| 本阶段执行 | **0 次真实设施点击、0 资产操作、0 对局** |

计划：`docs/audit/stage6_logs/6g_first_facility_plan.md`；审计：`6g_facility_nav_audit.md`；页面契约：`6g_page_contracts.json`。

## 16. 6G 技术中心首次只读导航执行（2026-11-16 01:03，PASS）

用户批准仅执行 `6g_first_facility_plan.md` 的技术中心；`retry=0`，失败即停，不调用 `home()`。

| 步骤 | 结果 |
|---|---|
| S0 | PID 164900/hwnd 919034，前台，`lobby` |
| S1 | 大厅单击 `特勤处` 1 次 → `specops` |
| S2 | 部门页单击 `技术中心` 1 次 → 详情页 |
| S3 | 标题 ROI=`技术中心`；全帧 `制造`；3 帧 `facility_bullets` 稳定 |
| S4 | 名称/等级可读；槽位/状态/材料/时间/产品名 UNKNOWN |
| S5/S6 | ESC#1→`specops`；ESC#2→`lobby`；逐段验证 |
| 安全 | 2 点击/2 ESC；0 资产/0 对局/0 home/0 重试；最终 lobby |

结论：**PASS**。残余：legacy 分类仍为 `facility_bullets`，需补 `facility_tech`；制药台/防具台未进入。证据：`6g_tech_readonly_result.json`、`6g_tech_00..05` 截图、`6g_tech_readonly_admin.log`。

## 17. 6H 页面识别与设施导航体系收敛（2026-11-16 01:10–02:20，PASS_WITH_WARNINGS）

**0 真实游戏输入**，全部为离线代码/真实截图回归。

| 任务 | 结果 |
|---|---|
| A 审计 | 发现 facility_bullets 弱签名、facility_tech 缺失、specops_3d unknown、设施边 retry=1、识别字段分散 |
| B 分类修复 | facility_tech 新增；facility_bullets=工作台；技术中心不再误识别 |
| C 统一结果 | RecognitionResult/recognize_page：state/confidence/evidence/warnings/recognition_source/unknown_reasons |
| D 设施信息 | 技术中心 name/level 可读；其余 UNKNOWN；产品图标名称未实现 |
| E UI Network | 26 节点/51 边；E016 文本定位；3 条真实边；设施边 retry=0/无 home；pharma/armor unknown |
| F 回归 | 6H 44/44；全量 tests 36/36 |
| G 验收 | 历史 accept 有环境/旧基线警告，未改断言 |

报告：`docs/audit/stage6_logs/6h_implementation_report.md`；离线证据：`6h_offline_evidence.json`；测试汇总：`6h_all_tests_summary.json`。

## 18. 6I 通宵设施真实验证（2026-11-16 02:28–02:40，PASS_WITH_WARNINGS）

**真实只读输入，仅限制药台/防具台入口。**

| 设施 | 操作 | 结果 |
|---|---|---|
| 制药台 | 大厅→特勤处（1 点击）；制药台（1 点击）；ESC×1 | REAL_GAME_PASS；标题 ROI=制药台；3 帧稳定；最终 specops |
| 防具台 | specops→防具台（1 点击）；ESC×1 | REAL_GAME_PASS；标题 ROI=防具台；3 帧稳定；最终 specops |

- 网络：26 节点/51 边；facility_pharma/armor 标题签名 fixture；E020/E023/E024/E027 fixture/retry=0。
- 信息：两设施 name/level 可读；槽位/状态/材料/时间/产品名 UNKNOWN。
- 安全：0 资产/0 对局/0 home/0 重试。
- 测试：6I 44/44；network 19/19；nav replay 19/19；6H 44/44；全量 tests 37/37。
- 截止守卫：`tools/overnight_deadline.py`；07:40/07:45/07:48/07:50 硬门禁。
- 报告：`docs/audit/overnight_20261116/OVERNIGHT_FINAL_REPORT.md`。
