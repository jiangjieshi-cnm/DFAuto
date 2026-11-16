# MAA（MaaAssistantArknights）架构拆解与 DFAuto 可借鉴点

> 目标读者：DFAuto（《三角洲行动》交易行自动买 / 造 / 卖，Python + 截图识别 + 点击坐标网络）的开发者。
> 本文只讨论**架构模式**，不搬运 MAA 的业务逻辑（基建排班、肉鸽、公招等与我们无关）。
> 结论先行，证据全部来自本机真实安装目录与官方协议文档，见文末「资料来源」。

---

## 0. 结论先行（TL;DR）

1. **MAA 的核心不是"一堆点击脚本"，而是一套声明式状态机**：`resource/tasks/*.json` 用「节点（任务名）→ 识别方式 + 识别区域 + 命中后动作 + next 候选列表」描述整个游戏流程，C++ 引擎（MaaCore）只做「截图 → 按 next 列表逐个识别 → 第一个命中者执行动作 → 跳到下个节点」的通用循环。流程改动 90% 发生在 JSON，而不是代码。
2. **性能靠"约束搜索空间"而不是"更快的算法"**：每个节点几乎都强制写 `roi`（1280×720 基准、自动缩放），模板匹配阈值 `templThreshold` 可调，固定不变的按钮可开 `cache`；日志实测 20960 次模板匹配**全部**带 ROI、OCR 单次平均 69ms（p90 108ms）。截图通道还会在启动时自动测速选最快的一条（实测 MuMu 直取 9ms vs adb gzip 342ms）。
3. **健壮性靠"每个节点都显式声明失败出口"**：`maxTimes` + `exceededNext`（点太多次没进展走哪里）、`onErrorNext`（出错走哪里）、`sub`/`subErrorIgnored`（子任务）、`reduceOtherTimes`（纠正计数），再加上任务链级的 PackageTask/插件与失败落盘截图。**失败不是异常，而是协议里的一等公民。**

对 DFAuto 来说，**最值得抄的是第 1、3 条所代表的"数据驱动 + 显式失败出口"**，而不是 ADB/模拟器那套控制器。

---

## 1. 调查范围与资料来源（先交代清楚什么是本地的、什么是在线的）

**本机确实找到了 MAA（不是源码仓库，是 v6.20.1 的 Windows x64 发行版安装目录）：**

- 桌面快捷方式：`C:\Users\DELL\Desktop\MAA - 快捷方式.lnk`
- 解析出的安装目录：`E:\AI-Agent\MAA-v6.20.1-win-x64\`（`MAA.exe` + `MaaCore.dll` + 完整 `resource/`）
- 版本旁证：`E:\AI-Agent\MAA-v6.20.1-win-x64\data\CHANGELOG.md` 首行 `## v6.21.4`（安装包为 6.20.1，CHANGELOG 随更新器更新）

**本地安装包的局限（必须说明，避免读者误以为读了源码）：**

- 发行版**不含** `docs/` 目录、**不含**源码（只有 DLL），也**不含**仓库根部的 `interface.json`（已全盘 `Get-ChildItem -Filter interface.json` 确认）。  
  因此 `interface.json` 的字段语义取自官方仓库同名文件（URL 见文末），pipeline 字段语义以本地 `tasks.json` 实际用法 + 官方《任务流程协议》文档互相印证。
- 但发行版**带了最有价值的部分**：89 个任务 JSON（含外服/平台覆盖补丁）、2886 张模板图、95 个任务链日志 `debug/asst.log`（28MB 真实运行轨迹）、用户配置文件 `config/gui.new.json`。这套组合足以反推架构。

**在线补充（仅两份，用于校准字段语义）：**

- MAA 官方《任务流程协议》 <https://docs.maa.plus/zh-cn/protocol/task-schema.html>
- MAA 官方《集成文档》（`AsstAppendTask` 任务参数） <https://docs.maa.plus/zh-cn/protocol/integration.html>
- 仓库根部 `interface.json`（v6 的"项目描述文件"） <https://raw.githubusercontent.com/MaaAssistantArknights/MaaAssistantArknights/dev/interface.json>

---

## 2. 本地 MAA 安装目录解剖

```
E:\AI-Agent\MAA-v6.20.1-win-x64\
├─ MAA.exe                     # WPF GUI（.NET 8，MAA.dll + externals/）
├─ MaaCore.dll                 # 自动化引擎本体（C++：识别/动作/任务链/控制器）
├─ MaaAdbControlUnit.dll       # 控制器实现：ADB
├─ MaaWin32ControlUnit.dll     # 控制器实现：Windows 原生（官方 PC 端 / 窗口截图与输入）
├─ opencv_world4_maa.dll       # 模板匹配/图像处理
├─ onnxruntime_maa.dll         # PaddleOCR 推理
├─ fastdeploy_ppocr_maa.dll
├─ adb\platform-tools\         # 内置 adb（不依赖用户环境）
├─ resource\                   # ← 灵魂：263.7 MB / 9565 个文件
│  ├─ tasks\tasks.json         # 主流程（1113 个任务节点，239 KB，单文件）
│  ├─ tasks\Stages\*.json      # 分关卡族补充节点（base.json + 各活动 SS）
│  ├─ tasks\Roguelike\*.json   # 肉鸽流程（按主题拆分）
│  ├─ tasks\hotfix\ocr_replace.json  # OCR 纠错热修（正则替换表）
│  ├─ tasks\platform_diff\PC|iOS\    # 平台差异补丁（只覆盖差异字段）
│  ├─ tasks\UiTheme\                # 主题适配（日/夜界面不同模板）
│  ├─ template\                     # 2886 张模板 PNG，按领域分 20 个子目录
│  ├─ Arknights-Tile-Pos\           # 关卡格子坐标（1280×720 网格），给战斗部署用
│  ├─ copilot\                      # 声明式"抄作业"战斗脚本（JSON）
│  ├─ roguelike\<Theme>\            # 声明式策略配置（招募优先级/商店/节点评分）
│  ├─ global\<YoStarJP|KR|EN|txwy>\ # 外服覆盖层（任务 JSON + 模板 + OCR 词表）
│  ├─ config.json                   # 控制器/连接/全局性能参数（options）
│  └─ PaddleOCR|PaddleCharOCR|onnx\ # OCR 模型
├─ config\
│  ├─ gui.new.json                # 用户配置：任务队列 TaskQueue（每任务一份参数对象）
│  └─ copilot\TL-*.json           # 用户导入的作业
└─ debug\                         # 运行取证：asst.log（28 MB）+ 按场景分目录的截图
   ├─ asst.log
   ├─ interface\*.png / infrast\enter_facility\*.png / drops\*.png …
```

