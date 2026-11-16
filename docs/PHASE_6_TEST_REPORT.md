# 阶段 6 测试报告（6A–6I 实机/审计/离线验证）

- 执行时间：2026-11-15 22:44–2026-11-16 02:53（Asia/Shanghai）
- 执行人：DSH / DFAuto 自动化验证
- 执行边界：6A/6B 只读；6C/6D/6E/6F 逐次授权；6G 技术中心；6H 离线收敛；**6I 仅制药台/防具台真实只读导航 + 离线回归**；未启动游戏、未进入对局、未执行资产操作。
- 游戏来源：用户手动启动《三角洲行动》国服（进程启动时间 2026-11-15 23:20:01），本工具未调用 WeGame 启动机制。
- 结论：**6A/6B/6D/6E/6F/6G PASS；6H PASS_WITH_WARNINGS；6I 制药台/防具台 REAL_GAME_PASS；6I 测试 44/44；全量 tests 37/37 脚本 PASS；0 资产/0 对局/0 home/0 重试。**

## 1. 实际运行环境

| 项 | 值 |
|---|---|
| 操作系统 | Windows 11（`Windows-11-10.0.26200-SP0`） |
| Python | 3.12.4（Anaconda packaged, 64-bit） |
| 虚拟环境 | `D:\DELL\Documents\DFAuto\.venv` |
| 解释器 | `D:\DELL\Documents\DFAuto\.venv\Scripts\python.exe` |
| 项目根 | `D:\DELL\Documents\DFAuto` |
| 管理员权限 | 否（截图只读通过；真实键鼠注入仍需要管理员与后续授权） |
| 游戏进程 | `DeltaForceClient-Win64-Shipping.exe`，PID 164900，2026-11-15 23:20:01 启动（用户手动） |
| 游戏窗口 | `hwnd=0xe05fa`，标题 `三角洲行动  `（尾部有空格），客户区 960×540 |
| 窗口状态 | 存活、未最小化、前台 |
| Agent 状态 | `_shots/live_bus/agent_state.json` 声明 pid 129040 alive；状态文件约 19h 未更新；响应能力 NOT TESTED（本轮未发总线命令） |
| dry_run | `True`（经 `dfauto.config.load()` 读取验证） |
| 运行日志 | `logs/dfauto_runtime.log` |

依赖实际导入版本：PyYAML 6.0.2、numpy 1.26.4、opencv 4.10.0、Pillow 10.4.0、requests 2.32.3、mss 9.0.1、PyAutoGUI 0.9.54、pydirectinput 已安装、onnxruntime 1.19.2、rapidocr-onnxruntime 已安装。

## 2. 启动命令与真实结果

### 2.1 等价 Python 入口（已执行）

```bat
cd /d D:\DELL\Documents\DFAuto
.venv\Scripts\python.exe -m dfauto.app --version
.venv\Scripts\python.exe -m dfauto.app --selftest
.venv\Scripts\python.exe tools\stage6_runtime_probe.py
```

结果：

| 命令 | 退出码 | 结果 |
|---|---|---|
| `--version` | 0 | PASS，输出版本/平台/项目根/配置 |
| `--selftest` | 0 | PASS，0 项 FAIL |
| `stage6_runtime_probe.py`（6A+6B） | 0 | **PASS：34 PASS / 0 FAIL / 0 BLOCKED / 1 NOT TESTED** |

证据：
- `docs/audit/stage6_logs/6a_version_after_logging.log`
- `docs/audit/stage6_logs/6a_selftest_after_fix.log`
- `docs/audit/stage6_logs/6b_real_probe.log`
- `docs/audit/stage6_logs/runtime_probe_result.json`

### 2.2 正式启动器 `启动.bat`

- 脚本先 `fltmc` 检查管理员权限，再通过 UAC 提权，最后执行 `python -m dfauto.app`。
- 本轮未实际经过 UAC（需要人工桌面确认），因此 `启动.bat` 本身标记 **NOT TESTED**；等价 Python/GUI 入口已实际验证。
- 正式启动器与游戏启动无关；本轮游戏由用户手动启动，未调用 WeGame。

## 3. 6A 启动能力逐项

| 检查项 | 结果 | 证据/说明 |
|---|---|---|
| Python 运行环境与 venv | PASS | 3.12.4，venv 内解释器 |
| 依赖导入 | PASS | 10 个核心依赖全部可导入 |
| 配置加载 | PASS | `config/config.yaml`；`automation.dry_run=True` |
| 日志初始化 | **PASS（修复后）** | 发现原无文件日志，已新增 `logging_setup.py`；日志落盘且幂等 |
| Controller 初始化 | PASS | `FastAgentController` 构造成功；只读 health 返回 |
| Controller Agent 响应 | NOT TESTED | 未发送真实总线命令；状态文件陈旧 |
| Perception 初始化 | PASS | 33 ROI、11 模板、25 节点；OCR 引擎加载/空白推理 |
| UI Network 加载 | PASS | 25 节点、48 条边 |
| Supervisor 初始化（未启动） | PASS | ModeController + CheckpointStore + SafetyLedger + Runtime 组件；未启动任务 |
| GameSession 初始化 | PASS | dry-run；检测到窗口时 `ensure_window()==True`，无动作 |
| GUI 启动/退出 | PASS | 自动关闭退出码 0；真实入口 `gui.main` 也返回 0 |
| 非法参数处理 | PASS | argparse 退出码 2 |
| 坏配置回退 | PASS | 读取失败后使用默认配置继续，退出码 0 |
| 证据写入 | PASS | 合成探针图成功写入 `stage6_logs` |

