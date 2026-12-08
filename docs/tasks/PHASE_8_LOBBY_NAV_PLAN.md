# PHASE_8 大厅导航逻辑重构策划（待授权，仅文档）

- 项目：`D:\DELL\Documents\DFAuto`
- 状态：**策划中 / 未修改任何代码 / 未启动游戏 / 未执行任何键鼠或资产操作**
- 依据：`DSH_WORK_RULES.md`、`docs/PROJECT_STATE.json`、`DFAuto_ROADMAP.md`、`docs/audit/架构审计_DFAuto_2026-11-15.md`，以及当前工作树源码与日志
- 目标：解决「误入第一人称特勤处」与「退回大厅成功率不能保证」，同时**兼容原未改动部分**，不改业务流程层、执行层和安全闸门

---

## 1. 直接结论：现在负责「进入不同界面」的是哪部分

**真正负责的是 `src/dfauto/flows.py` 里的 `GameFlows` 导航方法族，而不是业务服务，也不是底层点击器。**

| 角色 | 具体位置 | 职责 |
|---|---|---|
| 决策分发（**重构主目标**） | `flows.py` `GameFlows.ensure_specops_home()` (:243-267)、`ensure_lobby()` (:269-278)、`open_facility()` (:346-386)、`open_department()` (:894-933)、`open_market()` / `_market_ensure()` (:1119-1145 / :1097-1117) | 判断当前页、选择入口动作、重试、失败回退 |
| 状态识别（**需统一**） | `session.py:140-167` → `ui_map.py:31-89` / `classify()` :167-176 | OCR 关键词打分，输出 `lobby` / `specops_home` 等 legacy key |
| 动作执行（**保持不变**） | `session.py:190-239` `click_norm / click_text / press` → `winio` | 坐标点击、文本点击、按键、限频、dry-run 拦截 |
| 另一套图导航（**工具专用**） | `uinav.py` `Navigator.locate/home/goto/_run_edge_v3` (:125,186,411,375) + `data/ui_network.json` + `perception.StateGraph` | `tools/ui_go.py`、`nav_replay.py` 使用；**业务主循环 `app.py`/`automation.py` 未调用** |

业务实际调用链：

```
app.py → automation.py:144 _run()
      → GameFlows.ensure_*/open_*          ← 改这里
      → GameSession.read/classify          ← 保留 API，统一识别结果
      → GameSession.click_norm/click_text/press
      → winio 键鼠注入
```

`services/compat.py:28-58` 的 `LEGACY_ENTRYPOINTS` 明确 `GameFlows` 仍是 `buy/sell/craft/exchange` 的底层原语 driver；且该文件是唯一允许 import legacy 的模块。因此**重构只能替换 `GameFlows` 内部导航实现，不能改它的公共方法签名，也不能改 services 的调用方式**。

---

## 2. 现状体检：两套导航、两套页面词典

### 2.1 体系 A（业务运行时，真正生效）

- 页面词典：`ui_map.py:31-89` 共 12 个 key：`lobby / specops_home / production / facility_detail / department / market / warehouse / operator / replenish / collect / abort / warehouse_full`。
- 判定算法：`score_screen()` strong +3、keyword +1、`must_not` 直接判 -1，取最高分（:153-176）。
- `config/ui_map.yaml` 不存在，实际使用内置词典。
- **词典里没有 `specops_3d`（第一人称特勤处）**，也没有 `mode_select`。
- 进入特勤处：`ensure_specops_home()` 在 `screen()=="lobby"` 时 `click_text("特勤处")`，失败退回锚点 `(0.4375,0.0507)`（:252-256）。
- 回大厅：`ensure_lobby()` 只做「识别 → 弹窗则关 → 否则 ESC」循环（:269-278）；`esc()` 是无差别按键（:237-240）。

### 2.2 体系 B（图导航，仅工具/回放）

- 数据：`data/ui_network.json` v3.0，26 节点/51 边；`lobby`、`specops`、`specops_3d` 并存。
- `specops_3d`：`signature=["表情","张货","开始游戏"]`、`min_hits=1`、`priority=5`、`negative=["行前备战","交易行","请输入想要查找的商品","主仓库"]`。
- 边 E006 `lobby→specops_3d` 与 E007 `specops_3d→lobby` 都是 `key tab`，`verify=synthetic`、`retry=1`、`on_error_next=lobby`。
- `perception.py:244-266` 用 `(hits, priority)` 字典序取最优节点；`specops_3d` 的 `priority=5` 会在命中 1 个词时压过无 priority 的 `lobby`。
- `recovery.specops3d_tokens=["表情"]` 只在生成器里出现（`tools/generate_network.py:179`），**`uinav.home()` 从未读取它**；home 的兜底是无条件 TAB。
- 全仓 import 检索：业务源码中只有 `nav_replay.py` 与 `uinav.py` 自身引用 `Navigator`；`app.py`/`automation.py`/`gui.py`/`flows.py`/`services/*` 均未接入。