**一句话总结分层**：`GUI 配置（用户意图）→ MaaCore 任务链（C++ 编排）→ tasks.json pipeline（声明式流程）→ 控制器（截图/点击通道）`。四层之间靠 JSON/日志解耦。

---

## 3. 任务流水线协议（Pipeline Protocol）——最核心的可借鉴物

### 3.1 三层执行结构（从日志可直接读出）

以 `debug/asst.log` 里一次 `Infrast`（基建）任务为例，三层非常清晰：

```text
[TaskChainStart]  {"taskchain":"Infrast","taskid":15}
  asst::InfrastAbstractTask::enter_facility …            ← 任务链（C++ 任务类）
  asst::PackageTask::run | run subtask 24 / 24           ← 任务链内的子任务序列
    asst::ProcessTask::run                               ← 子任务：跑 pipeline（JSON）
      {"cur_task":"","to_be_recognized":["InfrastBegin"]} ← 当前节点的候选识别列表
      match_templ | InfrastNotification.png score: 0.990189 rect:[1175,72,61,42] roi:[1100,0,180,300]
      asst::PipelineAnalyzer::analyze | MatchTemplate InfrastNotification
      Click with scaled coordinates (1210, 85) 1.25      ← 命中后执行 action
      {"cur_task":"InfrastNotification","to_be_recognized":["InfrastReward", …]} ← 跳转到新列表
  TaskChainCompleted
```

- **任务链（TaskChain）**：用户任务队列里的一项（`StartUp` / `Fight` / `Infrast` / `Recruit` / `Mall` / `Award` / `Roguelike` / `CloseDown`…），由 C++ 任务类实现，内部可以包含多个 pipeline 子任务 + 专用插件（如 `StageDropsTaskPlugin` 掉落识别、`InfrastAssistantChangeTask` 换班）。
- **PackageTask**：任务链内的"子任务列表"，顺序执行，可带插件。
- **ProcessTask + pipeline**：真正通用的部分。一个 ProcessTask 拿着一组"候选节点"，循环 `截图 → 逐节点识别 → 命中执行 action → 切到下一组候选`。

### 3.2 pipeline 节点字段总表（本机 JSON 实际使用 + 官方文档语义）

一个节点 = `resource/tasks/*.json` 顶层的一个键，值是字段字典。**只有 `algorithm`/`action`/`next` 三件事是骨架，其余都是给识别器/动作/重试用的参数。**

| 字段 | 作用 | 本机实际用法（证据） |
|---|---|---|
| `algorithm` | 识别算法，缺省 `MatchTemplate` | 出现 4 种：`MatchTemplate`(339) / `OcrDetect` / `JustReturn` / `FeatureMatch`；共 339 处显式声明 |
| `action` | 命中后动作，缺省 `DoNothing` | `ClickSelf` / `ClickRect` / `DoNothing` / `Stop` / `Swipe`（本地未用 `Input`，但协议有） |
| `next` | 下一步的**候选列表**，从前往后逐个识别，第一个命中者即跳转 | 504 处；支持 `#self` 自环、`@` 派生、表达式 |
| `sub` | 当前任务执行完后再顺序执行子任务（不推荐滥用） | 40 处，如 `Fight` 的 `"sub":["Terminal-Entry"]`、`Mall` 的 `"sub":["Mall-Entry"]` |
| `onErrorNext` | 本节点执行出错时改走这里 | 14 处，如 `ReturnButton` 出错 → `SwitchTheme@ToggleSettingsMenu` |
| `exceededNext` | `maxTimes` 用尽后改走这里（否则直接停） | 50 处，如 `StageQueue` 的 `"exceededNext":["Stop"]` |
| `maxTimes` | 节点最大执行次数（缺省无限） | 82 处；`UsePrts` 设 10 次后转 `UsePrtsSuccessCheck` |
| `preDelay` / `postDelay` | 识别后延迟执行 / 动作后延迟再识别（ms） | 44 / 227 处；如 `SS-Open` postDelay 2000 等加载 |
| `roi` | 识别区域 `[x,y,w,h]`，**1280×720 基准自动缩放** | 643 处，远多于节点总数（说明被继承复用） |
| `template` | 模板图文件名（字符串或数组），缺省 `"任务名.png"`，模板目录递归搜索 | 369 处；如 `["SwitchTheme@ToggleSettingsMenu.png","…-v2.png"]` 双模板兜底主题差异 |
| `templThreshold` | 模板匹配阈值（可为列表，与 template 一一对应） | 118 处，如 `0.95`（无限池标记）/`0.7`（PC 端图标） |
| `method` | 匹配算法：`Ccoeff`(缺省) / `RGBCount` / `HSVCount` | 31 处；`SS@Store@ClickItem` 用 `RGBCount`+`colorScales` 排除最后一列 |
| `colorScales` / `colorWithClose` / `pureColor` | 颜色计数掩码区间 / 闭运算 / 纯色匹配 | 35 处，用于"按颜色找可买项"这类颜色特征强的场景 |
| `maskRange` | 灰度掩码，模板涂黑区域不参与匹配 | 52 处 |
| `cache` | 识别到一次后**永远只在首次命中位置附近识别**（省性能） | 19 处，仅用于位置绝对不变的按钮 |
| `rectMove` / `specificRect` | 识别框偏移后的点击区 / `ClickRect`、`Swipe` 的绝对区域 | 81 / 114 处；本机代码注释明确"不建议滥用 rectMove，尽量直接识别要点的位置" |
| `specialParams` | 特殊识别器参数；Swipe 时为 `[duration, 额外滑动方向, 缓入斜率, 缓出斜率]` | 47 处，如 `[200,1,37,1]` |
| `text` / `ocrReplace` / `fullMatch` / `isAscii` / `replaceFull` | OCR 关键词（任一命中即算识别到）/ 识别纠错正则表 / 全字匹配 / 是否 ASCII 数字 / 整段替换 | `text` 150 处；`hotfix/ocr_replace.json` 是一张独立的"OCR 纠错补丁表"，用正则修"玛恩.*→玛恩纳"这类错字 |
| `reduceOtherTimes` | 执行本节点后给其它节点"减一次执行计数" | 28 处；例：吃了理智药说明上次点开始没生效，于是给"开始"计数 -1（纠偏） |
| `highResolutionSwipeFix` | 高分辨率滑动修复开关 | 官方协议字段，本地未见使用 |
| `baseTask` | 以另一节点为模板派生（只写差异字段） | 289 处，是整张表规模可控的关键 |
| 无 `timeout` 字段 | **协议没有节点级 timeout**；超时靠 `maxTimes`、识别重试、以及任务插件自己的超时参数（如 `config.json` 的 `battleStartTimeoutSeconds=60`） | 全文件 grep `timeout` 无命中（`config.json` 有 `battleStartTimeoutSeconds`） |

