# MAA Pipeline 机制一手证据审计（本地真实安装 · 只读）

- 审计对象：本机安装的 MaaAssistantArknights（MAA）Pipeline 声明式任务系统
- 审计日期：2026-11-15（Asia/Shanghai）
- 审计方式：只读。仅使用 PowerShell / Python 读取本地文件；本文件是本次唯一写入。
- 审计人：subagent `maa-evidence`（受 `lead` 委派）
- 证据等级说明：
  - **【直接】** = 文件原文（JSON 逐字）、日志原文（带行号）、二进制字符串原文
  - **【间接】** = 由 JSON 用法/命名/内嵌 `*_Doc` 说明推断，未获官方文档确认
  - **UNKNOWN** = 未亲自验证，不猜

> 重要前提（版本）：安装目录**目录名**为 `MAA-v6.20.1-win-x64`，但**当前实际磁盘上的 MaaCore 是 v6.21.3**：
> `E:\AI-Agent\MAA-v6.20.1-win-x64\debug\asst.log` **L130993** `Version v6.21.3`、**L130994** `Built at Nov  3 2026 19:38:36`、
> **L130995** `User Dir E:\AI-Agent\MAA-v6.20.1-win-x64\`；`MAA.exe` 文件版本 6.21.3；
> `MaaCore.dll`（6,418,432 字节，mtime 2026-11-03 19:50）内含 ASCII 串 `6.21.3`（出现 1 次）。
> 同一份 asst.log 同时覆盖了 v6.20.1（L3，2026-10-28）→ v6.21.1（L98535）→ v6.21.2（L119108）→ v6.21.3（L130993）的多次自更新历史，
> 因此下文引用日志时会标注该行所属版本时段；引用 JSON 时一律以**当前磁盘文件**为准。

---

## 0. 结论摘要

1. **Pipeline 是单文件字典 + 大量分模块字典**：`E:\AI-Agent\MAA-v6.20.1-win-x64\resource\tasks\tasks.json` 顶层是 `dict`，**1113 个节点**（239,612 字节）；`resource\tasks\` 递归共 **89 个 json / 3955 个节点**。安装包**不含任何官方文档**（`filelist.txt` 中 `.md` 与 `docs` 命中 0 次；无 `interface.json`），字段语义只能靠 JSON 内嵌 `*_Doc`、运行日志、`MaaCore.dll` 字符串表三方交叉验证。
2. **本项目版本里"识别器"字段名是 `algorithm`，不是 `recognition`**：`algorithm` 在 tasks.json 出现 339 次（JustReturn 195 / OcrDetect 130 / MatchTemplate 10 / FeatureMatch 4），而 `recognition` 在 tasks.json 与全部 89 个任务 json 中均出现 **0 次**；`MaaCore.dll` 同区域字符串表含 `algorithm` 与 `"Unknown algorithm in task"`，未见 `recognition` 作为任务字段名的用法。网上大量教程里的 `recognition` 写法与本机版本不符。
3. **节点 = 一个"声明式回合"**：识别（`algorithm`+`template`/`text`+`roi`+`templThreshold`）→ 动作（`action`：DoNothing/ClickSelf/ClickRect，+`specificRect`/`rectMove`/`specialParams`）→ 时序（`preDelay`/`postDelay`/`maxTimes`）→ 路由（`next`/`onErrorNext`/`exceededNext`/`sub`/`baseTask`）。日志对每个候选节点逐条打印 `match_templ | <模板> [opencv] score: ... rect: ... roi: ...`（L131871/L131872），是本机唯一能直接证明 `roi` 语义的证据。
4. **路由模型 = 候选集轮询 + 重试预算**：引擎每轮把"当前候选名列表"整表识别一遍，命中即执行 `action` 并把候选集替换为该节点的 `next`；未命中则 `cur_retry+1`，**`cur_retry` 打满 `retry_times`（=20）后切换到 `onErrorNext` 并把 `cur_retry` 归零**。最新 v6.21.3 会话完整实录（两条分支各打满 20 次，每次约 0.5 s）：`Infrast-Entry` 对候选 `InfrastDefault` 从 `cur_retry` 0 重试到 20（L131882→L131942，22:20:09.174→22:20:18.950），随后候选集变为 `Infrast-Entry@SwitchTheme@ToggleSettingsMenu`（= 该节点 `onErrorNext` 的唯一元素）且 `cur_retry` 归零（L131947），再重试 0→20（L132007），最终抛 `ERR Sub error and not ignored Infrast-Entry`（L132012）。
5. **`X#next` 是解析期内联展开，`#back` 解析为当前任务链根名**：asst.log L1683 的 `to_be_recognized` 列表与 `tasks.json` 的 `FightMissionFailed.next` + `StartUpThemes.next` + `MainThemes.next(["#back"])` + `CloseAnnos.next` **逐项可复算**（见 §5.3）。`tasks.json` 内嵌 `next_Doc` 原文亦给出书面定义："用于标记一个任务链的所有入口，一般是 #back 或者 XXXBegin#next"（节点 `MainThemes`）。
6. **`maxTimes` 超限后走 `exceededNext`，`sub` 失败默认不忽略**：日志有 `exec times exceeded the limit ... {"exec_times":..., "max_times":..., "what":"ExceededLimit"}` 两例（L1548/L1872，v6.20.1 时段），与 `FightMissionFailed.maxTimesDoc`（"这是失败次数的限制，超过此限制会停止任务"）+ `exceededNext:["FightMissionFailedAndStop"]` 对应；`sub` 侧有 `ERR Sub error and not ignored Infrast-Entry`（L132012，v6.21.3）。这两条是 DFAuto 目前完全缺失的"失败升级 / 子任务失败传播"通道。

---

## 1. 本地安装路径与文件清单（绝对路径）