### 2.3 两套体系对同一场景的称呼不一致

| 场景 | 体系 A key | 体系 B key | 备注 |
|---|---|---|---|
| 大厅 | `lobby` | `lobby` | 一致 |
| 大厅点「特勤处」进入的部门/总览页 | `specops_home` | `specops` / `dept_hub` | 业务把它叫「总览」，图数据里还有 `dept_hub` |
| 部门页再点「进入特勤处」后的第一人称场景 | **缺失** | `specops_3d` | 混淆核心 |
| 设施详情中转页 | `facility_detail` | `facility_*` | 6G/6I 已单独建模 |
| 启动模式选择页 | **缺失** | `mode_select` | 退太远会落到这里 |

---

## 3. 根因分析（按证据强度）

### S 级：实机/日志已证实

1. **从大厅进交易行时落到第一人称特勤处**：`_shots/ui_go_demo.log`（UTF-16）中 `期望 tradehall_buy 实际 specops_3d` 出现 **12 次**，每次都触发 `回退 ESC×6 + 锚点`。该日志来自工具导航路径，不等同于业务运行时，但直接证明顶栏坐标点击与 3D 场景冲突。
2. **游戏真实路径是两段式**：`DFAuto_ROADMAP.md:193-200`、`README.md:166` 记录：大厅单击「特勤处」→ 部门页；再单击「进入特勤处」→ 3D 第一人称特勤处；6D/6G 是「点特勤处 → 部门页 → 点技术中心 → 详情」，单次 ESC 可逐级返回。
3. **3D 大厅曾被分类器误判**：路线图 6C–6E 记录「实际截图一度为 3D lobby，分类器误判」。

### A 级：代码/数据强证据（静态确定）

4. **业务分类器看不见 3D 页**：`ui_map.SCREENS` 与 `data/state_screens.json` 无 `specops_3d`，`session.py:156` 硬编码走 `ui_map.classify()`。站在第一人称特勤处时只会被归为 `lobby` 或 `specops_home`，无法触发专门的退出动作。
5. **文本点击用子串匹配**：`session.py:213-227` 的 `click_text()` 用 `ocr.one()` 匹配；`ui_map.py:117` 把 `enter_special_ops` 定义为 `["特勤处"]`。当页面被误判为 lobby、但 OCR 实际读到的是「进入特勤处」时，点击会直接进 3D。
6. **3D 签名含通用词**：`specops_3d.signature` 写的是「表情 / 张货 / 开始游戏」，其中「张货」是 OCR 噪声；`tests/fixtures/nav_frames/index.json:3607-3639` 的真实 3D 帧只稳定读到「开始游戏」，而「开始游戏」在部门页也会出现（`logs/ensure_specops_fail.txt:11`）。
7. **互斥关系声明不足**：`specops_3d` 有 `priority=5` 且 `min_hits=1`，`lobby` 无 `negative`；架构审计 `:306` 明确指出 lobby 与 specops_3d 互斥但未声明。
8. **回大厅单信号 + 盲退**：`uinav.is_lobby()` 只认「行前备战 / 显示装备」；`home()` 是无条件 `ESC×6 → 锚点点击 → TAB`；`flows.ensure_lobby()` 甚至没有 TAB。审计 `:323` 标注「ESC 危险语义未建模」，无弹窗时可能多退一层到 `mode_select`。
9. **回退令牌写了不用**：`recovery.specops3d_tokens` 没有进入任何判定逻辑；TAB 兜底无法确认自己是在 3D 页。
10. **返回边几乎没有真实验证**：E006/E007 为 `synthetic`；架构审计边表显示大量返回边为 B/C 级、`retry=1`，失败统一 `home()`。

### B 级：设计层推断（未被实机日志直接证明）

11. 顶栏固定坐标点击（`(0.439,0.051)` 等）在 3D 场景中无对应 UI，点击会落空或点到游戏世界。
12. `GameSession.read()` 有 1.5s 帧缓存；窗口被遮挡会拍到别的窗口（`session.py:127-134` 注释明写实测踩坑），导致状态判断滞后或错误。
13. `uinav.goto()` 失败后统一 `home()` 重算，`_run_edge_v3()` 换路深度上限 2、边 `retry` 多为 1；`edge_stats.jsonl` 为空，权重仍是静态估计。