> 注意：`_Doc` / `doc` 后缀键是给人看的注释（如 `roi_Doc`、`specialParams_Doc`），引擎会忽略——这是一种很值得学的**"把文档写在数据里"**的做法。

### 3.3 声明式执行模型：识别 → 动作 → 跳转

引擎的通用循环（依据日志 + 官方文档）可以写成：

```python
def run_process_task(first_candidates: list[Node]):
    candidates = first_candidates
    while True:
        frame = capture()
        hit = None
        for node in candidates:                     # 按 next 顺序试
            if node.cache and node.cached_rect:
                result = recognize_in(frame, node.cached_rect, node)
            else:
                result = recognize_in(frame, node.roi, node)   # MatchTemplate / OcrDetect / JustReturn
            if result:
                hit = (node, result); break
        if not hit:
            retry += 1
            if retry > retry_limit:
                return Error/onErrorNext                  # 节点级失败出口
            sleep(task_delay)                             # 全局识别间隔（默认 500ms）
            continue
        node, result = hit
        exec_action(node.action, result)                  # ClickSelf/ClickRect/Swipe/Stop/…
        sleep(node.post_delay)
        candidates = resolve(node.next)                   # 候选列表换成该节点的 next（空则结束）
```

三个关键设计点：

1. **"候选列表"而不是"分支判断"**：节点不写 `if 识别到A then … else …`，而是把 A/B/C 都放进 `next`，引擎按顺序试，谁命中走谁。这天然支持"界面可能有多种状态""上次停留在子页"。
2. **`JustReturn` = 无条件通过**：用于"纯转发节点"（只声明下一组候选）和"纯动作节点"（不识别、直接 `ClickRect`）。但官方文档要求 **`JustReturn` 不能放在 next 的非末位**，否则会短路掉后面所有候选——这是一条很实际的工程约束。
3. **`#` 与 `@` 让候选列表可以复用**：`"next": ["#self"]` 是自环（配合 `maxTimes` 轮询等待）；`"#next"` 取基任务的 next；`Fight@ReturnButton` 是派生节点（继承 `ReturnButton` 的字段，只是 next/子任务加 `Fight@` 前缀）。日志里 `to_be_recognized` 那一长串 `Fight@GoLastBattle / Fight@StartButton1 / …` 就是运行时展开后的结果。

### 3.4 任务继承与组合语法（baseTask / @ / # / 表达式）

这是 MAA 能用 **1113 个节点 + 89 个 JSON 文件**覆盖一整个游戏的关键。官方协议原文（本机 JSON 用法一致）：

- **派生任务** `baseTask`：只写与基任务不同的字段；若 `template` 未写，默认仍是 `"任务名.png"`。
- **隐式 `@` 任务**：存在 `"A"` 且存在 `"B@A"` 时，`B@A` 的任务列表字段（`sub/next/onErrorNext/exceededNext/reduceOtherTimes`）默认给基任务的对应字段**加 `B@` 前缀**，其余字段全继承。于是 `Fight@ReturnButton` 自动拥有 `ReturnButton` 的识别参数，但 next 指向 `Fight@…` 系列。
- **虚任务 `#`**：`#self`（自己）、`#back`、`#next`（取某任务 next）、`#none`（空任务，用于 `baseTask:"#none"` 切断继承）。
- **表达式**：任务列表字段支持 `@`、`#`、`*`（重复）、`+`（合并去重）、`^`（差集）。本机真实用法：

```jsonc
// resource/tasks/tasks.json —— 用表达式表达"逐章推进，走到目标章或 Stop"
"ToChapter1": {
    "algorithm": "JustReturn",
    "next": ["ClickChapterNew", "ClickChapter1@(ToChapter2#next^Stop)", "ClickChapter1", "Stop"]
}
```

**对我们的启发**：节点复用/前缀命名听起来抽象，落到我们项目就是一个具体收益——「交易行-购买」「交易行-出售」「交易行-记录」共用同一段"进交易行"的边，不必为每个入口复制三条边。

### 3.5 真实节点摘录（本地 `tasks.json`，直接可读）

```jsonc
// 顶层任务链的"入口节点"：识别主界面特征（主题切换菜单按钮），识别到就交给 Entry 子任务去做真正的事
"Fight": {
    "action": "DoNothing",
    "template": ["SwitchTheme@ToggleSettingsMenu.png", "SwitchTheme@ToggleSettingsMenu-v2.png"],
    "roi": [227, 327, 159, 152],
    "sub": ["Terminal-Entry"],
    "next": ["Fight@GoLastBattle", "Fight@CloseAnnos#next", "Fight@GoTerminalStopflag", "Fight@ReturnButtons#next"]
},
"Mall": {
    "action": "DoNothing",
    "template": ["SwitchTheme@ToggleSettingsMenu.png", "SwitchTheme@ToggleSettingsMenu-v2.png"],
    "roi": [227, 327, 159, 152],
    "sub": ["Mall-Entry"],
    "next": ["CreditStoreOcr", "Mall@CloseAnnos#next"]
},
"StartUp": {   // 主界面可能弹窗反复出现 → 用自环轮询 3 次确认"稳定在主界面"
    "Doc": "有时候明明已经在主界面了，停了一小会又弹个窗。多检测几次，一直在主界面才算完成",
    "template": ["SwitchTheme@ToggleSettingsMenu.png", "SwitchTheme@ToggleSettingsMenu-v2.png"],
    "action": "DoNothing",
    "roi": [227, 327, 159, 152],
    "postDelay": 1000,
    "maxTimes": 3,
    "next": ["StartUp", "StartUp@LoadingText", "StartUp@CloseAnnos#next"]
}
```

再看一个"电商页面"风格的完整小流程（`resource/tasks/Stages/base.json` 的活动商店），几乎就是我们交易行的翻版：