## 4. 6B 真实游戏感知逐项（实测 PASS）

### 4.1 进程与窗口发现

| 项 | 实际值 |
|---|---|
| 进程名 | `DeltaForceClient-Win64-Shipping.exe` |
| PID | 164900 |
| 进程创建时间 | 2026-11-15 23:20:01 |
| 可执行文件 | `D:\WeGameApps\rail_apps\DeltaForce(2001918)\DeltaForce\Binaries\Win64\DeltaForceClient-Win64-Shipping.exe` |
| 窗口句柄 | `0xe05fa`（十进制 919034） |
| 标题 | `三角洲行动  `（尾部有 2 个空格） |
| 窗口矩形 | `(472, 215, 1448, 794)` |
| 客户区 | `(480, 246, 1440, 786)`，960×540 |
| 状态 | alive=True、minimized=False、foreground=True |

未把 DeepSeek Harness/Edge 等标题含“三角洲”的窗口误认为游戏；候选过滤使用 exe 名 `DeltaForceClient-Win64-Shipping.exe`。

### 4.2 截图与完整性

- 截图后端：**现有 `LegacySessionController.capture()`**（`GameSession.shot()` → `winio.capture_window_np` → `ImageGrab` GDI 客户区截图）。
- 为保持只读，测试时设置 `game.force_foreground=False`，未改前台、未发送 ALT/键鼠。
- 结果：`shape=(540, 960, 3)`，dtype uint8；客户区 960×540，尺寸完全一致。
- 完整性/黑屏校验：mean=40.85、std=47.70、min=0、max=255、unique_gray=256、black_ratio=0.1412、white_ratio=0.0008、all_black=False、all_white=False。
- 窗口校验：截图时 foreground=True，窗口 alive=True，未最小化。
- 人工目视：截图完整显示游戏“模式选择/烽火地带”页面（顶部 常驻/精选/战役、主视觉、底部 4 张玩法卡），无黑边/白屏/桌面/其他窗口混入。
- 截图证据：`docs/audit/stage6_logs/6b_game_20261115_232244.png`（960×540，560,824 bytes，SHA256=`063A6B0AAF24A8E00CEC07900AFB137CEFE6C65173414CF84601E0D6243BADEC`）。

### 4.3 OCR 与页面状态

- OCR：18 行；关键文本包括 `常驻`、`精选`、`战役`、`烽火地带`、`前往游玩`、`全面战场`、`黑潮爆破`、`红鼠窝竞技场` 等。
- 页面识别：`mode_select`（模式选择页），score=2.0，confidence=0.667，evidence=`['烽火地带','全面战场']`。
- 稳定性：连续 3 帧识别均为 `mode_select`。

### 4.4 ROI

- 注册表 33 个 ROI：24 个 calibrated 可裁剪；9 个 `market.*` 未校准，按设计被拒绝（`PerceptionError: ROI 未校准`），未用于点击。
- 实际 ROI OCR：使用已校准的 `sell.header`（页面顶部区域）OCR 3 行，包含 `常驻`、`精选`、版本号等；说明 ROI 裁剪/坐标映射/OCR 管道可用。
- 说明：当前 `mode_select` 页面没有专用 ROI，页面识别主要依赖整帧文本 signature（与 UI Network 设计一致）；这不是失败，但若 6C 需要该页 ROI，建议单独校准。

### 4.5 证据文件

- `docs/audit/stage6_logs/6b_window_info.json`：窗口/候选/句柄信息
- `docs/audit/stage6_logs/6b_ocr_result.json`：截图 metrics、OCR 文本、state、ROI、稳定性、安全计数
- `docs/audit/stage6_logs/6b_game_*.png`：真实截图
- `docs/audit/stage6_logs/6b_game_*.txt`：OCR 文本
- `docs/audit/stage6_logs/6b_real_probe.log`：6B 逐项日志
- `docs/audit/stage6_logs/6b_game_process.txt`：进程列表证据

## 5. 失败原因与最小修复建议

本轮 6B **无 FAIL、无 BLOCKED**；以下为残余风险/改进建议，不阻塞 6B：

1. **截图后端依赖前台/未最小化**：现有 `ImageGrab` 截屏对后台/遮挡/最小化窗口可能拍到桌面或黑屏。本轮通过“用户手动保持游戏窗口前台、未最小化”满足条件。
   - 最小建议：在真实运行入口（6C/6D 前）增加前置检查 `win.is_foreground()`、`IsIconic()`；不满足则 BLOCKED 并提示用户手动切回游戏，**不要自动发送 ALT/键鼠**。后续如需后台截图，可评估只读 `PrintWindow` 后端，但本轮不重构。
2. **游戏标题尾部空格**：`find_game_window()` 的 `w.title == GAME_TITLE` 精确匹配不命中，靠“多个候选取最大客户区”回退成功。
   - 最小建议：后续把标题比较改为 `.strip()`（一行改动，不影响现有行为）。
3. **`mode_select` 无专用 ROI**：页面识别正常，但 ROI 语义不完整。
   - 最小建议：仅为需要导航/识别的页面补校准 ROI；不现在扩大数据范围。
4. **9 个 `market.*` ROI 未校准**：按设计拒绝，是正确安全行为；真实交易前必须校准。
5. **Agent 响应能力未验证**：本轮使用 `LegacySessionController` 截图，未发真实 `status` 总线命令；后续 6C 若使用 `FastAgentController`，需单独授权只读 status 验证。

## 6. 回归

