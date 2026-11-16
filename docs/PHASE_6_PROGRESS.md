# 阶段 6 进度记录

> 更新时间：2026-11-16 03:00（Asia/Shanghai）
> 当前状态：**6A/6B/6D/6E/6F/6G/6H PASS_WITH_WARNINGS；6I 制药台/防具台 REAL_GAME_PASS；6I 测试 44/44；全量 tests 37/37 脚本 PASS**。0 资产、0 对局、0 home、0 重试。

## 1. 工作日志

| 步骤 | 内容 | 结果 |
|---|---|---|
| 1 | 审计阶段 5E 后代码、ROADMAP、PROJECT_STATE、5E 报告与启动入口 | 完成 |
| 2 | 真实环境/依赖检查 | PASS |
| 3 | `--version`、`--selftest` 实际执行 | PASS |
| 4 | GUI 入口构造/自动关闭、正常退出 | PASS |
| 5 | 配置/日志初始化检查 | **发现无运行期文件日志 → 已最小修复** |
| 6 | Controller/Perception/Supervisor/UI Network 初始化 | PASS |
| 7 | 真实游戏窗口/截图/OCR/页面识别/ROI 只读验证 | **PASS（用户手动启动游戏后执行）** |
| 8 | 6A/6B 一键只读探针与证据落盘 | PASS（34 PASS / 0 FAIL / 0 BLOCKED / 1 NOT TESTED） |
| 9 | 阶段 4 离线回归 | PASS 66/66（已授权 app.py 日志变更） |
| 10 | 阶段 5E 离线回归 | PASS 55/55、902 断言（已授权阶段 6 文件） |
| 11 | 用户手动启动游戏；重新检测进程/窗口并截图 | PASS：PID 164900，hwnd 0xe05fa，960×540 |
| 12 | 真实截图完整性/黑屏/空白校验 | PASS：mean=40.85，std=47.70，unique_gray=256，尺寸匹配 |
| 13 | OCR/页面识别/ROI/稳定性 | PASS：18 行 OCR；state=mode_select；24 ROI calibrated；3×mode_select |
| 14 | 6C 读取 UI Network v3 / mode_select / 路径 | 25 节点、48 边；唯一候选 E009 |
| 15 | 6C 边字段/验证/重试/失败分支审计 | **FAIL：验证不足、两步同坐标、retry=1+自动 home** |
| 16 | 6C 只读当前窗口复核 | **BLOCKED：窗口不在前台，未自动切前台、未截图** |
| 17 | 6C 审计结论 | **NO_SAFE_PATH；未提交可执行点击授权** |
| 18 | 用户授权执行 lobby；自动切前台一次 | 已切前台；点击前 mode_select |
| 19 | 受控点击 1 次（OCR 定位前往游玩） | 点击后仍 mode_select；**FAIL/BLOCKED（UIPI）** |
| 20 | 权限诊断 | DFAuto Medium 8192；游戏 High 12288；Agent High 但 5E 守卫拒绝动作 |
| 21 | 管理员重试（用户授权） | UAC 提权成功；点击 1 次 |
| 22 | 管理员点击后验证 | `reward_popup`/活动弹窗 UNKNOWN；未到 lobby；未继续点击 |
| 23 | 关闭弹窗后再尝试 | 弹窗已消失，当前 `specops_3d`；0 次点击，未到 lobby |
| 24 | 当前状态复核 | 3×`specops_3d`（开始游戏）；不是 lobby/mode_select |
| 25 | 用户授权 ESC/TAB 返回 | `tab`→lobby；`esc`→mode_select；PASS |
| 26 | 最终状态复核 | 分类器 3×mode_select；实际截图 3D lobby；0 点击 |
| 27 | 6D 尝试（历史失败） | 目标“精选”不存在；0 点击；BLOCKED（状态误判） |
| 28 | 6E 只读尝试 | 10 帧连续采集 PASS；状态正确性 FAIL；页面切换/重试 NOT TESTED |
| 29 | 大厅状态复核（用户要求先回档） | 实际 3D lobby；分类器 `lobby`/score 1.0/evidence 行前备战；**未重复 ESC×6**，避免破坏大厅 |
| 30 | 6D 正式执行 | 精确 OCR 点击 `特勤处` 1 次；lobby→`specops`（特勤处部门页）；PASS |
| 31 | 6E 正式执行 | 连续 10 帧只读；10/10 `specops`；0 点击/0 按键；PASS（受控范围） |
| 32 | 测试后返回大厅 | 单次 ESC；`specops`→`lobby`；classifier lobby/score 1.0；PASS |
| 33 | 安全复核 | 对局 0、资产操作 0、自动重试 0；证据落盘 |
| 34 | 6F 进入特勤处 | 大厅单击 `特勤处`→部门页；再单击 `进入特勤处`→3D 特勤处；2 次点击；PASS |
| 35 | 6F 只读验证 | 进入后仅截图/OCR/状态；10/10 `specops_3d`；0 点击/0 按键；PASS；当前停留 3D 特勤处 |
| 36 | 6G 6F 判定审计 | 首次 FAIL 根因为自定义识别绑定非必要 OCR 关键词；三层判定模块已建 |
| 37 | 6G 回归测试 | `tests/test_stage6g_validation.py` 15/15 PASS；6F 真实截图复验 PASS |
| 38 | 6G 设施导航审计 | 发现 facility_bullets 误分类技术中心、E016 坐标实为工作台、pharma/armor unknown、retry=1 等问题 |
| 39 | 6G 计划 | 技术中心首个操作计划提交；本阶段 0 次真实设施点击 |
| 40 | 6G 技术中心执行 | 管理员前台；S0 lobby 确认；2 次点击（特勤处、技术中心） |
| 41 | 技术中心详情确认 | 标题 ROI=技术中心；全帧制造；3 帧 facility_bullets 稳定；PASS |
| 42 | 只读信息 | 名称/等级可读；槽位/状态/材料/时间/产品名 UNKNOWN |
| 43 | 返回验证 | ESC#1→specops；ESC#2→lobby；逐段截图 PASS |
| 44 | 安全复核 | 2 点击/2 ESC；0 资产/0 对局/0 home/0 重试；最终 lobby |
| 45 | 6H 页面识别审计 | 发现 facility_bullets 弱签名、facility_tech 缺失、specops_3d unknown、设施边 retry=1、识别结果字段分散 |
| 46 | 6H 页面分类修复 | 新增 facility_tech；facility_bullets 收窄为工作台；技术中心不再误识别 |
| 47 | 6H 统一识别 | 新增 RecognitionResult/recognize_page；冲突/低置信度/未知 -> UNKNOWN |
| 48 | 6H 设施信息 | 新增 facility_info；技术中心 name/level 可读，其余 UNKNOWN |
| 49 | 6H 网络收敛 | 26 节点/51 边；E016 修为文本定位；新增 3 条真实边；设施边 retry=0/无 home |
| 50 | 6H 真实截图回归 | `tests/test_stage6h_pages.py` 44/44 PASS；全量 tests 36/36 脚本 PASS |
| 51 | 6H 历史验收 | accept 脚本存在 6H 有意网络变更/游戏运行环境/旧 manifest 警告；未改断言掩盖 |
| 52 | 6H 文档 | 实施报告、ROADMAP/PROJECT_STATE/RISK_REGISTER/README/报告同步 |
| 53 | 6I 截止守卫 | `tools/overnight_deadline.py`；任务/输入/测试前检查 |
| 54 | 6I 制药台真实导航 | 标题 ROI=制药台；3 帧稳定；2 点击/1 ESC；REAL_GAME_PASS |
| 55 | 6I 防具台真实导航 | 标题 ROI=防具台；3 帧稳定；1 点击/1 ESC；REAL_GAME_PASS |
| 56 | 6I 网络/回归 | 26/51；pharma/armor fixture；E020/E023/E024/E027 fixture/retry=0；6I 44/44 |