**安装根目录**：`E:\AI-Agent\MAA-v6.20.1-win-x64\`（实际已存在并确认；目录名过期，见文首版本说明）

### 1.1 根目录关键文件

| 绝对路径 | 大小 | 说明 |
|---|---|---|
| `E:\AI-Agent\MAA-v6.20.1-win-x64\MAA.exe` | 0.34 MB | GUI 启动器；FileVersion **6.21.3** |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\MaaCore.dll` | 6,418,432 B（6.12 MB） | Pipeline 引擎本体；内含任务字段名/报错字符串表 |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\MAA.dll` | 4.9 MB | GUI 逻辑 |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\fastdeploy_ppocr_maa.dll` | 1.12 MB | OCR 后端 |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\opencv_world4_maa.dll` | 12.99 MB | 模板匹配（日志中的 `[opencv]`） |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\onnxruntime_maa.dll` | 18.12 MB | ONNX 推理 |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\filelist.txt` | 755,023 B | 安装文件清单；**不含任何 `.md` / `docs`**（已用正则验证） |

### 1.2 `resource\` 目录

| 绝对路径 | 说明 |
|---|---|
| `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\tasks\` | **Pipeline 根目录**（89 个 json / 3955 节点，见 §1.3） |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\tasks\tasks.json` | 主任务字典，239,612 B，**1113 节点** |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\template\` | 模板图库：**126 个目录 / 2886 张图**（顶层 20 个子目录 + 7 张 png，如 `LoadingIcon.png`、`PopupConfirm.png`、`empty.png`） |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\config.json` | 全局参数，10,155 B（§4） |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\ocr_config.json` | 34 B；全部内容即 `{"equivalence_classes": []}`，无任何阈值配置 |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\global\` | 按客户端区服（本机仅 `YoStarKR`）覆盖 `resource\template\...` 的同名模板（分服差异图） |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\onnx\` | `skill_ready_cls.onnx`、`deploy_direction_cls.onnx`、`operators_det.onnx`（日志 L9/L12/L15） |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\PaddleOCR\`、`PaddleCharOCR\` | OCR 模型目录（日志 L18/L21 "load resource\PaddleOCR"） |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\battle_data.json` / `infrast.json` / `item_index.json` / `recruitment.json` / `stages.json` / `version.json` / `copilot\` / `roguelike\` / `custom_infrast\` / `minitouch\` / `platform_diff\` / `Arknights-Tile-Pos\` | 其他业务数据（非本次 pipeline 范围） |

### 1.3 `resource\tasks\` 下 json 清单（逐目录统计）

| 相对目录 | json 文件数 | 节点数 |
|---|---|---|
| `resource\tasks\`（根，含 `tasks.json`） | 1 | 1113 |
| `resource\tasks\Roguelike\` | 8 | 1430 |
| `resource\tasks\Stages\` | 48 | 532 |
| `resource\tasks\MiniGame\` | 14 | 329 |
| `resource\tasks\RA\` | 2 | 283 |
| `resource\tasks\RA\plugin\` | 2 | 136 |
| `resource\tasks\Copilot\` | 1 | 68 |
| `resource\tasks\UiTheme\` | 12 | 61 |
| `resource\tasks\hotfix\` | 1 | 3 |
| **合计** | **89** | **3955** |

（`hotfix\ocr_replace.json` 是 OCR 文本替换补丁；`UiTheme\*.json` 是"进入页"的主题抽象层，见 §3.8。）

### 1.4 `config\` 与 `debug\`

| 绝对路径 | 大小 | 说明 |
|---|---|---|
| `E:\AI-Agent\MAA-v6.20.1-win-x64\config\gui.json` | 0.09 KB | GUI 配置：`{"Configurations":{"Default":{}},"Current":"Default","Global":{}}` |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\config\gui.new.json` | 38.55 KB | GUI 任务队列配置；**无任何 `retry` 键**（`"retry"` 命中 0 次） |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\config\copilot\` | — | 抄作业配置 |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\debug\asst.log` | **28,915,015 B（27.58 MB）** | **146,033 行**；LastWriteTime 2026-11-05 22:59:21 |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\debug\gui.log` | 0.62 MB | GUI 日志 |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\debug\pending-update-applier.log` | 0.36 MB | 自更新日志 |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\debug\drops\`、`infrast\`、`interface\`、`oper\`、`roguelike\` | — | 调试截图目录（本次未逐张审计） |

asst.log 级别分布（按 `[TRC]/[INF]/[WRN]/[ERR]` 统计全文件）：TRC 105,416、INF 33,775、WRN 5,601、ERR 175。

---

## 2. tasks.json 结构与字段统计

### 2.1 顶层结构

- 绝对路径：`E:\AI-Agent\MAA-v6.20.1-win-x64\resource\tasks\tasks.json`
- 顶层类型：`dict`（object）
- 键数量：**1113**；所有值的类型均为 `dict`（`Counter({dict: 1113})`）——即"节点名 → 节点字典"，**没有** `tasks`/`nodes` 之类的包装层，也没有顶层全局配置段。
- 前 10 个键（文件顺序）：`Block`, `SlowlySwipeToTheLeft`, `SlowlySwipeToTheRight`, `SlowlySwipeToTheUp`, `SlowlySwipeToTheDown`, `SwipeToTheLeft`, `SwipeToTheRight`, `SwipeToTheUp`, `SwipeToTheDown`, `StageTheme`
- 节点名可含 `@`（如 `OperProgress@EliteUpMaterialMissing`、`MiniGame@MaterialSynthesis@Workshop`、`GreenTicket@Store@ClickItem`），这些**真实存在于键集合**中（已用 `"OperProgress@EliteUpMaterialMissing" in d` 验证为 True）。

### 2.2 字段统计表（tasks.json 1113 节点）

说明：`含义/证据` 列优先引用 **JSON 内嵌 `*_Doc` 原文**（【直接】），其次引用 **日志原文**（【直接】），再次为用法推断【间接】。

| 字段 | tasks.json 出现次数 | 全部 89 个 json 出现次数 | 含义 / 证据 |
|---|---:|---:|---|
| `roi` | **643** | 1595 | 识别区域（像素矩形 `[x,y,w,h]`）。【直接】日志 L131871：`match_templ \| SwitchTheme@ToggleSettingsMenu.png [opencv] score: 0.722513 rect: [ 286, 387, 29, 24 ] roi: [ 227, 327, 159, 152 ]`——`roi` 即该次匹配的搜索窗，`rect` 为窗内命中矩形。极坐标基准为 1280×720（如 L131862 `rect: [1196,48,39,41]`）。 |
| `next` | **504** | 2171 | 命中后把候选集替换为该列表（字符串数组）。【直接】`next_Doc`（节点 `MainThemes`）："用于标记一个任务链的所有入口，一般是 #back 或者 XXXBegin#next"。 |
| `action` | **406** | — | 命中后执行的动作。【直接】`MaaCore.dll` 字符串表 0x4EF780/0x4EF790/0x4EF7A0：`donothing` / `clickself` / `clickrect`；日志 L131855 `"action":"ClickRect","algorithm":"OcrDetect"`、L131864 `"action":"ClickSelf","algorithm":"MatchTemplate"`。 |
| `template` | **369** | — | 模板文件名（字符串或数组，数组=多模板择一）。【直接】`"Template count and templThreshold count not match in task"`（dll 0x4EFCC0）+ 日志 `match_templ \| <文件名>`。含 `@` 的模板名 42 处，如 `SwitchTheme@ToggleSettingsMenu.png`。 |
| `algorithm` | **339** | 1246 | 识别算法枚举。【直接】日志 `PipelineAnalyzer::analyze \| MatchTemplate StartAtHome`（L1470）、`OcrDetect Fight@FightMissionFailed [...]`（L1667）；`MatchTemplate`/`OcrDetect`/`JustReturn`/`FeatureMatch` 四个取值（tasks.json 内分布 195/130/10/4）；dll 有 `"Unknown algorithm in task"`。 |
| `baseTask` | **289** | 1022 | 继承基任务名。【直接】dll 0x4EF930 `baseTask`；【间接·有内嵌 doc】`"Doc": "base_task"` 出现在 14 个节点（如 `Block`、`LevelOfDifficulty`、`Episode0`…）；`"Doc":"使用本任务时带上 #next"`（`MainThemes`）。 |
| `postDelay` | **227** | 601 | 动作后等待（毫秒）。【直接】`postDelay_Doc` 多处，如 "理智不足时弹出吃药界面约需两秒…"、"点开通知面板时基建布局有缩放动画，动画期间点击无效…"。 |
| `text` | **150** | — | OCR 目标文本数组。【直接】节点 `FightMissionFailed` 的 `text:["任务失败"]` + 日志 L1667 `OcrDetect ... [{ text: 任务失败, rect: [ 137, 319, 269, 58 ], score: 0.997676 }]`。 |
| `doc` / `Doc` / `*_Doc` | 138 / 105 / 若干 | — | 人写注释字段（不参与执行）。含官方口径的字段说明（`maxTimesDoc`、`next_Doc`、`preDelay_Doc` 等）。 |
| `templThreshold` | **118** | 283 | 模板匹配阈值（0~1 浮点）。dll `Invalid templThreshold type in task`、`Template count and templThreshold count not match in task`、`Template or templThreshold is empty in task`；日志同节点两个模板同 ROI 分别打出 0.722513 / 0.989961（L131871/L131872），最终采用高分模板——"低分模板是未过阈值还是被高分覆盖"未验证。 |
| `specificRect` | 114 | — | 滑动/点击的起点矩形。【直接】`specificRect_Doc`: "滑动起点"。 |
| `maxTimes` | **82** | 137 | 单节点执行次数上限。【直接】`maxTimesDoc`（节点 `FightMissionFailed`）："这是失败次数的限制，超过此限制会停止任务"；日志 `exec times exceeded the limit ... "max_times":10 ... "what":"ExceededLimit"`（L1872）。 |
| `rectMove` | 81 | — | 滑动终点矩形。【直接】`rectMove_Doc`: "滑动终点"。 |
| `maskRange` | 52 | — | 模板匹配前掩膜灰度区间（dll 报错串要求 "should be array<int, 2>"）。dll 0x4EFDD0 `maskRange`、`Invalid mask_range type in task`、`Invalid mask_range in task`。 |
| `exceededNext` | **50** | 106 | `maxTimes` 超限后的候选集。【直接】日志 `"what":"ExceededLimit"` 前后上下文（L1548/L1872）；dll 0x4EFA20 `exceededNext`。 |
| `specialParams` | 47 | — | 算法/动作附加参数的整型数组（语义随算法而异）。【直接】`specialParams_Doc` 多处："滑动 duration / 额外滑动？ / slope in…"、"这个任务中作为数色个数阈值"、"亮度阈值；点的数量"。 |
| `preDelay` | **44** | 114 | 动作前等待（毫秒）。【直接】`preDelay_Doc`: "提前多少毫秒再次识别，单位毫秒"。 |
| `sub` | **40** | 261 | 子任务名数组。【直接】日志 L131877 候选集变为 `["Infrast-Entry"]`（= `Infrast.sub`）、L131947/132012 子任务重试与失败上报（详见 §5.4）。 |
| `colorScales` | 35 | — | HSV/RGB 色区间列表。dll 有 `Deprecated GrayRange color_scales in task`（灰度范围写法已废弃）、`Invalid color_scales type in task`，并要求 "should be list<pair<int, int>>"。 |
| `method` | 31 | — | 模板匹配方法。【直接】dll `Invalid method in task`、`Template count and method count not match in task`；同表枚举 `ccoeff`/`rgbcount`/`hsvcount`/`SIFT`/`SURF`/`ORB`/`BRISK`/`KAZE`/`AKAZE`。 |
| `reduceOtherTimes` | **28** | 73 | 命中时扣减"其它节点"的执行计数。【间接】dll 0x4EFA40 `reduceOtherTimes` + `->reduceOtherTimes`（TaskData 生成日志串）；无内嵌 Doc / 无日志直接证据。 |
| `isAscii` | 26 | — | OCR 仅识别 ASCII。字段名见 dll 0x4EFF98。 |
| `cache` | **19** | 23 | 节点级缓存标记。【间接】dll 0x…`cache` 字符串存在；无内嵌 Doc / 无日志证据，作用域 UNKNOWN。 |
| `ocrReplace` | 16 | — | OCR 结果文本替换表。dll `ocrReplace`、`replaceFull`。 |
| `fullMatch` | 14 | — | OCR 全匹配（非子串）。字段名见 dll 0x4EFF88。 |
| `onErrorNext` | **14** | 80 | 候选集重试耗尽后的错误分支候选集。【直接】日志 L131947——`Infrast-Entry.next=["InfrastDefault"]` 重试失败后，`to_be_recognized` 变为 `["Infrast-Entry@SwitchTheme@ToggleSettingsMenu"]`，正是其 `onErrorNext` 唯一元素（`resource\tasks\UiTheme\Infrast.json`）。 |
| `recognition` | **0** | **0** | **本机版本不存在该字段**（全 89 个 json 计数 0）。见 §0-2。 |
| `times` | **0** | **0** | 全 89 个 json 均为 0；疑为历史废弃字段，UNKNOWN。 |
| `subErrorIgnored` | **0** | **1** | 本机仅在 `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\tasks\Roguelike\JieGarden.json` 的 `JieGarden@Roguelike@StageCombatOpsStartActionThenLeave` 显式出现 `"subErrorIgnored": true`；默认行为（缺省=false）由日志 `ERR Sub error and not ignored Infrast-Entry`（L132012）反证。 |

前 8 名（tasks.json 视角）：**1) `roi` 643 · 2) `next` 504 · 3) `action` 406 · 4) `template` 369 · 5) `algorithm` 339 · 6) `baseTask` 289 · 7) `postDelay` 227 · 8) `text` 150**。

### 2.3 节点名/路由里的特殊语法（本机实际用法）

| 语法 | 本机实际出现 | 证据 |
|---|---|---|
| `A@B` 节点名 | 大量（如 `OperProgress@EliteUpMaterialMissing`、`00@EnterEpisodeNew`、`MiniGame@MaterialSynthesis@Workshop`） | 这些字符串**确实是 tasks.json 的键**（已验证）。【直接】`tasks.json` 节点 `FightBegin` 的 `Docs` 原文："Fight@前缀保证各种任务的Main可以自动寻到Fight"。【间接】`MaaCore.dll` 有 `prefix`、`has no prefix`、`has prefix`、`Base task ... of task` 等报错串，暗示 `@` 与"前缀/基任务"相关。 |
| `#self` | 43 处（均在 `next`） | `Block.next:["#self"]`；dll 有 `is not name or self`（0x4F0220）。 |
| `#next` | 15 处（均在 `next`） | `SlowlySwipeToTheLeft.next:["#next"]`；【直接】`next_Doc`："…一般是 #back 或者 XXXBegin#next"。 |
| `#back` | 7 处（均在 `next`） | `MainThemes.next:["#back"]`，`MainThemes.next_Doc` 原文见上；日志 L1683 显示 `MainThemes#next` 最终被替换成链根名 `Fight`（§5.3）。 |
| `XXX#next` | 多处（如 `StartUpThemes#next`、`CloseAnnos#next`、`PRTS#next`） | §5.3 用日志逐项复算证明是**内联该节点的 next 列表**。 |
| `(A@B)@C#next` 括号形式 | 2 处（`FightBegin.next` 的 `(Fight@GoLastBattle)@QuickSwitch@ToTerminal#next`、`InfrastBegin.next` 的 `(Infrast@MainThemes)@QuickSwitch@ToInfrast#next`） | dll 有 `decode_parens`、`decode_parens: expected ')'`、`decode_parens: unexpected symbol`、`decode_vtasks: failed while`、`expect name or sharp type` 等解析器报错串 → `#` 被称为 "sharp type"，括号是独立语法元素。具体括号语义 **UNKNOWN**。 |
| `#none` | tasks.json 未出现；仅见 dll 字符串 0x4EF93C `#none` | 语义 UNKNOWN。 |