- `tools/stage4_accept.py`：**PASS 66/66，549 断言**（已显式授权 `app.py` 日志初始化变更，未降低安全检查）。
- `tools/stage5e_accept.py`：**PASS 55/55，902 断言**（已显式授权阶段 6 新增日志/测试文件；5E 安全检查未降级）。
- `tests/test_stage6_runtime_logging.py`：**PASS 8 断言**。
- 6A/6B 只读探针：**PASS 34 / FAIL 0 / BLOCKED 0 / NOT TESTED 1**（唯一 NOT TESTED 为 Agent 响应能力）。

## 7. 未解决问题

- Agent 实际响应能力未验证（NOT TESTED）——本轮明确不发送真实总线命令。
- `启动.bat` 的 UAC 提权未实际执行（NOT TESTED）；等价入口已通过。
- 真实键鼠注入需要管理员权限；6C/6D 已以管理员前台执行，管理员点击生效。
- 6C 审计 NO_SAFE_PATH；用户授权后执行 1 次 lobby 点击，但非管理员 UIPI 拦截、仍 mode_select（FAIL/BLOCKED）；管理员重试后出现活动弹窗；后续受控恢复。
- 6D 正式执行 **PASS**（1 次点击 `特勤处`，lobby→部门页）；6E **PASS（受控范围）**（10/10 帧只读稳定）；测试后单次 ESC 回 lobby；无交易、无对局。

## 8. 下一步

6A/6B PASS；6C 已审计并恢复；6D PASS；6E 受控 PASS；最终 lobby。下一步仅在用户单独授权后补 6E 超时/重试/异常恢复、`dept_hub` 签名与 `home()` ESC×6 全链路；真实交易仍不得开始。


## 9. 阶段 6C 只读导航审计（未执行点击）

详细报告：`docs/audit/stage6_logs/6c_navigation_audit.md`；机器证据：`docs/audit/stage6_logs/6c_audit_result.json`。

### 9.1 审计结果

| 项目 | 结果 |
|---|---|
| UI Network v3 | PASS：25 节点、48 边；所有边 `submit=false` |
| 节点完整性 | **FAIL**：`nav_仓库`、`nav_特战干员`、`nav_改枪台` 无 signature |
| 起始 `mode_select` 节点 | 动态识别 PASS（6B 3 帧）；元数据 **FAIL**：`verify=unknown`、`frames_real=0` |
| 目标 `lobby` 节点 | `verify=fixture`、`frames_real=1`、signature `行前备战/显示装备` |
| 唯一候选路径 | `mode_select --E009--> lobby` |
| 严格 fixture 路径 | **无（FAIL）** |
| E009 操作定义 | 两步 click，但坐标均为 `(0.11,0.845)`（**FAIL：歧义**） |
| E009 切换验证 | `verify=synthetic`，无每步验证（**FAIL**） |
| E009 timeout | PASS：12.4s |
| E009 重试/失败分支 | **FAIL**：`retry=1`；失败 `on_error_next=lobby` 会调用 `home()`（ESC/点击/锚点） |
| E009 资产提交 | PASS：`submit=false` |
| 当前窗口实时复核 | **BLOCKED**：游戏窗口 foreground=False；未自动切前台、未截图 |
| 结论 | **NO_SAFE_PATH；未提交可执行点击授权** |

### 9.2 关键发现

1. E009 note 为“先点烽火地带卡片，再点前往游玩”，但两步坐标完全相同；当前帧 OCR 中 `前往游玩` 中心约 `(0.098,0.908)`，`烽火地带` 标题中心约 `(0.149,0.217)`，坐标无法唯一对应两步操作。
2. `mode_select` 网络节点无实机帧（unknown），尽管 6B 现场已识别 3 帧；该证据未进入网络元数据。
3. `retry=1` + `on_error_next=lobby` 的自动重试/回大厅不符合 6C “UNKNOWN 不盲目重试、失败停止”的要求。
4. “前往游玩”可能触发匹配/对局流程，需人工确认；本轮不点击、不验证。
5. 标准 `Navigator` 使用 `AgentIO` → 文件总线 `cap/click/key`，需要真实 Agent 总线；Agent 响应能力仍 **NOT TESTED**。6B 截图使用的是 `LegacySessionController`。
6. 截图/点击依赖游戏前台：`GameSession.shot/click_norm` 会调用 `win.foreground()`；6C 测试必须要求用户保持游戏前台并设置 `force_foreground=False`，窗口不在前台即 BLOCKED。

### 9.3 最小修复建议

1. 人工确认“前往游玩”实际行为；若进入匹配/对局，放弃该导航路径。
2. 将 E009 改为可区分、可验证的单步 `click_text("前往游玩")`（或人工确认的两个不同坐标），`retry=0`、`on_error_next=null`，并补充每步状态校验。
3. 为 `mode_select` 补充实机帧并升级 `verify`；补充 `edge_stats`。
4. 6C 执行器使用一次性受控模式：无自动重试、无自动 home、无自动切前台；每步后截图/识别；失败立即停止。
5. Agent 使用前做只读 `status` 握手；无响应则 BLOCKED。首测建议使用已验证的 `LegacySessionController` 受控单次点击，或先验证 Agent 再用 `FastAgentController`。

### 9.4 授权状态

- 审计阶段 **0 次点击、0 次键盘、0 次导航、0 次资产操作**；审计后经用户单独授权执行了 1 次 lobby 点击（见 §10），结果 UIPI FAIL/BLOCKED。
- 因路径不满足安全/完整/可验证条件，审计阶段未提交可执行授权；后续点击为单独授权的一次受控尝试。


## 10. 阶段 6C 实际执行尝试（2026-11-15 23:45）