## 2. 已发现问题与修复

### 6A-ISSUE-01：缺少持久化运行日志

- 现象：项目中只有 GUI 日志面板与零散 `logging.getLogger`，没有 `basicConfig`/FileHandler；启动后 `logs/` 不会产生运行日志。
- 影响：真实运行无法回看启动环境、启动失败原因、后续 6B/6C 证据链。
- 修复（最小必要）：
  - 新增 `src/dfauto/logging_setup.py`：`logs/dfauto_runtime.log`，2MB×3 轮转，UTF-8；控制台 handler 在无 stderr 时省略；重复调用幂等。
  - `src/dfauto/app.py` 启动时调用并记录版本/Python/配置/dry-run；`src/dfauto/gui.py` 的 `main` 也调用（幂等）。
  - 修复日志中配置文件路径使用实际 `--config` 参数。
  - 新增 `tests/test_stage6_runtime_logging.py`（8 断言）与日志证据。
- 回归：真实 `--version`/`--selftest` 退出码 0；阶段 4 验收 66/66。

### 6A-ISSUE-02：Agent 状态文件陈旧，响应能力未验证

- 现象：`_shots/live_bus/agent_state.json` 声明 pid 129040 alive，但状态文件 19h 未更新；Controller `health()` 当时只读结果为 `agent_alive=True`、`window_ok=False`（用户启动游戏后 `window_ok=True`）。
- 处理：不发送真实总线命令、不杀进程；记录为“进程/文件层面 PASS，响应能力 NOT TESTED”。
- 需要后续在 6C/6D 授权下用只读 `status` 命令验证 Agent 实际响应。