```jsonc
"SS@Store@ClickItem": {           // 点一个商品（颜色计数找可买项，ROI 排除最后一列）
    "action": "ClickSelf",
    "roi": [0, 150, 690, 560],
    "method": "RGBCount",
    "colorScales": [[64, 96]],
    "next": ["SS@Store@CheckUnlimited", "SS@Store@ChooseMaxAmount", "SS@Store@Purchase"]
},
"SS@Store@CheckUnlimited": { "roi": [838, 402, 161, 125], "templThreshold": 0.95, "next": ["Stop"] },
"SS@Store@Purchase": {            // OCR 找"支付"，然后分叉到确认/跳过动画/时装/余额不足
    "text": ["支付"],
    "roi": [772, 476, 292, 144],
    "next": ["SS@Store@PurchasedConfirm", "SS@Store@RecruitSkip", "SS@Store@WearCostume", "SS@Store@Underfunded"]
},
"SS@Store@Swipe": {               // 列表翻页：滑一次再找，10 次没有就放弃（Stop）
    "baseTask": "SlowlySwipeToTheRight",
    "postDelay": 1000,
    "next": ["SS@Store@ClickItem", "#self"],
    "maxTimes": 10,
    "exceededNext": ["Stop"]
}
```

**这就是"用 JSON 写一个带重试、带兜底、带翻页的自动购物流程"**——正是 DFAuto 交易行买/造/卖要做的事。

### 3.6 任务链 + 插件：MAA 把"业务"和"界面流程"分开了

- pipeline 只负责"界面现在是什么、该点哪、点完去哪"；
- 业务规则（掉率统计、基建排班最优解、公招标签计算、肉鸽策略）放在 C++ 任务类/插件或独立的**声明式配置**里：
  - `resource/copilot/TL-1.json`：玩家共享的"抄作业"战斗计划——`stage_name` + `opers`（干员/技能/练度要求）+ `actions`（按时间顺序的部署/技能指令）。
  - `resource/roguelike/Phantom/recruitment.json`：招募优先级表（`recruit_priority`/`promote_priority`/`is_key`…），同一套 pipeline 配不同策略文件。
- 日志里 `PackageTask::run | run subtask 24 / 24` + `SubTaskError {"class":"asst::InfrastOfficeTask",…}` 说明：**一个任务链 = 多个可独立成败的子任务**，某个子任务失败不必然炸掉整个任务链。

> 对我们的意义：DFAuto 的 `flows.py`（制造/买/卖业务）与 `uinav.py`（界面导航）现在耦合在一个进程里，但职责已经天然分开了；MAA 证明了"业务策略用 JSON 配置（recipes.json/plan.json 已经在做） + 界面流程用 pipeline"是可持续的。

---

## 4. 截图节奏 / ROI / 模板匹配 / OCR 的分工与性能

### 4.1 分工（MAA 的取舍）

| 手段 | 角色 | MAA 的具体做法 |
|---|---|---|
| **模板匹配（MatchTemplate）** | **默认主力** | 缺省算法；按钮/图标/固定 UI 全用它；`templThreshold` 默认 0.8，可按模板给不同阈值；`method=RGBCount/HSVCount` 解决"颜色特征明显但形状匹配差"的场景（可买项高亮、勾选态） |
| **OCR（OcrDetect）** | **文案类识别** | 关卡名、按钮文字（"支付"/"前往上一次作战"）、数量/倒计时；`text` 任一命中即可；`ocrReplace` 正则纠错；`fullMatch` 控制子串/全字；`withoutDet` 可跳过检测模型省时间 |
| **JustReturn** | **无条件直通** | 纯转发/纯动作节点，不截图不识别（省一次识别开销） |
| **FeatureMatch** | 少数场景 | 特征点（SIFT/ORB…），本地 tasks.json 中出现但远少于前两者 |
| 坐标点击 | **兜底** | 只在识别不可行时用 `ClickRect + specificRect`，官方文档明确"不建议滥用" |

**关键经验：识别器选择要按"信息形态"分工，而不是全用 OCR。** 我们 DFAuto 现在偏 OCR 优先、模板兜底（`templates.py` 注释也这么写），MAA 的顺序几乎相反——因为 MAA 的模板是社区持续维护的 2886 张图，而我们只有少量 `assets/templates/*.png`。所以**不能直接照搬优先级，但应该照搬"每个语义按钮可以声明三种识别器 + 阈值"的 schema**（见第 8 节建议 3）。

### 4.2 性能数据（来自本机 `debug/asst.log`，模拟器 1600×900、MuMu 通道）

| 指标 | 实测值 | 说明 |
|---|---|---|
| OCR 单次耗时 | 6424 个样本：**平均 69.4ms，p50 55ms，p90 108ms，p99 256ms，max 2696ms** | 全帧或大 ROI OCR 是主要成本；因此 MAA 到处写 ROI |
| 模板匹配次数 | 20960 次，**100% 带 `roi:`** | `match_templ | xxx.png [opencv] score: 0.990189 rect:[…] roi:[…]` |
| 模板匹配得分 | 平均 0.795，最低 0.503（阈值以下也算进了日志） | 日志会打印真实得分，官方文档建议"照日志调 `templThreshold`" |
| 截图通道测速 | 启动时测 4 条：`RawByNc 385ms / RawWithGzip 342ms / Encode 695ms / MumuExtras 9ms`，自动选最快 | 日志 `Try to find the fastest way to screencap` + `FastestWayToScreencap` 回调 |
| 识别循环间隔 | `taskDelay=500ms`（config.json 的 `options.taskDelay`） | 每次识别前等待，降低 CPU；可配 |
| 战斗内截图间隔 | `SSSFightScreencapInterval=16ms`、`RoguelikeFightScreencapInterval=100ms`、`CopilotFightScreencapInterval=16ms` | 不同玩法按需给不同截图频率——**按场景分级，而不是全局一个频率** |

**失败取证**：日志里识别失败时会出现 `result is empty` → `Save image E:\…\debug\infrast\enter_facility\2026.11.05-22.59.12.979_raw.png`。`debug/` 下按 `interface/`、`infrast/enter_facility/`、`drops/` 分场景落盘，并有 `cleanFilesFreq=5`、`maxDebugFileNum=10` 的自动清理策略——**取证要带场景标签 + 自动限额**，否则 28MB 日志就是下场。

### 4.3 分辨率与坐标系