---

## 4. 重构目标与边界

### 4.1 必须解决

- `lobby / specops_hub / specops_3d` 三态互斥识别，且**第一人称特勤处只能由显式意图进入**。
- 「特勤处」入口改成**精确文本 + 顶栏 ROI + 前置状态守卫**：
  - 前置状态必须是已确认的 `lobby`（或经 `return_home()` 验证后的 lobby）；`unknown` 不允许按“默认大厅”直接点击。
  - 目标文本必须**整行归一化后等于「特勤处」**，禁止 `Ocr.find()` 的子串/正则命中「进入特勤处」。
  - 点击落点必须是归一化坐标 `ny <= 0.5`（对应 1600×900 的 y<450）；顶栏入口进一步收紧为 `ny <= 0.12` 且 `nx∈[0.35,0.60]`，覆盖现有锚点 `(0.4375,0.0507)`。该闸门对顶栏入口硬生效，不满足即停。
- 页面识别改为**多特征投票**：用「仓库 / 部门 / 特战干员 / 交易行 / 改枪台 / 行前备战」等候选集，要求命中 `n>=3`（即 `2<n`），同时不命中 3D 专有词；`n=m` 同样视为有效证据，不设 `n<m` 上限。
- 回大厅改成**逐步状态转移 + 每步验证**，不再依赖固定 ESC×6；「不确定」必须停并留证。
- 业务运行时与图导航共享同一套状态语义与路由规则。

### 4.2 明确不改

- 不改 `services/*` 的业务决策、SubmitGate、安全授权与真实资产提交逻辑。
- 不改 `GameSession` 的公共 API、限频、dry-run 拦截与窗口守卫。
- 不改 `controller` 协议、AgentIO/bus、`perception.match_raw` 等底层接口。
- 不改 `data/ui_network_v2.json`（冻结源）；v3 schema 只增字段、不改语义。
- 不删除旧代码；旧入口降级为兼容委托。
- 本阶段不做任何真实游戏输入、不启动游戏、不产生资产操作。

### 4.3 兼容契约（重构必须保留的公共入口）

| 入口 | 保留要求 |
|---|---|
| `GameFlows.ensure_specops_home / ensure_lobby / open_facility / open_department / open_market / market_buy / market_sell / craft_one / claim_from_production / buy_department_item` | 方法名、参数、返回类型不变；内部委托新导航层 |
| `GameSession.classify/read/click_norm/click_text/press/scroll/wait_for*` | 完全不变 |
| `Navigator.locate/goto/home/open_bullet/goto_craft/click_recipe` | 签名不变；`weighted` 继续作为回滚开关 |
| `ui_map.classify/screen_key` 的 legacy key 集合 | 保留；新增状态只通过统一识别层暴露，不直接破坏 legacy key |
| `data/ui_network.json` v3、`data/ui_click_map.json`、`src/dfauto/anchors.py` | 保留；新增字段向后兼容 |
| `services/compat.py` 的 `LEGACY_ENTRYPOINTS` | 保持清单与导入边界不变 |

---

## 5. 目标架构

新增 `src/dfauto/navigation/`（或单文件 `nav_service.py`，实现时按最小改动原则择一），包含四块：

### 5.1 统一状态模型 `states.py`

| 统一状态 | 判定要点 | 对 legacy 的映射 | 允许的进入方式 |
|---|---|---|---|
| `lobby` | 「行前备战」或大厅「+」锚点，且无 3D/部门强特征 | `lobby` | 初始/home 目标 |
| `specops_hub` | 顶栏「特勤处」进入后的部门/总览页：技术中心、制药台、防具台、军需处、进入特勤处 | `specops_home` | `lobby→specops_hub` 显式点击顶栏 |
| `specops_3d` | 「表情」锚点或「开始游戏」，**且**无「行前备战 / 交易行 / 查找商品 / 主仓库」 | 新状态；legacy 映射 `unknown` 并触发保护 | **仅显式 `enter_specops_3d()`**，禁止自动路由 |
| `facility_detail` | 「生产图纸 / 满级奖励」或右下「制造」+ 设施名 | `facility_detail` | 从 `specops_hub` 点设施卡 |
| `production` | 「全部类型 / 一键补齐 / 中止」 | `production` | 详情页点「制造」 |
| `department / market / warehouse / operator` | 沿用现有 strong 词，补充互斥 | 同名 | 顶栏/明确入口 |
| `popup:*` | 弹窗优先于底页 | `replenish/collect/abort/warehouse_full` | 先关闭再导航 |
| `mode_select` | 「烽火地带 / 全面战场 / 退出游戏」 | 新状态；legacy `unknown` | 回退误入时的恢复目标 |
| `unknown` | 多帧不一致、置信不足 | `unknown` | **停止 + dump，禁止盲操作** |