- 用户授权：执行 lobby，确认不会进入对局；另行授权本次自动切前台一次。
- 执行前：`mode_select`（OCR evidence 烽火地带/全面战场）；OCR 定位 `前往游玩` box=(50,479,138,502)，中心 `(0.0979,0.9083)`。
- 执行：通过 `LegacySessionController`/`GameSession.click_norm` 执行 **1 次**真实点击；**无重试、无自动恢复、无资产操作**；点击前将游戏切到前台一次（用户单独授权）。
- 点击后：连续 3 次截图/OCR/状态识别仍为 `mode_select`；没有到达 `lobby`。
- 结果：**FAIL/BLOCKED（UIPI 权限阻断）**。点击前/后截图与 JSON 见 `6c_lobby_before_20261115_234524.png`、`6c_lobby_after_20261115_234524.png`、`6c_lobby_once_result.json`。
- 诊断：
  - 当前 DFAuto Python 进程完整性级别 `8192`（Medium）；
  - 游戏 `DeltaForceClient-Win64-Shipping.exe` 完整性级别 `12288`（High）；
  - 现有高完整性 Agent（PID 129040）存在，但 `live_agent` 的 5E 守卫默认拒绝 `screen_click/click` 等动作，未绕过；
  - 因此非管理员进程的 `SendInput` 被 UIPI 静默拦截，Legacy 点击不产生游戏效果。
- 未执行第二次点击；未尝试关闭/绕过安全机制。
- 最小修复建议：以管理员身份运行 DFAuto/受控测试脚本（与游戏同级），或经用户明确批准后为 Agent 导航提供受控授权；当前不自行提权、不绕过 5E 守卫。


## 11. 阶段 6C 管理员重试（2026-11-15 23:50）

用户明确授权“以管理员身份重新授权重试”。通过 UAC 提权运行一次性脚本，执行结果：

| 项 | 结果 |
|---|---|
| 提权 | 成功（管理员进程） |
| 点击前页面 | `mode_select` |
| 点击目标 | OCR `前往游玩`，center=(0.0979,0.9083) |
| 点击次数 | **1**（无重试、无第二次点击） |
| 点击后首帧 | `reward_popup`（evidence: 继续） |
| 当前页面（3 帧后复核） | **UNKNOWN/活动弹窗**：`全新联动传说武器外观免费送…`，OCR 有“继续/前往参与”等；未命中 lobby signature |
| 资产操作 | 0 |
| 是否进入对局 | 未进入；但未到达 lobby |
| 结论 | **FAIL/UNKNOWN**：点击已生效（提权后 UIPI 解决），但目标验证失败，出现未建模活动弹窗；按边界立即停止，未点击“继续/前往参与” |

证据：
- `docs/audit/stage6_logs/6c_lobby_admin.log`
- `docs/audit/stage6_logs/6c_lobby_once_result.json`
- `docs/audit/stage6_logs/6c_admin_retry_summary.json`
- `docs/audit/stage6_logs/6c_lobby_before_20261115_235021.png`
- `docs/audit/stage6_logs/6c_lobby_after_20261115_235021.png`（过渡帧）
- `docs/audit/stage6_logs/6c_lobby_state_2.png`（当前活动弹窗）
- `docs/audit/stage6_logs/6c_lobby_current_state.json`

### 最小修复建议

1. 人工确认该活动弹窗是否可安全关闭；当前 UI Network 没有 `reward_popup`/活动弹窗的导航边，不能盲目点击“继续/前往参与”。
2. 在 UI Network 中增加活动弹窗识别节点与“关闭/继续”低风险边，并补验证；重新审计后再授权。
3. 或由用户手动关闭活动弹窗，保持 mode_select，再重跑 6C 单次点击/验证。
4. E009 仍应改为可验证单步/明确坐标、`retry=0`、失败停止；当前测试使用 OCR 单步点击而非 E009 两步。
5. 管理员权限下 UIPI 已解决；后续真实输入应继续以管理员运行。


## 12. 关闭弹窗后再尝试（2026-11-15 23:56）

用户要求“人工确认并手动关闭活动弹窗，保持 mode_select，再重新授权单次 lobby 点击”。管理员脚本执行结果：

- 启动后已无法找到活动弹窗；当前页面已变为 **`specops_3d`**（3D 特勤处/行动准备视角，OCR evidence `开始游戏`）。
- 脚本按安全逻辑 **未点击**（0 次）：既没有可关闭弹窗，初始状态也不是 mode_select，不能执行 lobby 点击。
- 连续 3 帧均为 `specops_3d`，稳定；未点击“开始游戏”，未进入对局。
- 当前状态不是目标 `lobby`（`行前备战/显示装备`），也不是起始 `mode_select`；按边界停止，未尝试 ESC/TAB 返回。

证据：
- `docs/audit/stage6_logs/6c_popup_then_lobby_result.json`（BLOCKED，click_count=0）
- `docs/audit/stage6_logs/6c_final_state.json`（3×specops_3d）
- `docs/audit/stage6_logs/6c_popup_before_20261115_235636.png` / `6c_final_state_specops3d.png`

结论：**UNKNOWN/STOPPED**。需要人工将游戏恢复到 `mode_select`，或另行授权 ESC/TAB 返回操作；不可继续点击“开始游戏”或活动按钮。


## 13. 用户授权 ESC/TAB 返回 mode_select（2026-11-16 00:03，PASS）

用户授权“自动切前台一次 + 使用 ESC/TAB 返回”。管理员执行结果：

| 步骤 | 实测 |
|---|---|
| 初始状态 | `specops_3d`（研发部/开始游戏） |
| 按键 1 | `tab` → `lobby`（evidence 行前备战） |
| 按键 2 | `esc` → `mode_select`（evidence 烽火地带/全面战场） |
| 最终连续 3 帧 | `mode_select` 稳定 |
| 点击次数 | 0 |
| 是否进入对局 | 否 |
| 资产操作 | 0 |