### 6A-ISSUE-03：`启动.bat` 的 UAC 提权未在本轮实际执行

- 处理：直接验证等价 Python 入口与 GUI 启动；批处理脚本本身标记 NOT TESTED（需要管理员权限/UAC 人工交互）。

## 3. 6B 实测结果（PASS）

- 用户手动启动游戏；检测到 `DeltaForceClient-Win64-Shipping.exe`（PID 164900，启动 23:20:01）与窗口 `hwnd=0xe05fa`（客户区 960×540，标题尾部有空格）。
- 通过现有 `LegacySessionController` 截图，`shape=(540,960,3)`，尺寸与客户区一致；mean=40.85/std=47.70/unique_gray=256，非黑屏/空白；截图时前台、未最小化、窗口存活。
- OCR 18 行；页面识别 `mode_select`（score 2.0，evidence 烽火地带/全面战场）；连续 3 帧一致。
- ROI：24 calibrated 可裁剪，9 个 `market.*` 未校准按设计拒绝；实际 ROI OCR 使用 `sell.header` 返回 3 行。
- 未使用 fixture/回放冒充；未执行任何点击、键鼠、导航或资产操作。

## 4. 6C 只读导航审计（未执行点击）

- UI Network：25 节点、48 边；`submit=false` 全部；3 个节点无签名（nav_仓库/特战干员/改枪台）。
- 起始 `mode_select`：signature 正常，但 `verify=unknown`、`frames_real=0`。
- 候选路径：`mode_select → lobby`（E009）；目标 lobby `verify=fixture`、`frames_real=1`。
- E009：两步 click 坐标均为 `(0.11,0.845)`、`verify=synthetic`、`retry=1`、`on_error_next=lobby`；失败会调用 `home()` 自动发送 ESC/点击/锚点。
- 当前帧 OCR：`前往游玩` 中心约 `(0.098,0.908)`；E009 坐标无法唯一对应 note 的两步。
- 严格 fixture 路径为空；判定 **NO_SAFE_PATH**，不提交可执行授权申请。
- 当前游戏窗口 foreground=False；未自动切前台，实时复核 BLOCKED。

## 5. 6C 执行尝试（2026-11-15 23:45）

- 用户授权自动切前台一次并执行 lobby；通过 `LegacySessionController` 只点击 **1 次** `前往游玩`（OCR 中心约 `(0.0979,0.9083)`），未重试。
- 点击后 3 帧仍为 `mode_select`，未到达 lobby。
- 权限诊断：当前进程 integrity=8192（Medium），游戏=12288（High），UIPI 静默拦截 SendInput；高完整性 Agent 存在，但 5E `live_agent` 守卫默认拒绝 `screen_click/click`，未绕过。
- 结果：**FAIL/BLOCKED（UIPI）**；无资产操作、无第二次点击。证据：`6c_lobby_once_result.json`、`6c_lobby_before_20261115_234524.png`、`6c_lobby_after_20261115_234524.png`、`6c_integrity_check.json`。

