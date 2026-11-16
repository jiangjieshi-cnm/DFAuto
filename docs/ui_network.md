# 游戏 UI 逻辑路径网（地图）v2

> 目标：把游戏内「非对局界面」建成一张可执行的网——知道去哪、按记忆坐标连点过去；走错/卡死能自动回大厅重来。
> 数据驱动，全部坐标来自**实机点击采集**（每次点击都带截图证据，存 `_shots/live_bus/shots/`）。

## 1. 逻辑分层

| 层 | 界面 | 节点（ui_network.json） |
|---|---|---|
| L0 | 大厅（3D，顶栏+行前备战）、开始游戏选择页 | `lobby`、`mode_select` |
| L1 | 特勤处总览、交易行（购买/出售/交易记录/弹药口径列表）、部门、军需处、第一人称特勤处（TAB） | `specops`、`tradehall_*`、`tradehall_ammo`、`ammo_*`（19 个口径）、`dept_hub`、`exchange_hub`、`specops_3d` |
| L2 | 设施详情浮层（工作台/制药台/防具台）、交易行子弹购买详情页、上架物品页、军需处收集品列表 | `facility_*`、`market_item_detail`、`market_sell_dialog`、`exchange_collect` |
| L3 | 制造页（配方列表/材料/参考价格/仓库数量/主按钮） | `craft_bullets`、`craft_pharma`、`craft_armor` |
| L4 | 一键补齐清单、收货奖励弹窗 | `autofill_dialog`、`reward_popup` |

跨域（在游戏外）：`WeGame` 启动器与游戏客户端加载由 `tools/game_boot.py` 负责（见 docs/live_experience.md 第 20 节）。

## 2. 锚点与回退机制（实测）

| 用途 | 位置/动作 | 实测证据 |
|---|---|---|
| **回退锚点** | 3D 大厅地面准星中心 **(0.526, 0.894)**：ESC×6 后点它 | 多次从交易行/制造页回大厅成功 |
| **大厅识别锚点** | 右下角「+」**(0.845, 0.978)** 或「行前备战」(0.862,0.894) | 大厅必有「行前备战」；「+」OCR 读不到时有行前备战兜底 |
| **第一人称特勤处识别锚点** | 右下角「表情」**(0.9836, 0.9085)**、底部「开始游戏」**(0.5078, 0.9129)** | 实测按 TAB 进入后 OCR 命中「表情」 |
| **大厅 ↔ 第一人称特勤处** | 按 **TAB** 互切 | 实测：TAB→表情界面；再 TAB→行前备战界面 |
| **模式选择页** | 点「前往游玩」**(0.11, 0.845)** 两次（先烽火地带卡片再前往游玩） | P0 启动模块与回退逻辑均验证 |

回退算法（`Navigator.home()`）：
1. 截图 OCR：若是大厅（行前备战/显示装备）→ 完成；
2. 若是模式选择页（烽火地带+全面战场+退出游戏）→ 点「前往游玩」×2；
3. 否则 ESC×6（每步 0.9s）→ 点准星锚点 (0.526,0.894) → 再判大厅；
4. 仍不是 → 按一次 **TAB**（处理第一人称特勤处）→ 再判；
5. 最多 4 轮；未知界面同样走 3-4 步。

## 3. 已采集的坐标库（data/ui_click_map.json）

| 部分 | 内容 | 数量 |
|---|---|---|
| 交易行子弹栏目 | 19 个口径（.357 Magnum/.45 ACP/.50 AE/12 Gauge/12.7x55mm/4.6x30mm/5.45x39mm/5.56x45mm/5.7x28mm/5.8x42mm/6.8x51mm/7.62x39mm/7.62x51mm/7.62x54r/9x19mm/9x39mm/.300 BLK/箭矢/45-70 Govt）的侧栏点击坐标 + 滚动档位 + 该口径下弹种格子（名称+点击坐标+参考价） | 19 口径 / 90+ 弹种 |
| 子弹购买详情页（采样） | 在售最低价、挂单分布图、数量滑条(1/200)、平均单价、绿色购买条（点击=立即买入，无确认弹窗） | 1 页锚点 |
| 特勤处制造页 | 工作台 35 / 制药台 15 / 防具台 37 条配方行（名称+点击坐标+滚动档），参考价格/税后价/仓库数量/材料格/右下拉满/主按钮坐标 | 3 设施 |
| 特勤处总览 | 设施卡片坐标（技术中心/工作台/仓库/指挥中心/训练中心/靶场/制药台/防具台/潜水中心/收藏室/洗消舱/进入特勤处） | 1 页 |
| 部门/军需处 | 部门页 tabs、军需处兑换货架分类网格、某部门收集品列表（价格/限购） | 3 页 |