结果：**PASS**。证据：
- `docs/audit/stage6_logs/6c_return_mode_select_result.json`
- `docs/audit/stage6_logs/6c_return_mode_select_admin.log`
- `docs/audit/stage6_logs/6c_final_mode_select.json`
- `docs/audit/stage6_logs/6c_final_mode_select.png`

当前已回到 `mode_select`，未执行 lobby 点击；等待用户对“单次 lobby 点击”再次授权。


## 14. 阶段 6D/6E 尝试（2026-11-16 00:07–00:08）

> 历史失败尝试；正式执行结果见 §15（6D PASS / 6E 受控 PASS）。

用户要求尝试运行 6D/6E，保持过去的安全要求。执行结果：

### 6D

- 管理员运行受控探针；当前窗口前台。
- 分类器报告 `mode_select`，但实际截图是 **3D 大厅 lobby**（可见 `进入特勤处/仓库/设置/退出游戏`，无 `行前备战/显示装备`；OCR 含 `烽火地带/全面战场` 导致 mode_select 误判）。
- 计划点击顶部“精选”标签；当前大厅没有该标签，OCR 未找到，**0 次点击**，按安全规则停止。
- 结论：**BLOCKED（页面状态误识别 + 目标控件不存在）**；未执行低风险操作，未进入对局，资产操作 0。

### 6E

- 在停止 6D 后，执行 **只读** 连续 10 帧截图/OCR/状态识别（约 5–8 秒）。
- 结果：10/10 帧分类器均为 `mode_select`，窗口存活、前台；但人眼/OCR 证据表明实际是 **3D 大厅 lobby**，说明状态分类器误判。
- 未点击、未按键、未做页面切换；因此 6E 的页面切换/超时重试/异常恢复/进程监控（除窗口存活外）未覆盖。
- 结论：**PARTIAL（只读连续采集通过；状态识别正确性 FAIL；页面切换/重试 NOT TESTED）**。

### 关键发现：`mode_select`/`lobby` 误分类

- `mode_select` 节点 signature=`烽火地带/全面战场/退出游戏`，`min_hits=2`；当前大厅同时有 `烽火地带/全面战场`，导致误判。
- `lobby` 节点 signature=`行前备战/显示装备` 与当前大厅 UI 不匹配（可能版本变化）。
- 最小修复：为 lobby 增加 `进入特勤处/仓库/设置` 等签名字段，为 mode_select 增加 `常驻/精选/战役` 强签名或 negative；重新验证后再跑 6D/6E。

### 当前状态

- 实际页面：**3D 大厅 lobby**（不是 mode_select 分类结果）。
- 6D：BLOCKED/0 点击；6E：只读部分完成；无资产操作、未进入对局。
- 证据：`6d_6e_admin.log`、`6d_6e_result.json`、`6e_readonly_result.json`、`6de_actual_state.json`、`6de_before_20261116_000727.png`。

## 15. 阶段 6D/6E 正式执行（2026-11-16 00:16–00:19，PASS）

用户最新授权：先执行大厅 ESC/点击回档机制，确保回到大厅，再执行 D/E 测试。实际页面复核后，**当前已在真实 3D 大厅**，因此未重复发送 ESC×6/锚点点击；先以截图/OCR/状态三重确认大厅，再执行 6D，最后单次 ESC 返回大厅。

### 15.1 执行前状态复核

| 项 | 实测 |
|---|---|
| 窗口 | `DeltaForceClient-Win64-Shipping.exe`，PID 164900，hwnd `0xe05fa`，960×540 |
| 前台 | 管理员脚本切前台后 `is_foreground()=True` |
| 分类器 | `lobby`，score=1.0，evidence=`行前备战`（本轮已正确识别） |
| OCR 关键行 | `开始游戏/仓库/特战干员/部门/交易行/特勤处/改枪台/行前备战` |
| 截图 | `6de_lobby_before_20261116_001656.png` |
| 回档机制 | **未执行 ESC×6/锚点**：已在真实大厅；执行反而可能破坏状态。回档目标已满足，记录 `recovery.needed=false`。 |

### 15.2 6D 有限低风险操作

- 目标：大厅顶部导航 `特勤处`（精确 OCR 文本匹配，**明确排除 `开始游戏`**）。
- 定位：OCR box `(407,21)-(436,34)`，归一化中心 `(0.4391,0.0509)`。
- 操作：管理员前台单击 **1 次**；无重试。
- 执行后：分类器 `specops`，score=3.0，evidence=`技术中心/制药台/防具台`；OCR 出现 `升级制造/工作台/仓库/技术中心/制药台/防具台/进入特勤处`。
- 实际页面：**特勤处部门概览页**（非对局、非生产执行页）。
- 结论：**6D PASS**——单次低风险点击生效，页面状态发生可验证变化；未点击设施/生产/开始游戏，资产操作 0。
- 截图：`6de_lobby_after_click_20261116_001656.png`；结果：`6de_lobby_specops_result.json`。

### 15.3 6E 连续运行（受控范围）

- 在 6D 后的特勤处部门页执行 **只读** 连续 10 帧截图/OCR/状态识别。
- 结果：10/10 帧均为 `specops`（score 3.0），窗口存活、前台；每帧耗时约 1.48–2.27s。
- 6E 期间 **0 点击、0 按键**；页面切换（lobby→特勤处）由 6D 覆盖。
- 结论：**6E PASS（受控范围：连续只读监控稳定）**；超时/重试/异常恢复未在本轮真实验证，保留为 NOT TESTED，不代表全量 6E 完成。
- 证据：`6de_lobby_6e_cycle_0..9_20261116_001656.png`、`6de_lobby_specops_result.json`。