- 所有 `roi` / `specificRect` / `rectMove` 以 **1280×720** 为基准，运行时按设备分辨率自动缩放。日志证据：`Click with scaled coordinates (1210, 85) 1.25`（设备 1600×900，缩放比 1.25），实际点击 `minitouch click: (1512, 106)`。
- 模板图也是按基准分辨率截的；PC 端/外服用 `template` 数组（同语义多张图）或 `platform_diff` 覆盖来解决差异。
- **对比 DFAuto**：我们用的是"归一化 0~1（基于客户区 960×540），运行时按客户区换算"，本质等价、且对"窗口尺寸可变"更友好（MAA 也支持任意分辨率，但以 720p 为基准缩放）。**结论：坐标系方案不用改，我们的更好维护；要学的是"所有区域都显式声明 + 自动缩放"这个纪律。**

---

## 5. 控制器抽象与分辨率适配

### 5.1 控制器 = 可替换的"截图 + 输入"后端

- 安装包里有**两个**控制器实现：`MaaAdbControlUnit.dll`（ADB）和 `MaaWin32ControlUnit.dll`（Windows 原生，官方 PC 客户端用）；日志里同时出现 `AdbController`、`MinitouchController`，以及 MuMu 专有通道 `external_renderer_ipc`（`mumu_handle_`、`libname_`）。
- `resource/config.json` 的 `connection` 数组把**每个操作声明成命令模板字符串**，用 `configName` + `baseConfig` 继承复用：

```jsonc
{
  "configName": "General",
  "devices": "[Adb] devices",
  "connect": "[Adb] connect [AdbSerial]",
  "display": "[Adb] -s [AdbSerial] shell \"wm size | tail -n 1 | grep -o -E [0-9]+\"",
  "screencapRawByNC": "[Adb] -s [AdbSerial] exec-out \"screencap | nc -w 3 [NcAddress] [NcPort]\"",
  "screencapRawWithGzip": "[Adb] -s [AdbSerial] exec-out \"screencap | gzip -1\"",
  "screencapEncode": "[Adb] -s [AdbSerial] exec-out screencap -p",
  "click": "[Adb] -s [AdbSerial] shell input tap [x] [y]",
  "swipe": "[Adb] -s [AdbSerial] shell input swipe [x1] [y1] [x2] [y2] [duration]"
},
{ "configName": "BlueStacks", "baseConfig": "General" },
{ "configName": "MuMuEmulator12", "baseConfig": "General", "orientation": "…tail -n 1…" },
{ "configName": "LDPlayer", "baseConfig": "CapWithShell", "screencapRawByNC": "…busybox nc…" }
```

**要点**：
1. **后端差异全部收敛到数据（连接模板）里**，上层 pipeline/任务链一行不改就支持 15+ 种模拟器/设备。
2. **同一能力给多条实现**（`screencapRawByNC` / `screencapRawWithGzip` / `screencapEncode`），运行时测速选最快。
3. 输入通道也有多档：`adb shell input tap` / minitouch / maatouch（`resource/minitouch/<abi>/` 内置二进制并 push 到设备）。

### 5.2 平台/地区适配 = 覆盖层，而不是分支代码

- 平台差异：`resource/platform_diff/PC/resource/tasks/tasks.json` 只写 3 条差异（PC 端图标多一张模板），iOS 只覆盖若干 ROI 和阈值。
- 外服差异：`resource/global/YoStarKR/resource/tasks/tasks.json`（18KB）等覆盖同名任务；官方规则是"后加载文件中的同名任务若无 `baseTask` 则继承先加载的，有 `baseTask` 则整体覆盖"。
- **对我们的意义**：DFAuto 只有国服 PC 一个平台，这套多平台覆盖机制**暂时不需要**；但"游戏版本更新只改补丁文件"这个模式非常需要（见建议 10）。

---

## 6. 错误恢复、重试、超时、任务链组织、用户配置注入

### 6.1 节点级：四个显式失败出口

| 出口 | 语义 | 真实例子 |
|---|---|---|
| `maxTimes` + `exceededNext` | 执行 N 次还没进展 → 走备选 | `UsePrts` 最多点 10 次，仍不成功 → `UsePrtsSuccessCheck`；`StageQueue` 超限 → `Stop` |
| `onErrorNext` | 本节点执行出错（识别/动作失败）→ 走备选 | `AnnihilationConfirm` 出错 → `Stop`；`ReturnButton` 出错 → `SwitchTheme@ToggleSettingsMenu` |
| `sub` + `subErrorIgnored` | 子任务出错是否吞掉 | 官方协议字段；本地 `sub` 40 处 |
| `reduceOtherTimes` | 纠正其它节点的执行计数 | 吃了理智药 → 给"开始行动"计数 -1，避免误判"已到次数上限" |

日志里还能看到 C++ 层更粗的恢复：`asst::InfrastAbstractTask::enter_facility` 失败 → `on_run_fails` → 重跑 `InfrastBegin` 重新定位，再继续；`SubTaskError` 后任务链可以继续（`TaskChainError` 才是整链失败）。

### 6.2 任务链级

- `AsstAppendTask(type, params)` 把任务追加进队列，**串行执行**；每个任务链有 `TaskChainStart/TaskChainCompleted/TaskChainError` 回调。
- `CloseDown` 这类"收尾任务"单独成链；`Stop` 动作/节点用于"正常提前结束"（不是错误）。
- 回调体系（`SubTaskStart/SubTaskCompleted/SubTaskError/TaskChainStart/TaskChainCompleted/TaskChainError/AllTasksCompleted`）+ uuid，让 GUI 能画实时进度——**这是 GUI 与引擎解耦的关键，我们目前靠轮询日志/共享状态，可以借鉴事件回调**。

### 6.3 用户配置如何注入任务（两层）

**第一层：GUI 任务队列（`config/gui.new.json`）** —— 每个任务一个强类型对象：

```jsonc
"TaskQueue": [
  { "$type":"FightTask", "StagePlan":["1-7"], "MedicineCount":0, "TimesLimit":2147483647,
    "Series":1, "UseMedicine":false, … , "IsEnable":false, "TaskType":"Fight" },
  { "$type":"InfrastTask", "Mode":"Normal", "UsesOfDrones":"Money", "RoomList":[…], … },
  { "$type":"MallTask", "FirstList":"招聘许可", "BlackList":"碳;家具;加急许可",
    "OnlyBuyDiscount":false, "ReserveMaxCredit":false, … }
]
```

**第二层：`AsstAppendTask` 的 `params` JSON** —— 日志实录（这就是"用户配置注入任务"的最终形态）：