> 坐标口径：**归一化 0~1**（客户区 960×540 固定），运行时按客户区尺寸换算屏幕像素；窗口位置可变不影响。
> 滚动：左栏口径列表以「先滚到顶（wheel +20）→ 再 wheel(-3) × scroll_steps → 按 OCR 找到口径行点击」执行，不依赖固定坐标。

## 4. 怎么用

```bash
# 定位当前界面
python tools/ui_go.py locate
# 回大厅（ESC×6+锚点，自动处理 TAB/模式页）
python tools/ui_go.py home
# 按路径网前往任意节点（BFS 最短路 + 每步校验 + 失败回退）
python tools/ui_go.py goto specops
python tools/ui_go.py goto craft_bullets
# 打开某个子弹的购买界面（口径 → 弹种 → 详情页）
python tools/ui_go.py bullet ".300 BLK" ".300 BLK TTV"
# 打开某个设施的制造页
python tools/ui_go.py craft bullets
# 全链路自测（含回退与 TAB）
python tools/ui_go.py demo
```

代码入口：`src/dfauto/uinav.py`
- `Navigator.locate()` → (节点名, 命中数)
- `Navigator.goto(target)` → BFS 路径执行，失败自动 `home()` 重试
- `Navigator.open_bullet(口径, 弹种)` → 一步到购买详情页
- `Navigator.goto_craft(设施)` / `click_recipe(名字)`
- 执行层 `AgentIO` 走提权代理（`tools/live_agent.py` 文件总线），因为普通权限进程的 SendInput 会被游戏丢弃。

## 5. 采集工具（可增量重采）

| 工具 | 作用 |
|---|---|
| `tools/ui_survey.py ammo` | 交易行-购买-弹药：19 口径 + 弹种格子全量采集 |
| `tools/ui_survey.py detail` | 采样一次子弹购买详情页锚点 |
| `tools/ui_survey.py specops` | 特勤处总览 / 3D 特勤处（TAB）/ 三设施制造页配方 |
| `tools/probe_anchors.py` | 大厅「+」/ 第一人称「表情」锚点 + TAB 互切验证 |
| `tools/survey_dept.py` / `survey_exchange.py` | 部门页、军需处兑换货架、部门收集品列表 |
| `tools/consolidate_map.py` | 合并补锚点、配方去重 |
| `tools/generate_network.py` | 由坐标库生成 `data/ui_network.json`（节点+边） |

## 6. 实机验证结果（2026-11-15 02:57，证据 `_shots/ui_go_demo.log` 与 `_shots/live_bus/shots/`）

| 用例 | 结果 |
|---|---|
| `home()` 回大厅（含 ESC×6+锚点、模式页处理、TAB 兜底） | ✓ |
| 大厅 → 交易行（自动接受上次子页） | ✓ |
| 交易行 → 弹药（口径列表） | ✓ |
| `open_bullet(".300 BLK", ".300 BLK TTV")` → 购买详情页 | ✓ |
| 详情页 → 回大厅 | ✓ |
| 大厅 → 特勤处 → 工作台 → 制造页（L0→L1→L2→L3） | ✓ |
| 制造页 → 回大厅（L3→L0） | ✓ |
| 大厅 TAB → 第一人称特勤处（L1）→ TAB 回大厅 | ✓ |

网络规模：**22 节点 / 43 边**（口径与弹种不再逐一口径建节点，改为 `bullet_catalog` 参数化：19 口径×8 弹种）。
节点识别支持 `signature / min_hits / priority / require / negative` 五要素，避免「开始游戏」「mm」等通用词误判。

## 7. 已知限制 / 待补

1. **上架物品页**（L2，`market_sell_dialog`）只沿用历史实测坐标，尚未纳入本次自动采集；出售选择可能是「勾选框/拖拽框选」（内存分析发现 `WBP_ItemDetailCheckBox` / `WVP_Common_DragSelectedBox`），需实机再验证一次上架流程。
2. **军需处兑换**：已定位到「部门→军需处→研发部门→材料箱/收集品」有可编程处理器；「高级燃料/钛合金」兑换入口位置待确认（可能在后勤部门或军需处其他分类）。
3. 交易行弹药网格若某口径弹种超过 9 个需滚动网格，当前只记录首屏 8 个（.300 BLK TTV 在首屏）。
4. 游戏 UI 更新后需重采：`ui_survey.py ammo/detail/specops` → `consolidate_map.py` → `generate_network.py`。