---

## 3. 代表性节点原文（逐字，来自当前磁盘 tasks.json / UiTheme json）

> 以下 JSON 由 `json.dumps(..., ensure_ascii=False, indent=2)` 从原文件直接序列化输出，未改动键值；标注了原序列化长度；超 800 字符的节点已截断并注明。

### 3.1 OCR 识别 + 路由 + 限次 + 错误分支（节点 `FightMissionFailed`，tasks.json）

```json
{
  "algorithm": "OcrDetect",
  "text": [
    "任务失败"
  ],
  "preDelay": 5000,
  "action": "ClickSelf",
  "roi": [
    36,
    226,
    482,
    269
  ],
  "next": [
    "EndOfAction",
    "OfflineConfirm",
    "StartUpThemes#next",
    "StartButton1"
  ],
  "maxTimes": 3,
  "maxTimesDoc": "这是失败次数的限制，超过此限制会停止任务",
  "exceededNext": [
    "FightMissionFailedAndStop"
  ],
  "onErrorNext": [
    "ClickCornerAfterPRTS"
  ]
}
```

一个节点同时给出：OCR 目标文本、识别 ROI、前延时 5 s、点击自己、4 个后继候选、失败次数上限 3、超限分支、错误分支——是"声明式回合"最完整的样本。

### 3.2 OCR + `text:[]`（空文本=只按 ROI/其它算法判定）+ `#self`/`#back`（节点 `ClickChapter`）

```json
{
  "algorithm": "OcrDetect",
  "action": "ClickSelf",
  "text": [],
  "roi": [
    142,
    43,
    250,
    150
  ],
  "postDelay": 1000,
  "next": [
    "#back",
    "#self",
    "Stop"
  ]
}
```

`#self` 在原地重试、`#back` 回链根、`Stop` 是内置终止名（`Stop` 在 tasks.json `next`/`exceededNext` 中大量出现）。

### 3.3 模板匹配 + 阈值 + 掩膜 + 错误分支（节点 `SignInEventEnterByIcon`，tasks.json）

```json
{
  "doc": "OCR 未命中时（名称过长/截断/缺 override）改用签到日历勾选 icon 兜底，仅亮态、图案跨服通用",
  "algorithm": "MatchTemplate",
  "template": "SignInEventEntryIcon.png",
  "maskRange": [
    220,
    255
  ],
  "templThreshold": 0.6,
  "action": "ClickSelf",
  "roi": [
    5,
    21,
    203,
    258
  ],
  "postDelay": 1500,
  "next": [
    "SpecialAccessActivitiesReturn",
    "SignInEventInPopup"
  ],
  "onErrorNext": [
    "Stop"
  ]
}
```