```text
asst::Assistant::append_task StartUp  {"start_game_enabled":true,"client_type":"Official"}
asst::Assistant::append_task Fight    {"stage":"","medicine":0,"medicine_expire_days":0,"stone":0,
                                       "times":2147483647,"series":0,"DrGrandet":false,
                                       "report_to_penguin":true,"report_to_yituliu":true,
                                       "server":"CN","client_type":"Official"}
asst::Assistant::append_task Infrast  {"facility":["Mfg","Trade","Control",…],"drones":"Money","mode":0,…}
asst::Assistant::append_task Mall     {"shopping":true,"visit_friends":true,"buy_first":["招聘许可"],…}
```

然后 C++ 任务类把 `stage`/`medicine`/`times` 这类变量映射到具体 pipeline 节点链（关卡导航节点是通用的 `StageQueue`/`StageEpisode`/`Stage1-7` 等，**关卡名不作为节点名写死**）。官方《集成文档》把每个任务类型的字段、默认值、取值范围都写全了——**这份文档就是 MAA 的"对外 API 契约"**。

**第三层：全局 options（`resource/config.json` 的 `options`）**：`taskDelay`、`controlDelayRange`（点击随机延时，反检测）、`adbSwipeDurationMultiplier`、`debug.cleanFilesFreq` 等，与具体任务无关的性能/风控参数。

**对我们的意义**：DFAuto 现在参数分散在 `config/config.yaml` + GUI 控件 + 函数入参里。MAA 的三层（全局 options / 任务队列参数 / 单次运行覆盖）值得对齐：**参数进 JSON、GUI 只是编辑器**（建议 9）。

---

## 7. 与 DFAuto 现状对比（`data/ui_network.json` + BFS）

### 7.1 概念对照表

| 维度 | MAA | DFAuto 现状 | 差距/可借鉴度 |
|---|---|---|---|
| 流程载体 | `resource/tasks/*.json` 声明式节点，1113 个 | `data/ui_network.json`（1766 行，22 节点/43 边）+ `uinav.py` 硬编码几个便捷入口（`open_bullet`/`click_recipe`） | **高**：我们的节点/边 schema 已经对了，但"业务入口"还写死在代码里 |
| 识别声明 | `algorithm` + `roi` + `template`/`text` + `templThreshold` + `method`/`colorScales` | 节点只有 `signature`（OCR 关键词列表）+ `min_hits` + `priority` + `require` + `negative`；模板匹配在 `templates.py` 里按"语义"硬编码 | **高**：应把模板/阈值/颜色也纳入节点 schema |
| 识别区域 | 每节点显式 `roi`（1280×720 基准自动缩放） | `vision.crop_norm` 用归一化 ROI（0~1），但 `uinav.locate()` 对整帧 OCR，只有 `click_text` 支持 region | **高**：`locate()` 全帧 OCR 是最贵的一步，应支持节点级 ROI |
| 跳转 | `next` 候选列表，运行时逐个试 | BFS 找最短路，逐边执行并 `expect_any` 校验 | **中**：BFS 适合"去某处"，pipeline 适合"处理当前界面"；两者互补而非替代 |
| 期望/校验 | `next` 命中即校验；失败走 `onErrorNext` | `edge.expect_any` + `require_text` + 2 次 `locate()` 确认；失败回 `home()` | **高**：我们缺"边内失败出口"（只有全局 home） |
| 重试 | `maxTimes`/`exceededNext` + 识别重试计数 + `reduceOtherTimes` | `goto(max_attempts=3)` + `home()`；边没有独立重试策略 | **高** |
| 超时 | 无节点 timeout；靠 `maxTimes`/插件超时/全局 `taskDelay` | `io` 调用有 timeout（live_cli send 180~240s）、`_run_edge` 里两次 `locate` 后固定 sleep | **中**：需要显式"等待条件"原语而不是固定 sleep |
| 失败取证 | `debug/<场景>/时间戳_raw.png` + 自动清理 | `vision.save_debug` 写 `_shots/`，含 `screenshots_on_error` | **中**：已具备，补"场景标签 + 限额" |
| 配置注入 | 三层（options / TaskQueue / append_task params）+ 集成文档契约 | `config/config.yaml` + GUI + 函数参数 | **高** |
| 控制器 | 2 个 controller DLL + 15+ 连接模板 + 截图测速 | `winio.py`（SendInput/后台消息）+ `tools/live_agent.py` 提权代理；通道单一 | **低**：我们只有一个游戏、一个平台，"多后端可插拔"是过度设计；但"启动时测速选最快截图方法"可借 |
| 平台/地区适配 | `platform_diff/` + `global/` 覆盖层 | 无（只有国服） | **不适用** |
| 战斗相关 | 极重（部署/技能/掉落识别/肉鸽） | 不涉及战斗 | **不适用** |

### 7.2 直接可借鉴（P0，按收益排序）

1. **节点 schema 增加"识别器数组 + 阈值 + ROI"**（模板/OCR/颜色三选一或组合降级）。
2. **边 schema 增加"失败出口"**：`on_error`（走哪条边/回退节点/暂停告警）+ `max_times` + `exceeded`。
3. **每节点显式 ROI**，把 `locate()` 的全帧 OCR 换成"按节点 ROI 的局部 OCR/模板匹配"。
4. **节点/边声明 `postDelay`**，消灭散落在 `uinav.py` 的魔法 `time.sleep(1.5)`。
5. **声明式"等待条件"**：`wait_until: {节点, 超时, 轮询间隔}` 替代"sleep 后猜"（对应 MAA 的识别轮询 + maxTimes）。
6. **参数一层化**：run 参数（口径/数量/价格上限/设施）统一进 JSON，GUI 只负责编辑。
7. **多文件覆盖**：`ui_network.base.json` + 赛季补丁 `ui_network.sXX.json`，避免每次赛季更新改同一个大文件（MAA 用 `platform_diff`/`global` 证明了这条）。
8. **失败取证分级**：按 `scene` 目录落盘 + 自动保留最近 N 张。

### 7.3 不适用 / 需要降级（别抄错）