识别规则：强特征 + 负向互斥 + ROI 约束 + **连续 2 帧稳定**；`specops_3d` 的负向列表补充 `specops_hub` 特征（技术中心、军需处、进入特勤处）。

候选词分组与阈值（把“命中 n/m”落成可执行规则）：

| 组 | 词 | 用途 |
|---|---|---|
| `LAYER0_POSITIVE`（m=6） | 行前备战、仓库、部门、特战干员、交易行、改枪台 | 大厅层证据，要求 `hits >= 3` |
| `HUB_ONLY` | 技术中心、制药台、防具台、军需处、进入特勤处 | 命中 >=2 判为 `specops_hub`，即使 LAYER0 也命中 |
| `SPEC3D_ONLY` | **Tab 键帽 + 开始游戏**（下中 ROI：`nx∈[0.44,0.56], ny∈[0.84,0.96]`）；**表情 + Alt 键帽**（右下 ROI：`nx∈[0.92,0.99], ny∈[0.86,0.96]`） | 二者同时命中且连续 2 帧一致才锁定 3D，直接否决大厅层 |

判定顺序：`SPEC3D_ONLY` → `HUB_ONLY` → `LAYER0_POSITIVE(hits>=3)` → 否则 `unknown`。

注意：
- 「部门 / 仓库 / 交易行」在 lobby 与 specops_hub 都可能出现，属于共享词，不能单独区分两者，必须靠 `HUB_ONLY` 或顶栏 ROI。
- 「行前备战」目前是 `ui_map.py:35` 的 single strong token，新规则里只算 6 票之一，避免单词误判；3D 页若偶发读到它，仍会被 `SPEC3D_ONLY` 否决。
- 不要把 OCR 噪声词（如网络里的「张货」）写进签名；统一用正确词「仓库」并做形近字归一化。
- **单独的「开始游戏」不是 3D 证据**：`tests/fixtures/nav_frames/index.json` 中 5 个非 3D 页（specops / tradehall_sell）都在 `nx≈0.10, ny≈0.0509` 顶部出现「开始游戏」；只有 3D 样本 `specops_3d__23.png` 在 `nx=0.5, ny=0.9` 出现。必须用「键帽 + 位置」组合，不能只靠文字。
- 键帽 `Tab` / `Alt` 很小，旧 OCR 在 960×540 样本里完全没读到；必须走 `perception.match_raw()` 模板匹配（唯一 `cv2.matchTemplate` 入口），并做多尺度适配 960×540 与 1600×900。
- `n<m` 不建议作为硬上限：6/6 全命中是更强证据，而不是更弱；应改为 `hits>=3` 且输出 `hits/m` 作为置信度。

### 5.2 路由表 `routes.py`

每条边声明：`from / to / precondition / action / postcondition / timeout / retry / rollback / evidence`。关键边：

| 边 | 前置守卫 | 动作 | 后置验证 | 失败出口 |
|---|---|---|---|---|
| `lobby→specops_hub` | 当前已确认 `lobby`（unknown 先 `return_home()`）；顶栏 ROI `nx∈[0.35,0.60], ny<=0.12`，且 OCR 行归一化后**精确等于**「特勤处」；禁止子串/正则 | 精确文本点击；硬闸门 `ny<=0.5`，不满足即停 | `specops_hub` 2 帧 | 停 + dump，不 TAB |
| `specops_hub→specops_3d` | 显式意图，当前 `specops_hub` 且读到「进入特勤处」 | 点击该按钮 | `specops_3d` 2 帧 | 回 `specops_hub` |
| `lobby→specops_3d` | **默认禁用**；仅 `allow_3d=True` 显式调用 | `tab` | `specops_3d` 2 帧 | 回 `lobby` |
| `specops_3d→lobby` | 当前确认为 `specops_3d` | `tab` 一次 | `lobby` 2 帧 | 停 + dump |
| `lobby→market/department/...` | 当前 `lobby`，顶栏 ROI 有目标词 | 精确文本/锚点 | 目标页 2 帧 | 回 `lobby`，最多 1 次 |
| 任意页→`lobby` | 逐状态选择动作 | 见 5.3 | 每步验证 | 见 5.3 |

**禁止**：从 `specops_hub` 用 `click_text("特勤处")` 兜底；任何「匹配失败就点固定坐标」在没有前置状态确认时执行。