## 6. 管理员重试结果（2026-11-15 23:50）

- 用户授权 UAC 提权重试一次；点击前 `mode_select`；OCR `前往游玩` 单次点击。
- 提权后点击生效；点击后首帧 `reward_popup`，随后 3 帧为活动弹窗 UNKNOWN（“全新联动传说武器外观免费送…”），未命中 lobby signature。
- **未进入对局**，但 **未到达 lobby**；未点击“继续/前往参与”，无资产操作，无第二次点击。
- 结论：**FAIL/UNKNOWN**；管理员权限已解决 UIPI，剩余问题是活动弹窗未建模/需人工关闭。
- 证据：`6c_lobby_admin.log`、`6c_admin_retry_summary.json`、`6c_lobby_before_20261115_235021.png`、`6c_lobby_state_2.png`。

## 7. 当前状态与阻塞（2026-11-16 02:40）

- 6I 制药台/防具台均真实进入，REAL_GAME_PASS；标题 ROI+3 帧稳定；单次 ESC 返回 specops。
- 操作：制药台 2 点击/1 ESC；防具台 1 点击/1 ESC；0 资产/0 对局/0 home/0 重试。
- 网络：26 节点/51 边；pharma/armor fixture；E020/E023/E024/E027 fixture/retry=0。
- 6I 测试 44/44；6H 44/44；network 19/19；nav replay 19/19；全量 tests 37/37 脚本 PASS。
- 制药台/防具台名称/等级可读；槽位/状态/材料/时间/产品名 UNKNOWN。
- 产品图标名称识别未实现；历史 Stage1-5E accept 环境/旧基线警告仍存在。

## 8. 当前测试计数

| 来源 | PASS | FAIL | BLOCKED | NOT TESTED |
|---|---|---|---|---|
| `tools/stage6_runtime_probe.py` | 34 | 0 | 0 | 1 |
| `tools/stage6c_nav_audit.py` | 13 | 7 | 2 | 1 |
| `tools/stage6c_lobby_once.py` | 7 | 1 | 0 | 0 |
| `tools/stage6de_lobby_specops.py` | 8 | 0 | 0 | 0 |
| `tools/stage6de_return_lobby_once.py` | 1 | 0 | 0 | 0 |
| `tools/stage6f_specops_readonly.py`（历史 FAIL；判定已修正） | 4 | 1 | 0 | 0 |
| `tools/stage6f_specops_readonly_only.py` | 6 | 0 | 0 | 0 |
| `tests/test_stage6g_validation.py` | 15 | 0 | 0 | 0 |
| `tools/stage6g_tech_readonly.py` | 15 | 0 | 0 | 0 |
| `tests/test_stage6h_pages.py` | 44 | 0 | 0 | 0 |
| `tests/test_stage6i_overnight.py` | 44 | 0 | 0 | 0 |
| `tools/overnight_facility_probe.py`（pharma/armor） | 2 REAL_GAME_PASS | 0 | 0 | 0 |
| 全量 `tests/test_*.py` | 37/37 脚本（6I 后） | 0 | 0 | — |
| 阶段 4 历史 accept | 62/66（6H 网络/环境警告） | 4 | — | — |
| 日志回归测试 | 8 断言 | 0 | — | — |

## 9. 下一步

1. 人工审核 6I 通宵报告与真实设施证据。
2. 历史 Stage 1–5E accept 基线/环境检测需后续单独处理；本阶段未改旧断言掩盖。
3. 制药台/防具台已真实进入；后续可做槽位/材料/时间/产品图标识别增强，但不得制造/领取/购买/出售/兑换/升级。
4. 产品图标识别、槽位/材料/时间读取仍 UNKNOWN/NOT IMPLEMENTED。
5. 不启动真实交易；不进入对局；不自动开始 6J。