| MAA 做法 | 为什么我们不抄 |
|---|---|
| ADB / minitouch / maatouch / 模拟器连接模板 | 我们是 Windows 原生窗口 + SendInput/提权代理，没有"多设备"问题；引入只会增加不确定性和封号面（模拟器本身就是第三方环境） |
| 1280×720 基准坐标系 | 我们已有更好的"归一化 0~1 + 客户区换算"，且实测 960×540/1920×1080 可用；MAA 的基准是历史包袱（模板图按 720p 截的） |
| 战斗内 16ms 截图 | 我们只做经营类界面，不需要高频战斗轮询；高频截图反而增加 CPU 与被检测风险 |
| `FeatureMatch`/SIFT | 我们场景是文字 + UI 按钮，模板匹配 + OCR 足够；SIFT 在低分辨率 UI 上反而更慢更不稳 |
| 多平台/多外服覆盖层 | 只有一个国服 PC 端；等真有第二个客户端再抽象 |
| C++ 任务类 + 插件体系 | 我们的 `flows.py` 已经是"业务函数"，不需要再造一套插件协议；把"业务参数 JSON 化"即可 |
| 1113 节点级别的细粒度 | 我们 22 节点是因为把"19 口径 × 弹种"参数化进了 `bullet_catalog`；这是**比 MAA 更省的抽象**，应保持，不要学 MAA 把所有变体都展开成节点 |

---

## 8. 落地到 DFAuto 的具体改造建议（12 条，每条一句话 + 落点文件）

> 优先级：P0 = 立刻做；P1 = 本迭代；P2 = 下迭代。每条都尽量给"最小可验证改动"。

**P0（识别与失败出口）**

1. **P0｜节点 schema 增加 `recognizers` 数组**：每个节点可声明 `[{ocr:{text,roi,min_hits}}, {template:{name,threshold,roi}}, {color:{hsv,rgb,roi}}, {coord:{nx,ny}}]`，引擎按顺序降级 —— 落点：`data/ui_network.json`（schema）、`src/dfauto/uinav.py`（`locate()`/新 `Recognizer`）、`src/dfauto/vision.py`（模板/颜色匹配已有雏形）。
2. **P0｜边 schema 增加失败出口**：`edge` 支持 `max_times`、`on_error`（`"node:<id>" | "home" | "pause"`）、`post_delay`；`_run_edge()` 失败时按策略走，而不是一律回大厅 —— 落点：`data/ui_network.json`、`src/dfauto/uinav.py`。
3. **P0｜`locate()` 支持节点级 ROI**：节点可声明 `roi`（归一化 `[x0,y0,x1,y1]`），只在该区域内 OCR/模板匹配；无声明时保持全帧（向后兼容）—— 落点：`src/dfauto/uinav.py`、`config/ui_map.yaml`（`rois` 字段已存在，直接复用）。
4. **P0｜用"等待条件"替换固定 sleep**：新增 `wait_until(node, timeout=3.0, interval=0.25)`，把 `_run_edge`/`open_bullet`/`click_recipe` 里的 `time.sleep(1.5/2.4)` 改造成"识别到目标节点即通过，超时才失败" —— 落点：`src/dfauto/uinav.py`。
5. **P0｜动作后延迟声明化**：`steps` 里每个动作已有 `wait`，但实现是发送后 sleep；改为统一由 `Session` 的 `post_delay` 控制（对应 MAA `postDelay`），并把 `config.yaml` 增加 `automation.post_delay_ms` —— 落点：`src/dfauto/session.py`、`config/config.yaml`、`src/dfauto/uinav.py`。

**P1（数据与复用）**

6. **P1｜网络拆成 base + 赛季补丁**：`data/ui_network.base.json`（稳定节点/边）+ `data/ui_network.json`（生成产物，可覆盖 `version/coords/nodes/edges` 中任意键），生成器合并后输出；赛季更新只写补丁 —— 落点：`data/`、`tools/generate_network.py`。
7. **P1｜交易行入口边复用**：把"大厅 → 交易行"的边抽成 `tradehall_entry` 子流程（三子页共用），消除 `lobby→tradehall_buy`、`lobby→tradehall_sell` 等重复边 —— 落点：`data/ui_network.json`、`tools/generate_network.py`。
8. **P1｜业务入口参数化**：`open_bullet(口径, 弹种)`、`click_recipe(名字)` 的输入改为 JSON 计划（`data/ui_plan.json`：本次要买什么/造什么/卖什么），代码只读计划；`flows.py` 的 `GameFlows` 按计划执行 —— 落点：`data/ui_plan.json`（新增）、`src/dfauto/flows.py`、`src/dfauto/planner.py`。
9. **P1｜run 参数统一进 config**：把 `config/config.yaml` 扩展为"全局 options / 任务队列 / 单次覆盖"三层结构（对齐 MAA 三层），GUI 只做编辑器 —— 落点：`config/config.yaml`、`src/dfauto/app.py`、`src/dfauto/gui.py`。

**P2（可观测与性能）**

10. **P2｜失败取证分级 + 限额**：失败时按 `scene`（`nav/`、`craft/`、`market/`、`popup/`）落盘"截图 + OCR 行 + 当前节点 + 期望 + 坐标"，并只保留最近 N 张（MAA 的 `cleanFilesFreq/maxDebugFileNum`） —— 落点：`src/dfauto/session.py`、`src/dfauto/vision.py`。
11. **P2｜截图通道测速**：启动时对 `PrintWindow(BitBlt)`、`DXGI`、`PrintWindow(PW_RENDERFULLCONTENT)` 各测 3 次取最快，写入配置并在日志里打印（对齐 MAA `FastestWayToScreencap`）—— 落点：`src/dfauto/winio.py`、`tools/cap_printwindow.py`。
12. **P2｜事件回调替代轮询**：给 `GameFlows`/`Navigator` 增加 `on_event(kind, payload)`（`node_enter/node_leave/action_ok/action_fail/chain_done`），GUI 订阅而不是轮询日志（对齐 MAA callback 协议）—— 落点：`src/dfauto/session.py`、`src/dfauto/gui.py`、`src/dfauto/app.py`。

> 建议落地顺序：**1+3+4（识别与等待）→ 2（失败出口）→ 5（延迟）→ 10（取证）→ 6+7（数据复用）→ 8+9（参数）→ 11+12（性能/可观测）**。每一步都能用现有 `tests/test_e2e_mock.py` 回归。

---

## 9. 风险与边界（借用 MAA 之前必须知道的三件事）