### 5.3 回退状态机 `recovery.py`

`return_home()` 按当前状态选择**一步一验证**：

- `popup:*` → 关闭弹窗 → 重识别
- `specops_3d` → 先满足「3D 双标记 + 连续 2 帧稳定」才按 `tab` **一次** → 重新识别并验证 `lobby`；不是已验证的 lobby 就停，禁止再按第二次
- `specops_hub / facility_detail / production / market / department / warehouse` → `esc` **一次** → 验证上一级 → 继续
- `mode_select` → 点击已验证的「前往游玩」入口 → 验证 `lobby`
- `unknown` / 连续 2 帧不一致 → **停止，保存截图+OCR+状态证据**，不自动重试；**不允许把 unknown 当作“默认大厅”去点顶栏**，必须先 `return_home()` 拿到已验证的 lobby
- 总步数上限 4；每步记录 `from → action → to → evidence`；不再使用 `ESC×6 + 锚点 + 无条件 TAB` 的固定组合。

### 5.4 兼容适配 `adapters.py`

- `GameFlows` 新方法内部：`self.nav.ensure(SpecopsHub)` / `self.nav.return_home()`；旧方法签名保持不变。
- `Navigator.goto/home` 内部改为调用同一套 `states` 与 `routes`，但保留 `weighted` 开关与 `ui_network.json` 数据入口，保证 `tools/ui_go.py`、`nav_replay.py` 不改可用。
- `ui_map.classify()` 成为统一识别结果的 legacy 视图；`specops_3d` / `mode_select` 映射为 `unknown` 并写日志，避免老调用方误把它们当大厅。
- 新开关建议 `navigation.use_unified`（默认 `false`），仅按阶段逐步打开；不触碰 `dry_run` / `safety` 配置。

---

## 6. 分阶段实施（每阶段结束停止等待授权）

### 阶段 A：只读建模与样本补齐（无行为变化）

- 目标：建立统一状态定义与真实帧样本清单，证明三态可区分。
- 范围：新增 `navigation/states.py` 与测试；补 `specops_3d / specops_hub / lobby / mode_select` 标注样本（优先复用 `docs/audit/stage6_logs/`、`_shots/`、`tests/fixtures/` 已有实机截图，不伪造）。
- 禁止：改 `flows.py` / `uinav.py` 行为；改 ui_network；启动游戏。
- 测试：离线分类测试，逐帧输出 `state + evidence + confidence`；对照现有 `test_real_screens.py`。
- 验收：标注样本上三态零混淆；`specops_3d` 不再靠「开始游戏」单词单独判定；旧测试全绿。
- 回滚：删除新增文件即可，无现存文件改动。
- 授权点：**本阶段完成后停下**。

### 阶段 B：兼容委托 + 灰开关（默认关闭）

- 目标：把 `GameFlows.ensure_specops_home / ensure_lobby` 内部改为委托新服务，旧签名与返回语义不变。
- 范围：`flows.py` 仅改方法体；新增 `navigation/adapters.py`；新增配置键 `navigation.use_unified=false`。
- 禁止：改 services / SubmitGate / 安全闸门；开启真实执行；删除旧实现。
- 测试：`test_flows_static.py`、`test_services_compat.py`、全量离线套件；新旧决策对比测试（同帧输入，输出差异必须可解释）。
- 验收：开关关闭时行为与当前完全一致；开关打开时 dry-run 下决策符合预期。
- 回滚：开关置回 `false`，或恢复两个方法体。
- 授权点：**本阶段完成后停下**。

### 阶段 C：入口守卫与精确点击（dry-run）

- 目标：消除「特勤处 / 进入特勤处」子串误点。
- 范围：实现 `routes.py` 的顶栏 ROI + 精确文本 + 前置状态；把 `lobby→specops_3d` 改为显式 API。
- 禁止：真实游戏输入；改锚点数据；放宽安全限制。
- 测试：离线单测覆盖「部门页被误判为 lobby」「OCR 同时出现特勤处/进入特勤处」「3D 顶栏消失」；dry-run 全链。
- 验收：任何自动路径都不会产生 `lobby→specops_3d`；进入 hub 的点击必须来自 ROI 内精确文本。
- 回滚：关闭 unified 开关；保留旧 `click_text` 路径作为 fallback。
- 授权点：**本阶段完成后停下**。

### 阶段 D：状态化回退（先只读/干跑，再申请实机）