### 15.4 测试后返回大厅

- 从特勤处部门页执行 **单次 ESC**（不点击、不循环、不重试）。
- 结果：分类器 `lobby`，score=1.0，evidence=`行前备战`；OCR `开始游戏/仓库/特勤处/行前备战`；最终实际为 3D 大厅。
- 结论：**PASS_RETURNED_LOBBY**；1 键、0 点击。
- 证据：`6de_return_after_20261116_001822.png`、`6de_return_lobby_once_result.json`。

### 15.5 安全与残余限制

- 总操作：6D 1 次点击；返回 1 次 ESC；6E 0 输入；无自动重试。
- 对局：未进入；开始游戏未点击；无匹配/排队。
- 资产：0 次购买/出售/兑换/制造/领取/上架；未点击设施/生产按钮。
- 分类器残余：`lobby` 本轮正确；但特勤处部门页被归为 `specops`（实际为部门概览），页面语义仍偏粗，需后续补 `dept_hub` 签名；不影响本轮“页面已切换”验证。
- `home()` 的 ESC×6/锚点自动回档未执行；本轮以“先确认大厅 + 测试后单次 ESC”完成安全回档。若以后需要验证 `home()` 全链路，必须从非大厅状态单独授权并逐步复核。

## 16. 6F 进入特勤处只读验证（2026-11-16 00:33–00:35，PASS）

用户指令：“进入特勤处做只读验证”。在已确认大厅的前提下执行，进入后仅截图/OCR/状态识别，不点击设施/生产/开始游戏。

### 16.1 进入过程

| 步骤 | 操作 | 结果 |
|---|---|---|
| 1 | 大厅实际复核 | 分类器 `lobby`，score 2.0，evidence `行前备战/显示装备`；OCR `开始游戏/仓库/特勤处` |
| 2 | 单击大厅顶部 `特勤处` | 1 次点击 `(0.4391,0.0509)`；进入特勤处部门页（`specops`，score 3.0；`技术中心/制药台/升级制造/进入特勤处`） |
| 3 | 单击部门页 `进入特勤处` | 1 次点击 `(0.8656,0.8315)`；进入 3D 第一人称特勤处；分类器 `specops_3d`，score 1.0，evidence `开始游戏`；截图可见 `M2/研发部门/开始游戏` |

首次 6F 脚本在进入后使用了过严的 OCR 自定义规则（要求同时出现 `表情` 与 `开始游戏`），当前画面 OCR 仅 3 行，未命中 `表情`，脚本按安全规则停止并报 FAIL；分类器与截图已确认进入成功，**未再点击**。随后执行纯只读 10 帧验证。

### 16.2 只读验证结果

- 10 帧全部 `specops_3d`，score 1.0；画面 mean 47.78–47.98、std 41.76–41.87，非黑屏/纯色。
- 6F 只读阶段 **0 点击、0 按键**；未点击设施/生产/`开始游戏`；未进入对局。
- 结论：**6F PASS**（进入特勤处 + 10 帧只读稳定）。
- 当前停留在 3D 特勤处；可用 TAB 返回大厅，但本轮未执行。

### 16.3 证据

- [6f_specops_verification_summary.json](D:/DELL/Documents/DFAuto/docs/audit/stage6_logs/6f_specops_verification_summary.json)
- [6f_specops_readonly_only_result.json](D:/DELL/Documents/DFAuto/docs/audit/stage6_logs/6f_specops_readonly_only_result.json)
- [进入前截图](D:/DELL/Documents/DFAuto/docs/audit/stage6_logs/6f_specops_before_20261116_003347.png)
- [部门页截图](D:/DELL/Documents/DFAuto/docs/audit/stage6_logs/6f_specops_dept_20261116_003347.png)
- [3D 特勤处截图](D:/DELL/Documents/DFAuto/docs/audit/stage6_logs/6f_specops_ro_before_20261116_003430.png)
- [首次进入执行日志](D:/DELL/Documents/DFAuto/docs/audit/stage6_logs/6f_specops_readonly_admin.log)、[只读执行日志](D:/DELL/Documents/DFAuto/docs/audit/stage6_logs/6f_specops_readonly_only_admin.log)

## 17. 6G 特勤处设施导航与只读信息识别审计（2026-11-16 00:49–00:56，0 次真实设施点击）

用户要求：先完成审计，提交第一个设施计划；**不得擅自执行真实设施点击**。

> 本节记录 6G 审计阶段（0 点击）；技术中心获批后的实机执行结果见 §18。

### 17.1 6F FAIL 修正

- 根因：首次进入 3D 特勤处后，工具自定义 `actual_kind` 把页面分类绑定到非必要 OCR 关键词 `表情`；实际 OCR 仅 3 行，未识别 `表情` 就误报 FAIL。分类器本身为 `specops_3d`/score 1.0。
- 修正：新增 `src/dfauto/stage6_validation.py`，分离页面分类/OCR 关键词/帧稳定性；关键词缺失只 WARN，不改变页面分类；无文本/UNKNOWN 仍安全停止。
- 回归：`tests/test_stage6g_validation.py` **15/15 PASS**，使用 6F 真实截图；3D 两帧结果为 `PASS_WITH_WARNINGS`。
- 复验：`6g_6f_revalidation_result.json`；日志 `6g_validation_test.log`。

### 17.2 设施网络审计