1. **MAA 的"稳"来自社区持续维护 2886 张模板 + 1113 个节点 + 每个版本的 hotfix**，不是来自某个神奇算法。我们只有一个人维护 22 个节点，所以**必须保持"参数化 + 少节点"的路线**，不要学它把变体全展开。
2. **MAA 面对的是官方明确"不支持但不封号"的模拟器环境**；《三角洲行动》用户协议明确禁止自动化，抄它的"高频轮询/固定节奏"反而增加封号风险。它的 `controlDelayRange`（点击随机延时）和我们的 `max_actions_per_minute=24` 是同一个思路，**保留并优先**。
3. **它的 pipeline 协议是"界面状态机"，不解决业务正确性**。买/卖/造赚不赚钱、幂等、对账，仍然只能靠我们自己的 `planner.py` + `prices.db` + 账本（`docs/automation_architecture.md` 已列出 D1~D10 难点，MAA 帮不上忙）。

---

## 10. 资料来源（实际读取 / 解析的文件与 URL）

### 10.1 本地 MAA（绝对路径）

| 路径 | 用途 |
|---|---|
| `C:\Users\DELL\Desktop\MAA - 快捷方式.lnk` | 快捷方式，解析出安装目录 |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\MAA.exe` | 安装根（v6.20.1，WPF GUI） |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\MaaCore.dll` | 引擎本体（含 ProcessTask/PipelineAnalyzer/控制器符号） |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\MaaAdbControlUnit.dll` | 控制器：ADB |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\MaaWin32ControlUnit.dll` | 控制器：Windows 原生 |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\config.json` | 连接模板/全局 options（taskDelay、controlDelayRange、截图间隔等） |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\tasks\tasks.json` | 主 pipeline（1113 节点，239 KB；本文节点字段统计与示例均出自此文件） |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\tasks\Stages\base.json` | 活动商店完整小流程（`SS@Store@*`） |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\tasks\hotfix\ocr_replace.json` | OCR 纠错热修表（正则） |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\platform_diff\PC\resource\tasks\tasks.json` | PC 平台差异补丁 |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\platform_diff\iOS\resource\tasks.json` | iOS 平台差异补丁（ROI/阈值覆盖） |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\global\YoStarKR\resource\tasks\tasks.json` | 外服覆盖层示例 |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\Arknights-Tile-Pos\a001_01-activities-a001-level_a001_01.json` | 关卡格子坐标（1280×720 基准网格） |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\roguelike\Phantom\recruitment.json` | 声明式策略配置示例 |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\resource\template\**\*.png` | 2886 张模板（按 Battle/Credit/Infrast… 分目录） |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\config\gui.new.json` | 用户配置 `TaskQueue`（每任务参数对象）+ Copilot 配置 |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\config\copilot\TL-1.json` | 声明式"抄作业"战斗计划示例 |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\debug\asst.log` | 28 MB 真实运行日志（任务链/识别/点击/失败取证统计来源） |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\debug\interface\*.png`、`debug\infrast\enter_facility\*.png` | 失败落盘截图（目录结构证据） |
| `E:\AI-Agent\MAA-v6.20.1-win-x64\data\CHANGELOG.md` | 版本与更新策略旁证 |

> 事实核对：该安装目录**没有** `docs/` 目录、**没有** `interface.json`、**没有**源码（全盘搜索 `interface.json` 无命中，只有 `MaaCore.dll` 与 JSON/日志）。

### 10.2 官方文档 / 仓库（URL）

| URL | 用途 |
|---|---|
| <https://docs.maa.plus/zh-cn/protocol/task-schema.html> | 《任务流程协议》：全部字段语义、`baseTask`/`@`/`#`/表达式、`maxTimes`/`exceededNext` 等；本文第 3 节语义以它为准 |
| <https://docs.maa.plus/zh-cn/protocol/integration.html> | 《集成文档》：`AsstAppendTask(handle, type, params)` 任务类型与参数（Fight/Recruit/Infrast/Mall…），即"用户配置注入任务"的契约 |
| <https://raw.githubusercontent.com/MaaAssistantArknights/MaaAssistantArknights/dev/interface.json> | v6 项目描述文件（`name`/`controller`/`resource` 多资源叠加），说明 v6 已把"任务/选项 schema"从 interface.json 移入 GUI 与集成文档 |

### 10.3 本项目（DFAuto）对读文件

| 路径 | 用途 |
|---|---|
| `D:\DELL\Documents\DFAuto\data\ui_network.json` | 节点/边 schema（`signature/min_hits/priority/require/negative`、`steps/expect_any/from_any/require_text`、`anchor`、`recovery`、`bullet_catalog`） |
| `D:\DELL\Documents\DFAuto\src\dfauto\uinav.py` | `Navigator.locate/bfs/goto/home/_run_edge` 实现（对比第 7 节） |
| `D:\DELL\Documents\DFAuto\src\dfauto\vision.py` | `Template` 多尺度匹配、`crop_norm`、`frame_diff`、`save_debug` |
| `D:\DELL\Documents\DFAuto\src\dfauto\templates.py` | 语义模板表 + 阈值（`SEMANTIC_TEMPLATES`、`BASE_WIDTH=2560`） |
| `D:\DELL\Documents\DFAuto\src\dfauto\ui_map.py` | 界面词典 + `classify()` 打分（OCR 关键词/strong/must_not/rois） |
| `D:\DELL\Documents\DFAuto\src\dfauto\anchors.py` | 归一化锚点 + `probe` 关键词（版本化数据） |
| `D:\DELL\Documents\DFAuto\src\dfauto\ocr.py` | RapidOCR 封装（ROI、文本归一化、金额/倒计时解析） |
| `D:\DELL\Documents\DFAuto\src\dfauto\session.py` | 截图/OCR/界面识别/点击/风控统一入口 |
| `D:\DELL\Documents\DFAuto\src\dfauto\automation.py` | 生产计划 → 动作序列的运行器（干跑/限频/急停） |
| `D:\DELL\Documents\DFAuto\config\config.yaml` | 现有参数结构（app/game/market/planner/automation/safety） |
| `D:\DELL\Documents\DFAuto\docs\ui_network.md` | 路径网设计说明（22 节点/43 边、回退算法、坐标口径） |
| `D:\DELL\Documents\DFAuto\docs\automation_architecture.md` | 自动持续闭环设计（D1~D10 难点、L0~L5 分层） |
| `D:\DELL\Documents\DFAuto\README.md` | 项目定位与功能边界（不读内存/不注入/不改包） |

---

*本文由本地实机安装 + 官方协议文档交叉核对写成；所有"实测值"均可在上述本地文件的 `grep` 结果中复现。若 MAA 版本继续升级（安装包已能看到 6.21.x 的 CHANGELOG），pipeline 字段可能增删，以官方《任务流程协议》为准。*