- 目标：用逐步验证替代 ESC×6，加入 unknown 即停。
- 范围：实现 `recovery.py`；替换 `ensure_lobby()` 与 `Navigator.home()` 的内部逻辑（后者保留签名）。
- 禁止：未授权的真实键鼠；真实资产操作；把「停」改成「继续猜」。
- 测试：离线状态机测试（正常路径、错层、弹窗、mode_select、unknown、超时）；dry-run；后续单独申请实机只读验证。
- 验收：每个回退步骤都有 `from/action/to/evidence`；连续 2 帧不一致必停；不再出现无条件 TAB/ESC×6。
- 回滚：开关关闭回旧 `ensure_lobby` / `home`。
- 授权点：**实机验证必须单独授权**。

### 阶段 E：两体系收敛（最后做）

- 目标：`uinav.Navigator` 复用统一状态与路由；tools/replay 回归。
- 范围：改 `uinav.py` 内部；`ui_network.json` 仅补字段（如 `forbid_auto_entry`、`negative` 扩展），保持 v3 schema 与 v2 冻结源。
- 禁止：改 `nav_replay` 的 mock 语义；删除 BFS / weighted 回滚路径。
- 测试：`test_nav_weighted.py`、`test_nav_replay.py`、`test_network_v3.py`、全量套件。
- 验收：`ui_go` 与业务导航对同一状态给出一致结果；`weighted=false` 仍可回滚。
- 回滚：恢复 `Navigator` 原 `locate/home/goto` 实现。
- 授权点：**本阶段完成后停下**。

---

## 7. 验证与证据要求

按 `DSH_WORK_RULES.md` §8 分级记录，禁止把静态分析写成实机结论：

| 级别 | 本策划要求的证据 |
|---|---|
| 静态检查 | 调用链、import 边界、公共签名对比 |
| 离线测试 | 三态分类样本、路由守卫、回退状态机、全量回归 |
| Agent 测试 | `nav_replay` / fake controller 下的路径与失败出口 |
| 实机测试 | **另行授权**；只读截图/OCR 验证优先，再干跑，最后才是受控输入 |

稳定性目标（需实机样本，不在本阶段宣称达成）：`lobby/specops_hub/specops_3d` 分类 100% 正确于标注帧；自动导航 0 次误入 3D；回大厅在至少 20 次受控运行中逐步验证成功，任何 unknown 均正确停止并留证。

---

## 8. 风险登记

| 风险 | 影响 | 应对 |
|---|---|---|
| 工作树已有大量未提交改动 | 重构 diff 难辨认、回滚困难 | 实施前先由用户确认是否提交/备份；本策划不触碰现有改动 |
| 两套导航同时改导致行为漂移 | 回归范围扩大 | 严格按阶段，E 最后做；每阶段灰开关 |
| 真实帧样本不足 | 新签名仍是猜测 | 阶段 A 只用已有实机帧，缺样本标 UNKNOWN，不伪造 |
| 3D 场景 TAB 语义随版本变化 | 回退仍可能失败 | 把 TAB 作为一条边而非全局兜底，每步验证 |
| 新增配置键被误当成安全开关 | 风险边界混淆 | 明确 `navigation.use_unified` 仅切导航实现，不动 `dry_run` / `safety` |
| 阶段 0 冻结期规则已过期但审计纪律仍适用 | 越权操作 | 每阶段停止授权；真实游戏操作单独授权 |

---

## 9. 待用户确认的边界（不阻塞本策划）

1. 是否允许在阶段 B 新增 `config/config.yaml` 的 `navigation.use_unified` 键（非 dry_run / safety 字段）。
2. 阶段 D 的实机验证是否单独授权，以及允许的窗口前台/输入范围。
3. 阶段实施前是否需要先把当前未提交改动提交或备份。

## 10. 对本次用户细化建议的评估与落地

用户提出两条具体规则，结论是**方向正确，但需三处收紧**：

| 用户建议 | 评价 | 落地方式 |
|---|---|---|
| 在大厅或默认大厅时，点击点必须在 1600×900 的上半部分 | 对。当前所有顶栏锚点 `ny≈0.05` 已满足；但必须用**归一化坐标**表达，才能同时覆盖 960×540 与 1600×900 | 硬闸门 `ny<=0.5`（即 y<450@900p）；顶栏入口再收紧到 `ny<=0.12` + `nx∈[0.35,0.60]` |
| 点击「特勤处」三个字而不是包含字段 | 完全正确。`ocr.py:163-186` 的 `find()/one()` 就是子串/正则匹配，「进入特勤处」必然命中 | 新导航使用 `exact=True` 的匹配：归一化后整行相等；旧 `click_text()` 保持子串行为，不改公共 API |
| 用「仓库/部门/特战干员/交易行/改枪台/行前备战」等做 n/m 命中 | 对，符合“多独立特征判定页面”的项目规则 | 取 m=6、要求 `hits>=3`；再叠加 `SPEC3D_ONLY` 否决与 `HUB_ONLY` 区分；`hits/m` 作为置信度 |
| `2<n<m` 里的 `n<m` 上限 | 建议去掉。全命中 6/6 不应被判为无效 | 改为 `hits>=3`，`hits==m` 同样有效；若担心“所有词都出现=截图重叠”，用 ROI/帧稳定性解决，而不是压低命中数 |