### 3.4 纯继承 + 多模板 + 超限分支（节点 `StageQueue`，tasks.json）

```json
{
  "baseTask": "Fight",
  "template": [
    "SwitchTheme@ToggleSettingsMenu.png",
    "SwitchTheme@ToggleSettingsMenu-v2.png"
  ],
  "exceededNext": [
    "Stop"
  ],
  "next": [
    "StageQueue@GoLastBattle",
    "StageQueue"
  ]
}
```

`baseTask:"Fight"` + 只覆写 3 个字段 → 其余字段从 `Fight` 继承；`next` 里包含自身名（自环）。

### 3.5 `baseTask` + `sub`（节点 `Episode0`，tasks.json）

```json
{
  "baseTask": "00@EpisodeNew",
  "sub": [
    "ToChapterNew@StageTheme"
  ]
}
```

`00@EpisodeNew` **不是** tasks.json 的键（已验证 `"00@EpisodeNew" in d → False`），但 `00@EnterEpisodeNew` 是键、`EpisodeNew` 是键 → 【间接】指向"A@B 前缀生成"机制。

### 3.6 `#back` + 官方语法书面定义（节点 `MainThemes`，tasks.json）

```json
{
  "Doc": "使用本任务时带上 #next",
  "algorithm": "JustReturn",
  "next_Doc": "用于标记一个任务链的所有入口，一般是 #back 或者 XXXBegin#next",
  "next": [
    "#back"
  ]
}
```

这是安装包内**唯一**一处对 `#next`/`#back` 的书面说明（以节点内嵌 `_Doc` 形式存在，而非独立文档）。

### 3.7 双延时 + 模板阈值（节点 `AnnihilationReturn`，tasks.json）

```json
{
  "Doc": "从剿灭关卡界面退回到含有切换按钮的界面",
  "template": "Return.png",
  "templThreshold": 0.7,
  "action": "ClickSelf",
  "preDelay": 1000,
  "postDelay": 500,
  "roi": [
    0,
    0,
    180,
    80
  ],
  "next": [
    "AnnihilationSwitchButton"
  ]
}
```

### 3.8 主题抽象的"进入页"子任务（跨文件引用，`resource\tasks\UiTheme\Infrast.json`）

`resource\tasks\tasks.json` 的父节点 `Infrast`：

```json
{
  "action": "DoNothing",
  "template": [
    "SwitchTheme@ToggleSettingsMenu.png",
    "SwitchTheme@ToggleSettingsMenu-v2.png"
  ],
  "roi": [
    227,
    327,
    159,
    152
  ],
  "sub": [
    "Infrast-Entry"
  ],
  "next": [
    "InfrastEnteredFlag",
    "Infrast@InfrastLoading",
    "Infrast@CloseAnnos#next",
    "Infrast@OfflineConfirm"
  ]
}
```

`resource\tasks\UiTheme\Infrast.json` 中被 `sub` 引用的节点（该文件仅 2 个节点）：

```json
{
  "Infrast-Entry": {
    "algorithm": "JustReturn",
    "action": "DoNothing",
    "crop_doc": {
      "roi": [
        935,
        570,
        85,
        75
      ],
      "mask": []
    },
    "next": [
      "InfrastDefault"
    ],
    "onErrorNext": [
      "Infrast-Entry@SwitchTheme@ToggleSettingsMenu"
    ]
  },
  "InfrastDefault": {
    "action": "ClickSelf",
    "maskRange": [
      1,
      255
    ],
    "roi": [
      930,
      540,
      230,
      180
    ],
    "template": [
      "Default/EnterInfrast.png",
      "Default/EnterInfrast-90.png"
    ],
    "postDelay": 5000,
    "next": [
      "#self",
      "Stop"
    ]
  }
}
```

要点：**`sub` 可以引用另一个 json 文件里的节点**（`Infrast-Entry` 只在 `UiTheme\Infrast.json` 定义，不在 tasks.json）→ 节点命名空间是**跨文件全局**的；`onErrorNext` 指向的 `Infrast-Entry@SwitchTheme@ToggleSettingsMenu` 在**所有** json 中都找不到定义（已用递归 JSON 扫描验证），却在日志中被实际使用（L131947）→ 属动态生成节点（§7-5）。`crop_doc` 字段不在 dll 字段名字符串表中，语义 UNKNOWN。

---

## 4. 全局配置（resource\config.json）

绝对路径：`E:\AI-Agent\MAA-v6.20.1-win-x64\resource\config.json`（10,155 B）
顶层键：`version` / `options`（30 个键，其中一半是 `*_Doc` 说明）/ `packageName` / `connection`

### 4.1 与识别/截图/延时相关的键值（逐字）

| 键 | 值 | 内嵌 `_Doc` 原文 |
|---|---|---|
| `taskDelay` | `500` | "识别的延迟：越快识别频率越快，但会增加CPU消耗。单位毫秒，默认500" |
| `SSSFightScreencapInterval` | `16` | "保全战斗截图最小间隔" |
| `RoguelikeFightScreencapInterval` | `100` | "肉鸽战斗截图最小间隔" |
| `CopilotFightScreencapInterval` | `16` | "抄作业战斗截图最小间隔" |
| `battleStartTimeoutSeconds` | `60` | "战斗开始的最大等待时间，单位秒，范围10~300，默认60" |
| `controlDelayRange` | `[0, 0]` | "点击随机延时：每次点击操作会进行随机延时，降低封号风险…格式为 [ 最小延时, 最大延时 ]，单位为毫秒…默认0~0" |
| `minitouchSwipeDefaultDuration` | `200` | （无 Doc） |
| `minitouchSwipeExtraEndDelay` | `150` | （无 Doc） |
| `swipeWithPauseRequiredDistance` | `20` | "暂停下干员滑动多远距离后开始按暂停" |
| `adbExtraSwipeDist` / `adbExtraSwipeDuration` | `100` / `500` | "额外的滑动距离：adb有bug，同样的参数，偶尔会划得非常远。额外做一个短程滑动，把之前的停下来" / "…若小于0，则关闭额外滑动功能" |
| `adbSwipeDurationMultiplier` / `adbSwipeXDistanceMultiplier` | `10.0` / `0.8` | "adb 滑动延迟倍数" / "adb 滑动 X 距离倍数" |
| `debug` | `{"cleanFilesFreq": 5, "maxDebugFileNum": 10}` | （无 Doc：调试文件保留策略） |

### 4.2 值得注意的三点

1. **`taskDelay=500` 在日志中被实测印证**：最新会话中 `Infrast-Entry` 相邻两次重试的时间差约 **510~514 ms**（L131883 `22:20:09.201` → L131886 `09.714` → L131889 `10.227`；L131905 `12.796` → L131911 `13.822` 等），与 500 ms 配置 + 识别耗时吻合。
2. **config.json 里没有 OCR 阈值 / 模板阈值 / 截图缩放的全局项**：`ocr_config.json` 只有 `{"equivalence_classes": []}`；模板阈值一律是**节点级** `templThreshold`（118 处）。→ "全局 OCR/模板参数"在本机版本 = **不存在**（UNKNOWN 是否有其它入口）。
3. `connection` 段是设备 IO 的命令模板（`[Adb]`、`[AdbSerial]`、`[DisplayId]`、`screencapRawByNC`、`click`、`swipe`…），说明 MAA 把"截图/注入方式"作为**全局适配层**而非 pipeline 字段——与 DFAuto 把 fastio 截图+注入放在代码层同理。

---

## 5. asst.log 真实运行证据（行号 + 原文片段）

绝对路径：`E:\AI-Agent\MAA-v6.20.1-win-x64\debug\asst.log`（28,915,015 B / 146,033 行）
日志行格式：`[YYYY-MM-DD HH:MM:SS.mmm][LEVEL][Px进程][Tx线程] 内容`

### 5.1 加载期（证明 tasks 目录被整体解析 + 懒解析）