| 发现 | 证据 | 结论 |
|---|---|---|
| `facility_bullets` 签名仅 `满级`，无法区分工作台/技术中心 | 真实技术中心截图被分类为 `facility_bullets`；`facility_detail.title` ROI 读出 `技术中心` | 新增 `facility_tech`；`facility_bullets` 收窄为工作台 |
| E016 `(0.3037,0.246)` 实际是工作台 | 6F 部门页 OCR：工作台 `(0.3042,0.2463)`，技术中心 `(0.1234,0.2454)` | 禁止复用 E016 进技术中心 |
| `facility_pharma`/`facility_armor` 均为 `满级` + unknown | 无真实详情样本，frames_real=0 | 不可导航，先补样本 |
| 入口边 retry=1 + on_error_next=lobby | E016/E020/E024 | 6G 执行器必须 retry=0、失败即停 |
| 返回边 ESC 仅 synthetic | E019/E023/E027 | 首次设施逐段截图验证 |

### 17.3 第一个设施计划

选择 **技术中心**：唯一有真实详情页截图、标题 ROI 可读、风险最低。

- 2 次左键：大厅 `特勤处` → specops；specops `技术中心` → 详情；
- 2 次 ESC：详情→specops；specops→lobby；
- 读取字段：名称/等级可读；槽位/生产状态/材料/时间/产品名不可见即 UNKNOWN；
- 禁止制造/升级/领取/购买/出售/兑换/开始游戏；
- `retry=0`，失败即停，不调用 home()。

完整计划：`docs/audit/stage6_logs/6g_first_facility_plan.md`。

### 17.4 业务只读字段与能力矩阵

| 设施 | 真实进入 | 正确识别 | 信息读取 | 返回验证 | 仅离线 | 剩余 |
|---|---|---|---|---|---|---|
| 技术中心 | 否（历史真实截图） | 否（当前误分类） | 部分（标题/等级/网格；槽位等 UNKNOWN） | 否 | 是 | 新增节点/边/标题签名；首次实机 |
| 制药台 | 否 | 否（unknown） | 无 | 否 | 是 | 真实样本+签名 |
| 防具台 | 否 | 否（unknown） | 无 | 否 | 是 | 真实样本+签名 |
| 3D 特勤处（6F） | 是 | 是 | 仅页面级 | 历史 TAB/ESC；6F 未执行返回 | 否 | 设施级信息识别 |

本阶段 **0 次真实设施点击、0 点击生产/购买/出售/兑换/领取/升级、0 对局**。

### 17.5 证据

- `docs/audit/stage6_logs/6g_facility_nav_audit.md`
- `docs/audit/stage6_logs/6g_facility_nav_audit.json`
- `docs/audit/stage6_logs/6g_page_contracts.json`
- `docs/audit/stage6_logs/6g_first_facility_plan.md`
- `docs/audit/stage6_logs/6g_6f_revalidation_result.json`
- `docs/audit/stage6_logs/6g_validation_test.log`
- `tests/test_stage6g_validation.py`、`src/dfauto/stage6_validation.py`

## 18. 6G 技术中心首次只读导航执行（2026-11-16 01:03，PASS）

用户批准执行 `6g_first_facility_plan.md`，范围仅限技术中心；`retry=0`，失败即停，不调用 `home()`。

### 18.1 执行记录

| 步骤 | 操作 | 实测结果 | 证据 |
|---|---|---|---|
| S0 | 检查进程/窗口/前台/页面 | PID 164900，hwnd 919034，存活、前台；`state=lobby` | `6g_tech_00_lobby_before_20261116_010306.png` |
| S1 | 大厅单击 `特勤处` 1 次 | `state=specops`；OCR `升级制造` | `6g_tech_01_specops_after_20261116_010306.png` |
| S2 | 部门页单击 `技术中心` 1 次 | 详情页；`facility_detail.title` ROI=`技术中心`；全帧含 `制造` | `6g_tech_02_detail_after_20261116_010306.png` |
| S3 | 页面确认 | legacy 分类 `facility_bullets`；标题 ROI=`技术中心`；3 帧全同、稳定 | `..._frame2/3.png` |
| S4 | 只读信息 | 名称=`技术中心`；等级=`Lv.3（满级）`；槽位/状态/材料/时间/产品名=`UNKNOWN` | `6g_tech_readonly_result.json` |
| S5 | ESC#1 | 返回 `specops`；OCR `升级制造` | `6g_tech_04_back_specops_20261116_010306.png` |
| S6 | ESC#2 | 返回 `lobby`；OCR `行前备战` | `6g_tech_05_back_lobby_20261116_010306.png` |

### 18.2 设施信息识别表

| 字段 | 值 | 说明 |
|---|---|---|
| 设施名称 | 技术中心 | 标题 ROI 读出 |
| 设施等级 | Lv.3（满级） | 全帧 OCR |
| 生产槽位 | UNKNOWN | 详情页未显示可判定槽位 |
| 当前生产状态 | UNKNOWN | 无明确状态文本 |
| 可见材料数量 | UNKNOWN | 无材料数量文本 |
| 可见生产时间 | UNKNOWN | 无剩余时间文本 |
| 可见产品信息 | UNKNOWN；产品图标网格可见 | 未逐项识别名称 |

### 18.3 输入与安全

- 实际左键：**2 次**（大厅 `特勤处`、部门页 `技术中心`）。
- 实际按键：**2 次 ESC**（详情→部门、部门→大厅）。
- 自动重试：0；`home()`：0；资产操作：0；对局：0；`开始游戏`：0。
- 返回路径逐段截图验证：`facility detail → specops → lobby`。
- 最终状态：**lobby**。

### 18.4 结论与残余