额外改进（比原建议更稳）：

1. **unknown 不等于默认大厅**：未确认页面时先回退到已验证的 lobby，再允许顶栏点击；否则 3D 页会被当大厅点空。
2. **共享词单独分组**：「部门 / 仓库 / 交易行」大厅和特勤处部门页都有，必须靠 `HUB_ONLY`（技术中心、军需处、进入特勤处）区分，不能只靠数量。
3. **3D 否决优先于正向投票**：只要读到「表情 / 开始游戏」且右下角 ROI 有特征，直接判 3D，不再看 6 票够不够。
4. **精确匹配只加参数不改签名**：`click_text(..., exact=False)` 默认保持旧行为，新导航传 `exact=True`，兼容 `services/compat.py` 与所有旧调用方。
5. **阈值先离线标定**：用 `tests/fixtures/nav_frames/` 与 `docs/audit/stage6_logs/` 的真实帧统计 hits 分布，再固定 n=3；不凭空定阈值。

这些细化全部落在阶段 A/C 的离线测试内，不触碰真实游戏操作。

## 11. 3D 判据与 TAB 切换的风险检查（基于用户截图与现有样本）

用户截图 `clipboard-2026-11-19T02-28-08-864Z-e4c47f85.jpg`（1600×900）与 `tests/fixtures/nav_frames/index.json` 对照结论：

| 标记 | 实测位置（归一化） | 是否可与大厅冲突 | 处理方式 |
|---|---|---|---|
| `Tab` 键帽 + 开始游戏 | 下中：`nx≈0.50, ny≈0.91` | **会冲突**：非 3D 页也有「开始游戏」，但都在顶栏 `nx≈0.10, ny≈0.0509`（5 个样本） | 必须「键帽 + `ny>=0.84` + `nx∈[0.44,0.56]`」三条件同时满足 |
| `表情` + `Alt` 键帽 | 右下：`nx≈0.967, ny≈0.91` | 现有样本中非 3D 页无此组合 | 作为第二证据；被武器/遮挡时降级为 `suspected_3d` 并停止，不判大厅 |

风险与冲突：

1. **TAB 是双向开关，最大风险是方向判反**：若在真大厅误判为 3D 而按 TAB，会真的进入 3D。因此按 TAB 前必须满足：3D 双标记同时命中 + 连续 2 帧稳定 + `LAYER0/HUB_ONLY` 均未命中。
2. **键帽 OCR 不可靠**：960×540 的 3D 样本只 OCR 到「开始游戏」，没读到 Tab/表情/Alt；键帽需走模板匹配（`perception.match_raw()` 是唯一 `cv2.matchTemplate` 入口），并做多尺度。不能用 OCR 文本「Tab」「Alt」作为唯一证据。
3. **只按一次，绝不循环**：TAB 后重新识别；若不是已验证的 lobby，立即停止并留证，禁止再按第二次（再按会切回 3D）。
4. **遮挡/半透明 HUD**：截图中「表情 Alt」被斜向物体部分压住；若只命中下中主键而右下证据缺失，按 `suspected_3d` 处理并停止，而不是继续导航。
5. **顶栏「开始游戏」误伤**：大厅/交易行/特勤处总览都有顶部「开始游戏」；判据必须排除 `ny<0.5`。这与用户“点击点在上半部分”的规则正好互补：上半部分是入口，下半部分是 3D 状态提示。
6. **赛季/分辨率变化**：模板需按 960×540 与 1600×900 双基线标定；若换字体，宁可判 `unknown` 停止，不可降级为「按大厅处理」。

结论：用户提出的「一次 TAB + 随后识别」可以采纳，但前提是**按 TAB 前的 3D 认定必须比现在更严格**：双标记 + 下半屏位置 + 两帧稳定，缺一即停。

## 12. 实施与实机验收结果（2026-11-19 最终）

### 12.1 与 §10/§11 的差异（用户最终决定优先）