| 行号 | 原文片段 | 时段/版本 |
|---|---|---|
| L3 | `Version v6.20.1` | 2026-10-28，v6.20.1 |
| L5 | `User Dir C:\Users\DELL\Downloads\MAA-v6.20.1-win-x64\` | 同上（旧安装位置） |
| L46 | `TaskData::load \| enter` | 同上 |
| L47 | `asst::TaskData::parse \| enter` | 同上 |
| L48 | `asst::TaskData::lazy_parse \| enter` | 同上 |
| L49 | `asst::TaskData::lazy_parse \| leave, 11 ms` | 同上 |
| L50 | `asst::TaskData::parse \| leave, 128 ms` | 同上 |
| L51 | `TaskData::load \| leave, 235 ms` | 同上 |
| L53 | `load resource\template` | 同上 |
| L130993 | `Version v6.21.3` | 2026-11-05，**v6.21.3（当前磁盘版本）** |
| L130995 | `User Dir E:\AI-Agent\MAA-v6.20.1-win-x64\` | 同上（= 本次审计的安装目录） |

> `lazy_parse`（11 ms）远小于 `parse`（128 ms）→ 说明部分解析被推迟；具体懒解析边界 UNKNOWN。

### 5.2 重试循环（cur_retry 递增 / retry_times 上限）【核心证据】

**样本 A（v6.21.3，当前目录，2026-11-05）——单候选连续重试，间隔≈513 ms：**

| 行号 | 原文片段（截断长 JSON） |
|---|---|
| L131882 | `{"class":"asst::ProcessTask","cur_task":"Infrast-Entry","details":{"cur_retry":0,"retry_times":20,"to_be_recognized":["InfrastDefault"]},"first":["Infrast-Entry"],"pre_task":"","subtask":"ProcessTask","taskchain":"Infrast","taskid":1}` |
| L131883 | `…"cur_task":"Infrast-Entry","details":{"cur_retry":1,"retry_times":20,"to_be_recognized":["InfrastDefault"]}…`（22:20:09.201） |
| L131886 | `…"cur_retry":2,"retry_times":20,"to_be_recognized":["InfrastDefault"]…`（22:20:09.714，+513 ms） |
| L131889 | `…"cur_retry":3…`（22:20:10.227，+513 ms） |
| L131905 | `…"cur_retry":8…`（22:20:12.796） |
| L131911 | `…"cur_retry":10…`（22:20:13.822） |
| L131917 | `…"cur_retry":12…`（22:20:14.848） |
| **L131942** | `…"cur_retry":20,"retry_times":20,"to_be_recognized":["InfrastDefault"]…`（22:20:18.950）——**恰好打满 20 次** |
| L131947 | 候选集切换：`{"cur_task":"Infrast-Entry","details":{"cur_retry":0,"retry_times":20,"to_be_recognized":["Infrast-Entry@SwitchTheme@ToggleSettingsMenu"]}…}`（22:20:19.964）——**切到 `onErrorNext` 且 `cur_retry` 归零** |
| L131948 | `…"cur_retry":1,"retry_times":20,"to_be_recognized":["Infrast-Entry@SwitchTheme@ToggleSettingsMenu"]…` |
| L131951/131954/131957/131960/131964/131967/131970 | `…"cur_retry":2/3/4/5/6/7/8…"to_be_recognized":["Infrast-Entry@SwitchTheme@ToggleSettingsMenu"]…`（每步 ≈510 ms） |
| **L132012** | **`[ERR] Sub error and not ignored Infrast-Entry`**（22:20:30.178） |

**样本 B（v6.20.1，2026-11-01）——同一节点从 cur_retry 0 递增到 4：**

| 行号 | 原文片段 |
|---|---|
| L81586 | `{"cur_task":"Phantom@Roguelike@Begin","details":{"cur_retry":0,"retry_times":20,"to_be_recognized":["Phantom@Roguelike@ChooseDifficulty","Phantom@Roguelike@StartExplore",…]}` |
| L81596 | `…"cur_retry":1,"retry_times":20,…`（13:44:26.323） |
| L81608 | `…"cur_retry":2,…`（13:44:28.255） |
| L81621 | `…"cur_retry":3,…`（13:44:30.133） |
| L81633 | `…"cur_retry":4,…`（13:44:32.029） |

**样本 C（v6.20.1，2026-10-28）——链路起点与候选集：**

| 行号 | 原文片段 |
|---|---|
| L1468 | `{"cur_task":"","details":{"cur_retry":0,"retry_times":50,"to_be_recognized":["StartAtHome","StartWithSanity","SwitchTheme@ToggleSettingsMenu","StartUpBegin"]},"first":[…] ,"taskchain":"StartUp","taskid":0}` |
| L1482 | `{"cur_task":"StartAtHome","details":{"cur_retry":0,"retry_times":50,"to_be_recognized":["Home","StartUpBegin"]},…}` |
| L1493 | `{"cur_task":"","details":{"cur_retry":0,"retry_times":5,"to_be_recognized":["LastOrCurBattleBegin"]},"taskchain":"Fight","taskid":2}` |

> 结论：`retry_times` 是**每次候选集识别预算**，`cur_retry` 逐次 +1；命中即换候选集并归零（L131882 与 L131947 都从 0 起）。同一 asst.log 中出现的 `retry_times` 取值及所属 taskchain（统计）：`Roguelike 20`(4239 行)、`Infrast 3`(2170)、`Infrast 20`(1031)、`StartUp 50`(707)、`Fight 20`(556)、`Mall 20`(273)、`Recruit 3`(223)、`Fight 5`(132)、`Infrast 0`(94)、`Mall 1`(64)… → **同一链路内也在变**，说明它由 C++ 插件按子任务设置（JSON 中无 `retryTimes` 字段，89 个 json 计数 0；GUI 配置也无 `retry` 键）→ 来源 UNKNOWN。

### 5.3 `#next` 内联展开 + `#back` 解析为链根（可逐项复算）【核心证据】

`tasks.json` 侧输入：
- `FightMissionFailed.next` = `["EndOfAction", "OfflineConfirm", "StartUpThemes#next", "StartButton1"]`
- `StartUpThemes.next` = `["BiliBiliNoMorePromptsNextTime","LeidianGoogleFrameworkConfirm","GameStart","StartToWakeUp","StartToWakeUpOCR","StartLoginBServer","StartUpConnectingFlag","MainThemes#next","CloseAnnos#next","OfflineConfirm","GameStartCheckResourceOCR","GameStartUpdateOCR"]`
- `MainThemes.next` = `["#back"]`
- `CloseAnnos.next` = `["CloseAnno","CloseAnnoTexas","CloseAnnoSpecialAccess","TodaysSupplies","NotDownloadVoice"]`

日志侧（**L1683**，2026-10-28 15:04:01.040，v6.20.1）：
`{"cur_task":"Fight@FightMissionFailed","details":{"cur_retry":1,"retry_times":20,"to_be_recognized":["Fight@EndOfAction","Fight@OfflineConfirm","Fight@BiliBiliNoMorePromptsNextTime","Fight@LeidianGoogleFrameworkConfirm","Fight@GameStart","Fight@StartToWakeUp","Fight@StartToWakeUpOCR","Fight@StartLoginBServer","Fight@StartUpConnectingFlag","Fight","Fight@CloseAnno","Fight@CloseAnnoTexas","Fight@CloseAnnoSpecialAccess","Fight@TodaysSupplies","Fight@NotDownloadVoice","Fight@GameStartCheckResourceOCR","Fight@GameStartUpdateOCR","Fight@StartButton1"]},"first":["FightBegin"],"pre_task":"Fight@PRTS1","subtask":"ProcessTask","taskchain":"Fight","taskid":2}`

逐项对应关系：
1. `EndOfAction`、`OfflineConfirm`、`StartButton1` 原样保留并加 `Fight@` 前缀；
2. `StartUpThemes#next` 被**就地内联**为 `StartUpThemes.next` 的 12 项（其中 `OfflineConfirm` 因已在前文出现而被去重）；
3. 嵌套的 `MainThemes#next` → `#back` → 解析为**当前任务链根名 `Fight`**（日志中该项就是裸 `Fight`，无前缀）；
4. 嵌套的 `CloseAnnos#next` 被内联为 `CloseAnno/CloseAnnoTexas/CloseAnnoSpecialAccess/TodaysSupplies/NotDownloadVoice` 5 项（与 `CloseAnnos.next` 逐字一致）；
5. 同级其余项按原顺序追加。

同模式第二例：**L1692**（15:04:01.876）同节点 `cur_retry:2`，候选列表与 L1683 完全相同 → 证明"未命中→重试"时只递增 `cur_retry`，候选集不变。

同一展开也可在最新会话看到：**L131841** `"to_be_recognized":["Infrast","InfrastNotification","InfrastEnteredFlag","InfrastBegin@InfrastLoading","Infrast@MainThemes@QuickSwitch@ToInfrast@Entry",…]`（该列表中带 `@Entry` 后缀的候选**疑似**源自 `InfrastBegin.next` 里 `(Infrast@MainThemes)@QuickSwitch@ToInfrast#next` 的展开；因涉及括号语法，**未逐项复算**，括号语义 UNKNOWN）。

### 5.4 `sub` / `onErrorNext` / 子任务失败传播（v6.21.3 完整链路）

| 行号 | 原文片段 | 说明 |
|---|---|---|
| L131836 | `{"cur_task":"","details":{"cur_retry":0,"retry_times":20,"to_be_recognized":["InfrastBegin"]},"first":["InfrastBegin"],…,"taskchain":"Infrast"}` | 链路起点，候选仅 `InfrastBegin` |
| L131837 | `SubTaskStart … {"action":"DoNothing","algorithm":"JustReturn","exec_times":1,"max_times":2147483647,"result":{},"task":"InfrastBegin"}` | `JustReturn` 无需识别直接"成功" |
| L131841 | `{"cur_task":"InfrastBegin",…"to_be_recognized":["Infrast","InfrastNotification","InfrastEnteredFlag","InfrastBegin@InfrastLoading",…]}` | 候选集 = 上一节点 next |
| L131842 | `match_templ \| InfrastOverview.png [opencv] score: 0.806426 rect: [ 119, 100, 71, 22 ] roi: [ 0, 100, 300, 150 ]` | `roi` 作搜索窗的直接证据 |
| L131855 | `SubTaskStart … {"action":"ClickRect","algorithm":"OcrDetect","exec_times":1,…,"result":{"rect":[592,141,96,27],"score":0.971759,"text":"今日配给"},"task":"TodaysSupplies"}` | OCR 命中→ClickRect |
| L131862 | `match_templ \| CloseAnno.png [opencv] score: 0.982203 rect: [ 1196, 48, 39, 41 ] roi: [ 1100, 0, 180, 200 ]` | 另一节点模板命中 |
| L131871 | `match_templ \| SwitchTheme@ToggleSettingsMenu.png [opencv] score: 0.722513 rect: [ 286, 387, 29, 24 ] roi: [ 227, 327, 159, 152 ]` | 同节点第 1 个模板：分数较低（该节点未写 `templThreshold`，故默认阈值 UNKNOWN） |
| L131872 | `match_templ \| SwitchTheme@ToggleSettingsMenu-v2.png [opencv] score: 0.989961 rect: [ 289, 388, 22, 22 ] roi: [ 227, 327, 159, 152 ]` | 同节点第 2 个模板：**分数高**（最终采用） |
| L131874 | `SubTaskStart … {"action":"DoNothing","algorithm":"MatchTemplate","exec_times":1,…,"result":{"rect":[289,388,22,22],"score":0.989961,"template":"SwitchTheme@ToggleSettingsMenu-v2.png"},"task":"In…` | 记录最终命中的模板名 |
| L131877 | `{"cur_task":"","details":{"cur_retry":0,"retry_times":20,"to_be_recognized":["Infrast-Entry"]},"first":["Infrast-Entry"],…}` | **候选集被替换为父节点的 `sub` 列表** |
| L131882→L131942 | `cur_task:"Infrast-Entry"`、候选 `["InfrastDefault"]`、`cur_retry` 0→**20**（= `retry_times`）、`retry_times:20` | 子任务内候选识别失败并重试到打满预算 |
| L131947→L132007 | 候选变为 `["Infrast-Entry@SwitchTheme@ToggleSettingsMenu"]`（= `Infrast-Entry.onErrorNext`），`cur_retry` 再次 0→**20**（L132007 `22:20:29.668`） | **重试耗尽 → 切 onErrorNext 分支，再次打满 → 失败** |
| **L132012** | **`[ERR] Sub error and not ignored Infrast-Entry`** | 子任务两条分支都失败 → 错误上报给父节点（默认不忽略） |

同型第二例：**L132080** `[ERR] Sub error and not ignored Recruit-Entry`（`Recruit.sub=["Recruit-Entry"]`）。

### 5.5 `maxTimes` 超限 → `exceededNext`（v6.20.1 时段）

| 行号 | 原文片段 | 说明 |
|---|---|---|
| L1548 | `exec times exceeded the limit {"class":"asst::ProcessTask","details":{"exec_times":0,"max_times":0,"task":"Fight@StartButton1"}…,"what":"ExceededLimit"}` | 超限事件，带 `exec_times`/`max_times`/`task` |
| L1549 | `Assistant::append_callback \| SubTaskExtraInfo … {"details":{"exec_times":0,"max_times":0,"task":"StartButton1"}…,"what":"ExceededLimit"}` | 同一事件推送到 GUI 回调 |
| L1872 | `exec times exceeded the limit {"details":{"exec_times":10,"max_times":10,"task":"Fight@ClickCorner"}…,"what":"ExceededLimit"}` | 10/10 触顶 |

对应 `tasks.json`：`FightMissionFailed` 有 `maxTimes:3` + `maxTimesDoc:"这是失败次数的限制，超过此限制会停止任务"` + `exceededNext:["FightMissionFailedAndStop"]`；`maxTimes` 在 tasks.json 共 82 处，`exceededNext` 共 50 处。

### 5.6 识别失败被"降级容忍"、名字解析失败

| 行号 | 原文片段 | 说明 |
|---|---|---|
| L1667 | `asst::PipelineAnalyzer::analyze \| OcrDetect Fight@FightMissionFailed [{ text: 任务失败, rect: [ 137, 319, 269, 58 ], score: 0.997676 }]` | OCR 命中的完整分析记录（text/rect/score） |
| L1733 | `asst::StageDropsImageAnalyzer::analyze_times Times not found` | 业务级"某字段没识别到"，不致命 |
| L2017 | `[WRN] infrastructure level recognition failed, using maximum level facility Mfg recognized level 0 fallback level 3 facility rect [ 273, 291, 8, 62 ]` | 识别失败→**降级使用兜底值**（引擎外的业务插件策略） |
| L1382 | `[ERR] Task FightSeries-OldMethodFlag not found` | 路由引用了不存在的任务名 → 报错但进程继续（后续 L7539/L52908/L53645 重复出现） |
| L7091 | `[ERR] TaskData load failed, path: E:\MAA-v6.20.1-win-x64\resource\tasks , templ dir: E:\MAA-v6.20.1-win-x64\resource\template` | 另一次运行（旧目录 `E:\MAA-v6.20.1-win-x64`）资源加载失败记录 |
| L2088 / L2096 | `asst::InfrastAbstractTask::enter_facility \| enter` / `… \| leave, 2191 ms` | 业务插件把 pipeline 当子过程调用（enter/leave 成对，可测耗时） |

### 5.7 关于 "timeout" 的核查结论

在 146,033 行中检索 `timeout|timed out`（不区分大小写），命中行**全部**是节点名 `DialogTimeout`（如 L14838 的 `Phantom@Roguelike@DialogTimeout`）或 `battleStartTimeoutSeconds` 配置项，**未发现任何"识别超时"日志**；tasks.json 中也没有 `timeout` 字段（计数 0）→ 超时语义在本机版本 **UNKNOWN**。

---

## 6. 与 DFAuto 的映射

DFAuto 侧证据文件：
- `D:\DELL\Documents\DFAuto\data\ui_network.json`（30,926 B；顶层 `version`/`generated_at`/`coords`/`anchor`/`lobby_plus`/`recovery`/`domains`/`nodes`/`bullet_catalog`/`edges`）
  - `nodes`：**22 个节点**（dict），字段出现次数：`layer` 22、`signature` 22、`min_hits` 22、`note` 22、`negative` 10、`priority` 9、`anchors` 2、`domain` 1、`grid` 1、`grid_scan` 1、`require` 1、`batch_sell` 1
  - `edges`：**43 条**，每条形如 `{"from","to","steps":[{"type":"click","nx","ny","wait"}],"nav_only"/"expect_any"/"note"/"require_text"/"from_any"}`
  - `coords` 原文："归一化 0~1（游戏客户区 960x540）；运行时按客户区换算像素；点击必须经提权代理 live_agent"
  - `recovery`：`escape_times:6` / `post_escape_wait:0.9` / `lobby_tokens` / `mode_page_tokens` / `mode_page_continue` / `specops3d_tokens` / `tab_to_lobby:true`
- `D:\DELL\Documents\DFAuto\src\dfauto\uinav.py`
  - `locate()` L102–125：对**全部** 22 节点打分（`hits = signature 命中数`，门槛 `min_hits`；`require` 全命中前置；`negative` 任一命中即排除；按 `(hits, priority)` 取最大）
  - `_exec()` L133–152：动作 `click`/`double_click`/`key`/`wheel`/`click_text`/`anchor_click`，每步 `wait`
  - `_click_text()` L154–170：按 OCR 文本在 `region` 内查找并点击
  - `home()` L177–204：ESC×6 + 锚点 + TAB 的硬编码恢复
  - `bfs()` L207–226：按 `edges` 做最短路
  - `_require_ok()` L228–236 / `_run_edge()` L238–255：边前置校验 + 执行后 `locate()` 校验（`expect_any` 容错）
  - `goto()` L257–296：`max_attempts=3`，失败即 `home()` 重来

### 6.1 字段级映射表

| MAA（字段 → 本机证据） | DFAuto 现状 | 可借鉴点 | 不适用点 |
|---|---|---|---|
| `algorithm` + `template`/`text` + `templThreshold` + `roi`（节点单一识别器，ROI 限定搜索窗；§3.1/§5.4 L131871） | `nodes[*].signature`(OCR 文本 token 数组) + `min_hits` + `require` + `negative` + `priority`，`locate()` **对全表 22 节点逐节点做子串命中统计**（uinav.py L102–125），无 ROI 概念（整屏 OCR） | 给节点加 `roi`（归一化矩形），把整屏行列表先裁剪再匹配；MAA 用 ROI 把模板匹配限制在 `159×152` 小窗（L131871），成本与误命中都显著降低。DFAuto 已有 `coords` 归一化体系，落点一致 | MAA 是"单节点单识别器+阈值"；DFAuto 的 `require`/`negative`/`min_hits` 是**布尔组合投票**，表达力更强，不应退化成 MAA 的单识别器模型 |
| `action`（`DoNothing`/`ClickSelf`/`ClickRect`）+ `specificRect`/`rectMove`/`postDelay`/`preDelay`（dll 枚举 + `*_Doc` 原文） | `edges[*].steps[*].type`（click/double_click/key/wheel/click_text/anchor_click）+ `nx`/`ny`/`wait`（uinav.py L133–152） | 增加 `postDelay`（动作后固定等待，MAA 227 处，多用于"动画结束后再点下一步"）与 `preDelay`（MAA 44 处，`preDelay_Doc`："提前多少毫秒再次识别"）；DFAuto 只有执行后的 `wait`，且 `_run_edge` 里另有硬编码 `time.sleep(0.6)`/`time.sleep(1.5)`（L246/L251） | MAA 不归一化坐标（1280×720 像素硬编码，L131862 `rect:[1196,48,39,41]`）；DFAuto 面向多分辨率，**不可**照搬像素坐标 |
| `next`（命中后候选集替换，504 处）+ `onErrorNext`（14 处）+ `exceededNext`（50 处） | `bfs()` 图搜索 + `_run_edge()` 执行后 `locate()` 校验（L238–255）+ `goto()` 失败重试（L257–296） | ① 边级失败兜底：给 `edges[*]` 加 `on_error`/`fallback_node`，替代当前"失败→整条路径重来→home()"的粗粒度策略（L289–296）；② `#self`（原地重试）可映射为"重试当前边而非整条路径" | MAA 是"节点内候选集决策"（无显式图的全局最短路）；DFAuto 是"显式图 + BFS"。两者不是替代关系；DFAuto 的 `expect_any`/`from_any` 只解决"落点可能不同"，缺"失败走哪"的声明 |
| `retry_times`（日志 20/50/5/3/0/1/2，来源 UNKNOWN）+ `maxTimes`（82 处）+ `exceededNext` | `goto(max_attempts=3)`（L257）+ `home()` 恢复（L177–204） | 引入 **per-node 执行计数**（MAA `exec_times`/`max_times`，日志 L1872）与"超限后专用分支"，让"某步反复成功点击但状态不前进"能被识别并升级处理（DFAuto 当前只会整条重试 3 次后放弃） | MAA 的 `retry_times` 由 C++ 插件设置（JSON 无该字段），DFAuto 无此分层，直接搬数值无意义 |
| `sub`（40 处，可跨文件引用，如 `Infrast.sub=["Infrast-Entry"]`）+ `subErrorIgnored`（默认 false，日志 L132012 反证） | 无对应：`goto()` 是单层目标驱动；恢复逻辑写死在 `home()` | 把"进入某页"抽成可复用子任务（DFAuto 的 `goto(target)` 已近似），并显式声明"子任务失败是否可忽略" | DFAuto 无并发子任务/无插件层，`subErrorIgnored` 的"忽略"行为无场景 |
| `baseTask`（289 处）+ `A@B` 前缀节点（`Doc:"base_task"`、`FightBegin.Docs` 原文） | 无继承：22 节点每条重复写 `layer`/`min_hits`/`note` | 加 `defaults` 段或节点 `base` 字段（如统一 `min_hits`/`layer` 默认值）；对 22 节点收益小，**优先级低** | MAA 1113 节点才需要继承体系；DFAuto 规模小，过早抽象会降低可读性 |
| `cache`(19)/`reduceOtherTimes`(28)/`times`(0) | 无对应 | — | 这些是"多子任务共享执行计数"的机制（基建/肉鸽等并发子系统），DFAuto 单流程，**不适用** |
| `resource\tasks\UiTheme\*.json` 主题抽象（61 节点） | 无对应（DFAuto 面向单一游戏/单一 UI 版本） | 若将来要兼容多套 UI，可参考"主任务只声明 `sub`，主题差异放独立文件"的分层 | 当前无多主题需求，**不适用** |
| `resource\config.json`：`taskDelay:500`、`*ScreencapInterval`、`controlDelayRange`、`battleStartTimeoutSeconds` | `steps[*].wait` 逐步手写 + uinav 内硬编码 `sleep(0.6/1.5)`；无全局节流参数 | 抽出 DFAuto 全局配置：识别重试间隔（对应 `taskDelay`，日志实测 ≈513 ms/次）、点击随机延时（`controlDelayRange`，反检测用），避免魔法数字散落在 `uinav.py` | MAA 的 `*ScreencapInterval` 针对"战斗内高频截图"，DFAuto 无战斗内循环，**不适用** |

### 6.2 三条最高价值的迁移建议（按性价比排序）

1. **边级失败分支（`onErrorNext` 语义）**：DFAuto 的 `_run_edge()` 失败只返回 `False`，随后整条 BFS 路径作废并 `home()`（uinav.py L289–296）。MAA 的做法是"当前候选集失败 → 换另一组候选"，代价小且局部。可在 `edges[*]` 增加 `fallback`（一组备用 steps 或备用目标节点）。
2. **per-node 执行计数 + 超限分支（`maxTimes`/`exceededNext`）**：DFAuto 无法区分"页面没到"与"到了但状态不变"，两者都会走 `goto` 重试。MAA 用 `exec_times/max_times` 计数并在超限时切 `exceededNext`（日志 L1548/L1872）。
3. **节点级 `roi` 裁剪**：DFAuto 每次 `locate()` 都对整屏 OCR 行做 22 节点 × token 子串匹配；MAA 用 ROI 把匹配限制在局部窗口（`roi` 643 处）。对 960×540 的固定客户区，给每个节点加归一化 `roi` 可直接降低 OCR 文本流噪声与比较成本。

---

## 7. 未知事项（UNKNOWN，均为未亲自验证，不做推测性断言）

1. **官方字段文档缺失**：安装目录内**不存在** `docs\`、`README*`、`*.md`（`filelist.txt` 中 `.md`/`docs` 命中 0；根目录无 md 文件；`resource` 下递归无 `.md`），也**不存在** `interface.json`（全盘该目录递归搜索结果为 0）。因此 §2 的字段"含义"只能以 JSON 内嵌 `*_Doc`、`asst.log`、`MaaCore.dll` 字符串表为依据；**官方完整规范 = UNKNOWN**。
2. **`recognition` 与 `algorithm` 的版本关系 = UNKNOWN**：本机 89 个 json 中 `recognition` 计数 0、`algorithm` 1246；`MaaCore.dll` 字符串表含 `algorithm` 与 `"Unknown algorithm in task"`。是否曾用名 `recognition`、从哪个版本改名、是否仍接受 `recognition` 作为别名——均未验证（`MaaCore.dll` 中 ASCII `recognition` 出现 42 次，但上下文未确认是任务字段名，故不作为证据）。
3. **`retry_times` 数值来源 = UNKNOWN**：89 个任务 json 中 `retryTimes` 计数 0；`config\gui.new.json` 中 `retry` 字符串命中 0；但日志里同一链路内并存 20/50/5/3/0/1/2。推测由 C++ 各 Task 插件在构造 ProcessTask 时设置，**未在二进制中逐点证明**。
4. **`#self`/`#back`/`#next`/`#none` 的官方书面定义 = UNKNOWN**：仅有两类证据——① `tasks.json` 节点 `MainThemes` 的内嵌 `next_Doc`（"…一般是 #back 或者 XXXBegin#next"）；② `MaaCore.dll` 字符串表含 `#none`(0x4EF93C)、`expect name or sharp type, got`(0x4F02C0)、`decode_parens`/`decode_vtasks`/`task not found`(0x4F0250)。`#self`/`#back` 的字面串在 dll 中**未直接命中**（仅命中 `self` 作为 `clickself`/`is not name or self` 的子串），故其精确语义（`#back` 是否恒等于链根、`#self` 是否清空计数）只有日志侧的行为旁证。
5. **`A@B` 动态生成节点的完整规则 = UNKNOWN**：logs 使用了一个**在任何 json 中都未定义**的名字 `Infrast-Entry@SwitchTheme@ToggleSettingsMenu`（递归扫描 89 个 json 无此键），`MaaCore.dll` 有 `Unexcepted ToBeGenerate task:`、`is generated cyclically`、`has no base`、`has no prefix`、`Base task`、`prefix` 等报错串 → 存在"按前缀生成任务"机制，但生成时机、缓存/计数作用域、`@` 多重嵌套规则未验证。
6. **`sub` 的精确执行顺序 = UNKNOWN（部分）**：已证明 `sub` 会被引擎作为独立候选集运行（L131877）且失败会以 `Sub error and not ignored` 上报（L132012）；它是"父节点命中前"还是"命中后、next 前"执行、多元素 `sub` 是串行还是择一，未验证。
7. **`cache`(19)/`reduceOtherTimes`(28)/`times`(0)/`subErrorIgnored` 的语义 = UNKNOWN**：只有字段名与用法计数；`subErrorIgnored` 唯一显式 `true` 在 `Roguelike\JieGarden.json`；"忽略"具体行为（跳过？继续？）未验证。
8. **`crop_doc` 字段 = UNKNOWN**：仅见于 `resource\tasks\UiTheme\Infrast.json`（含 `roi`/`mask`），不在 `MaaCore.dll` 字段名字符串表中，无日志证据。
9. **`timeout` 语义 = UNKNOWN**：tasks.json 无 `timeout` 字段；日志中 `timeout` 命中全部是节点名 `DialogTimeout` 或配置项 `battleStartTimeoutSeconds`；未找到"识别超时"日志。
10. **版本一致性 = 部分 UNKNOWN**：目录名 v6.20.1、当前 MaaCore/日志为 v6.21.3；asst.log 跨 4 个版本（v6.20.1→v6.21.3）；**当前磁盘 `tasks.json` 究竟对应哪个 core 版本未验证**（证据：日志 L131836–L132012 引用的 `Infrast` / `Infrast-Entry` / `InfrastDefault` 与当前 `tasks.json` + `UiTheme\Infrast.json` 完全吻合，L1683 的 `#next` 展开与当前 `tasks.json` 的 `StartUpThemes/CloseAnnos/MainThemes` 逐项吻合 → 语义跨版本稳定，但不能证明所有字段行为一致）。
11. **`asst.log` 是否为当前目录实例的历史**：日志前 12 万行 `User Dir` 是 `C:\Users\DELL\Downloads\MAA-v6.20.1-win-x64\`（L5 等），仅末尾 v6.21.3 会话（L130995）是本次审计目录 `E:\AI-Agent\MAA-v6.20.1-win-x64\`；中段还出现过 `E:\MAA-v6.20.1-win-x64\`（L7091）。目录迁移历史 = 部分 UNKNOWN。
12. **DFAuto 侧未审计范围**：本次映射只基于 `data\ui_network.json` 与 `src\dfauto\uinav.py`；`flows.py`、`ocr.py`、`fastio.py`、`planner.py` 未读，故"DFAuto 现状"的结论**不覆盖**这些模块。`data\ui_network.json` 与 `dist\DFAuto\_internal\` 下可能存在的同名副本一致性未验证（当前 `dist` 列表中未见 `ui_network.json`，但也未穷举）。
13. **MAA 全局 OCR/模板阈值配置不存在**（`resource\config.json` 无 `ocr`/`threshold` 键；`ocr_config.json` 仅 `{"equivalence_classes": []}`）——但**是否存在隐藏在 `MAA.dll`/GUI 侧的阈值策略 = UNKNOWN**。

---

## 8. 证据文件绝对路径清单

| # | 绝对路径 | 大小 | 本次用途 |
|---|---|---|---|
| 1 | `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\tasks\tasks.json` | 239,612 B | §2 结构/字段统计、§3 节点原文 |
| 2 | `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\tasks\UiTheme\Infrast.json` | 1.25 KB | §3.8 `sub`/`onErrorNext`/`crop_doc` 原文 |
| 3 | `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\tasks\Roguelike\JieGarden.json` | 58.83 KB | 唯一 `subErrorIgnored:true` 样本 |
| 4 | `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\config.json` | 10,155 B | §4 全局参数与 `_Doc` 原文 |
| 5 | `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\ocr_config.json` | 34 B | §4.2 "无 OCR 全局阈值"的反证 |
| 6 | `E:\AI-Agent\MAA-v6.20.1-win-x64\debug\asst.log` | 28,915,015 B（146,033 行） | §5 全部运行证据（行号见正文） |
| 7 | `E:\AI-Agent\MAA-v6.20.1-win-x64\MaaCore.dll` | 6,418,432 B | §2.2/§2.3 字段名与报错字符串表（偏移见正文） |
| 8 | `E:\AI-Agent\MAA-v6.20.1-win-x64\filelist.txt` | 755,023 B | §7-1 "无官方文档"的反证 |
| 9 | `E:\AI-Agent\MAA-v6.20.1-win-x64\config\gui.new.json` | 38.55 KB | §7-3 "GUI 无 retry 键"的反证 |
| 10 | `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\global\`（目录） | — | §1.2 分服模板覆盖目录 |
| 11 | `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\template\`（目录，126 子目录 / 2886 图） | — | §1.2 模板图库规模 |
| 12 | `D:\DELL\Documents\DFAuto\data\ui_network.json` | 30,926 B | §6 DFAuto 节点/边模型 |
| 13 | `D:\DELL\Documents\DFAuto\src\dfauto\uinav.py` | 15.15 KB | §6 `locate/home/bfs/_run_edge/goto` 行号引用 |

---

### 附：本次审计未执行的操作（合规说明）

- 未修改 MAA 目录下任何文件（全程 `Get-ChildItem`/`Get-Item`/`Get-Content` + Python 只读 `open(..., "r"/"rb")`）。
- 未启动 MAA.exe、未连接设备、未触发任何 MAA 行为；所有日志证据均为既有 `debug\asst.log` 的历史记录。
- 除本文件外，未在仓库内写入任何文件（`docs\audit\` 目录此前已存在且为空）。