- 结论：**PASS**（15/15 检查通过）。
- 残余：legacy 分类仍将技术中心归为 `facility_bullets`，需补 `facility_tech` 节点/边；制药台/防具台未进入、无真实详情样本，禁止导航。
- 本轮到此停止，未自动探索其他设施或进入下一阶段。

证据：`docs/audit/stage6_logs/6g_tech_readonly_result.json`、`6g_tech_00..05` 截图、`6g_tech_readonly_admin.log`。

## 19. 6H 页面识别与设施导航体系收敛（2026-11-16 01:10–02:20，PASS_WITH_WARNINGS）

**本阶段 0 真实游戏输入；只做离线代码修改、真实截图回归和文档。**

### 19.1 完成内容

| 任务 | 结果 |
|---|---|
| A 页面识别审计 | 发现 `facility_bullets` 仅 `满级`、技术中心无节点、`specops_3d` 网络 unknown、设施边 retry=1 等问题 |
| B 设施分类修复 | 新增 `facility_tech`；`facility_bullets` 收窄为工作台；技术中心不再误识别为工作台 |
| C 统一识别结果 | `RecognitionResult` / `recognize_page()`：state/confidence/evidence/warnings/recognition_source/unknown_reasons；冲突/低置信度/未知 → UNKNOWN |
| D 设施信息读取 | `read_facility_info()`：技术中心 name/level 可读；槽位/状态/材料/时间/产品名 UNKNOWN |
| E UI Network | 26 节点/51 边；facility_tech + 真实边；E016 修复；设施边 retry=0/无 home；pharma/armor 保持 unknown |
| F 真实截图回归 | 新增 44 项 6H 测试；技术中心真实截图回归通过 |
| G 回归验收 | 全量 `tests/test_*.py` **36/36 脚本 PASS**；历史 accept 脚本有环境/旧基线警告 |
| H 文档同步 | 本报告、6H 实施报告、ROADMAP/PROJECT_STATE/RISK_REGISTER/README/进度已更新 |

### 19.2 关键页面能力

| 页面 | 真实验证来源 | 识别 | 证据 |
|---|---|---|---|
| lobby | 6F/6G 实机 | PASS | `行前备战/显示装备` |
| specops | 6F/6G 实机 | PASS | `技术中心/制药台/防具台/升级制造` |
| specops_3d | 6F 实机 | PASS | `开始游戏` + negative；fixture 帧 |
| 技术中心 facility_tech | 6G 真实进入 + 真实截图 | PASS | 标题 ROI=技术中心 + 制造 |
| 工作台 facility_bullets | 真实 fixture | PASS | 标题 ROI=工作台 + 制造；negative 技术中心 |
| 制药台/防具台 | 无真实详情样本 | UNKNOWN | 禁止导航 |

### 19.3 设施信息

技术中心真实截图：`facility_name=技术中心`、`facility_level=Lv.3（满级）`；
`production_slots/production_status/material_quantities/remaining_time/product_names=UNKNOWN`；
产品图标网格可见但图标名称识别未实现。

### 19.4 测试与验收

- 6H 新增 `tests/test_stage6h_pages.py`：**44/44 PASS**。
- 全量 tests：**36/36 脚本 PASS**（`6h_all_tests_summary.json`）。
- Stage 1–5E accept 脚本未全绿：stage1/2 的 `ui_network`/`_audit_graph` 及 config 基线漂移（网络为 6H 有意更新；config 非 6H 改动）；stage3/4/5/5e 受“游戏正在运行”环境检测与旧 manifest 影响。**未修改旧断言或伪造结果**；详见 6H 实施报告 §8。

### 19.5 结论

**PASS_WITH_WARNINGS**：6H 核心目标完成；技术中心分类冲突已修复；制药台/防具台、产品图标识别、历史验收基线仍为未完成/警告项。

完整实施报告：`docs/audit/stage6_logs/6h_implementation_report.md`；离线证据：`6h_offline_evidence.json`；全量测试汇总：`6h_all_tests_summary.json`。

## 20. 6I-Overnight 设施真实验证（2026-11-16 02:28–02:53，PASS_WITH_WARNINGS）

- 截止守卫：`tools/overnight_deadline.py`（07:40/07:45/07:48/07:50）。
- 真实游戏：PID 164900，hwnd 919034；仅制药台/防具台只读导航。
- 制药台：大厅→特勤处 1 点击；制药台 1 点击；标题 ROI=制药台；3 帧稳定；ESC×1→specops；**REAL_GAME_PASS**；2 点击/1 ESC。
- 防具台：specops→防具台 1 点击；标题 ROI=防具台；3 帧稳定；ESC×1→specops；**REAL_GAME_PASS**；1 点击/1 ESC。
- 信息：两设施名称/等级可读；槽位/状态/材料/时间/产品名 UNKNOWN；产品图标名称识别未实现。
- 网络：26 节点/51 边；facility_pharma/armor 标题签名 fixture；E020/E023/E024/E027 fixture/retry=0。
- 测试：6I 44/44；6H 44/44；network 19/19；nav replay 19/19；全量 tests 37/37 脚本 PASS。
- 安全：0 资产/0 对局/0 home/0 重试。
- 证据：`docs/audit/overnight_20261116/OVERNIGHT_FINAL_REPORT.md`、`OVERNIGHT_EVIDENCE.json`、`overnight_pharma_result.json`、`overnight_armor_result.json`。

### 20.1 结论

**PASS_WITH_WARNINGS**：设施真实导航完成；业务数据仅 name/level 可读；产品图标/槽位/材料/时间仍 UNKNOWN；历史 Stage1-5E accept 环境/旧基线警告保留。