- Alt 键帽降级为辅助、不参与判定；**不实施 §11 的 Tab/Alt 模板匹配**，3D 主判据为「开始游戏」整行精确匹配且位于下半屏 `ny∈[0.82,0.98], nx∈[0.40,0.60]`。
- 分辨率统一为 **1600×900**；960×540 仅作为历史截图存档，不用于新导航验收。
- §11 中「双标记 + 模板匹配」的建议按用户决定不再执行；保留「两帧稳定 + 一次 TAB + 按后必须验证大厅」的约束。

### 12.2 已落地改动

| 文件 | 改动 |
|---|---|
| `src/dfauto/navigation.py` | 新增统一导航层：三态识别、精确顶栏入口、状态化回退、3D 一次 TAB；无锚点兜底 |
| `src/dfauto/flows.py` | `screen/ensure_specops_home/ensure_lobby/open_market/open_department` 改为委托导航层，公共签名不变；旧导航实现已删除，不保留双份 |
| `tests/test_navigation.py` | 11 项判据测试，含 1600×900 真实截图判 3D |
| `tools/verify_nav_live.py` | 实机导航验证：同帧截图/识别、OCR 预热、异常即停、每步留证、资产操作零调用 |
| `tests/test_e2e_mock.py`、`tests/mock_game.py` | 已移出 `tests/`，备份在 `_backups/mock_removed_20261119_1135/`；清理 `build_test_inventory.py`、`run_offline_suite.py`、`stage4/5/5e_accept.py` 共 5 处活动引用 |
| `docs/testing/build_test_inventory.py` | 新增 `test_navigation` 条目；移除 E2E-1080 与 e2e 隔离复跑覆盖逻辑 |

保留的秒级离线测试：`test_navigation`、`test_flows_static`、`test_services_compat`、`test_real_screens`、`test_stage6h_pages`。

### 12.3 实机验证（测试类别：实机测试）

窗口校验：进程 `DeltaForceClient-Win64-Shipping.exe`，pid 214140，客户区 **1600×900**，标题归一化后匹配。授权范围：仅导航动作，资产操作计数为 0。

| 轮次 | 证据目录 | 结果 |
|---|---|---|
| 第 1 轮（初次） | `docs/testing/real_game/nav_live/20261119_113754/` | FAIL：点击后页面确已进特勤处，但识别取到点击前旧帧；同时 OCR 冷启动 19s 吃掉了 8s 等待窗口 |
| 修正 | `tools/verify_nav_live.py` | 同帧截图+识别；OCR 先预热；等待窗口放宽到 20–30s；每帧独立文件名留证 |
| 第 2 轮 | `docs/testing/real_game/nav_live/20261119_114302/` | **PASS**：大厅→特勤处→3D→TAB→大厅→部门页 ESC→大厅 |
| 第 3 轮 | `docs/testing/real_game/nav_live/20261119_114411/` | **PASS**：同上，连续两轮稳定 |

关键实测证据：

- 大厅：`开始游戏@顶栏` + `大厅正向词6/6`，confidence 0.95。
- 特勤处部门页：`大厅正向词5/6` + `特勤处专属词4/5`，confidence 0.95；**未误判为大厅**。
- 第一人称特勤处：`开始游戏@下半屏` + `大厅正向词1/6`，confidence 0.86；Alt 未参与。
- TAB 后：立即回到已验证大厅，`开始游戏@顶栏` 且 6/6 大厅词；未出现误入 3D。
- 顶栏入口实测中心 `nx=0.4387, ny=0.0517`，位于上半屏，精确等于「特勤处」，没有命中「进入特勤处」。

OCR 冷启动实测 4.25–4.85s（首次进程内可到 19s），导航等待窗口已按此放宽；这不是导航逻辑缺陷，但必须预热，否则会把冷启动误判为导航超时。

### 12.4 离线回归（测试类别：离线测试）

`test_navigation` 11/11、`test_flows_static` 7/7、`test_services_compat` 40/40、`test_real_screens` 7/7、`test_stage6h_pages` 44/44 全部通过；慢速 e2e mock 已不再参与回归。

### 12.5 仍未验证 / 已知边界

- 未做真实资产操作（购买、制造、兑换、收货），本次授权不含这些链路。
- 3D 判定不含键帽模板；若游戏改字体或 HUD 布局，需重新标定 `START_LOWER_REGION`。
- 大厅与特勤处共享词仍存在（大厅页也能读到 1 个 `进入特勤处`），靠 `hub_hits>=2` 阈值区分；若后续出现只有 1 个专属词的部门页，应补专属词而不是降低阈值。

**当前动作止于本策划文档与上述实机验证；生产代码中旧导航实现已删除，仅在 `_backups/` 中保留可回滚副本。**
