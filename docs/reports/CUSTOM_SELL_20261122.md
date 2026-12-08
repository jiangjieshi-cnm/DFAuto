# 自定义售卖界面与核对上架链路（2026-11-22）

## 需求（用户拍板三项）
1. 实现范围：**界面 + 清单 + 核对上架**（不做纯位置直接卖）
2. 坐标术语：**横排=列(1-9)、竖排=行**，客户端写明注释
3. 列表范围：**仅三分类可制造物品**（不纳入收集品/兑换材料）

## 一、界面（GUI 第三个 Notebook 标签「自定义售卖」）
- 三栏目：子弹 / 护甲 / 药材，条目数 74 / 42 / 13。
- 分类依据：`recipes_oss.json` 的 `output_category`（ammo / protect / props），
  不用名字关键词猜（关键词法会把背包、枪、瞄具混进来）。
- 可搜索下拉：可编辑 Entry + 常驻 Listbox，**默认收起**，输入 4/4.6 等前缀实时过滤；
  - `custom_sell.search()`：前缀匹配严格优先于包含匹配，组内顶置优先。
    实测 `"4.6"`→4.6x30mm AP SX/FMJ/Subsonic 在前；`"4"`→4/0.45 开头在前。
  - 顶置 = 长期收益榜(profit_leaders 上榜次数) + zxfps 实时 price_hour 前5；
    列表项带 `[榜15]` / `[热门]` 标签。
- **顶置展开修复**：点击下拉 `<ButtonPress-1>` 后调 `_combo_scroll_top()` 把弹出
  Listbox `yview_moveto(0)`——修复此前默认选第66位「9x39mm BP」导致点开看不到顶置。
  同一修复应用到第一层制造下拉；买入下拉仅 2/3/4 三项无滚动问题。
- 位置录入：容器下拉（主仓库 / 拓展箱1-9，注释"1-9为从上往下数的拓展箱次序"）
  + 横排第__列 + 竖排第__行 + 数量(0=全部)。坐标注释写明横=列(1-9)、竖=行、
  主仓库47→51行/拓展箱8→16行、一屏8行需滚动。
- 清单输出区，仅生成不自动上架。

## 二、数据层 `src/dfauto/custom_sell.py`
- `load_sell_items()` / `pinned_names()` / `search()` / `SellItem` / `SellEntry`
- `CONTAINERS`、`COORD_NOTE`、`CONTAINER_NOTE`、`node_from_container()`
- `save_list()` / `load_list()`：`data/custom_sell_list.json` 存读闭环（已验证）
- `locate_and_verify(flows, entry)`：按 warehouse_grid 实测坐标切容器→滚动(1 notch=1行)
  →点格子→读表单标题品名核对。位置错只定位到别的格子，**品名不符绝不卖**。
- `execute_list(flows, entries, rehearse=True)`：每条先位置+品名核对，通过后走现有
  `authorized_action` + `market_sell` 定价/提交闸，不绕过安全闸；默认演练不点上架。

## 三、执行接入
- `config/config.yaml` 新增 `custom_sell: {enabled: false, rehearse: true}`——默认全关。
- `tools/full_econ_run.py` 阶段 5b2：仅当 enabled=true 时读清单并执行；默认演练。
  不并入每10分钟无人值守主循环（避免未预期自动卖）。

## 四、修复的既有 bug（2026-11-22 已从全局根治）
- `flows._name_exact` 的旧 `_name_key` 只留 `[0-9a-z]`，**纯中文名归一化为空串**，
  对完全相同/任意中文名都返回 False——原逐格核对卖中文名物品会失效。
- **全局已修**：`flows._name_key` 现保留 ASCII 字母数字 + CJK 汉字（U+4E00~9FFF），
  去符号/空白/「(全新)」后缀并小写。主售卖链 `market_find_item_by_form` 与
  `_market_sell_form_title`（旧用 `len(key)>=4` 把中文标题整行丢掉）一并受益。
  `market_open_container` 仍用子串包含（适配容器 tooltip 的占用数后缀），仅更新注释。
- custom_sell 内仍保留独立的 `_verify_name()`（基于 `_norm`），两层不共用同一函数，
  避免一侧改动牵连售卖安全链；两者对中文名/弹药名行为已一致。
- 回归测试 `tests/test_name_key.py` 10 项全过（含中文命中、空串守门、
  **.300 BLK TTV / TAC-TX / TIV 两两绝不命中** 的安全红线）；全量 54 项无回归。

## 五、验证
- py_compile 全通过；config 可解析。
- 无头 DFAutoApp：3 个 tab、三分类条目数、检索、加入清单、生成文件、下拉滚动绑定均通过。
- mock flows：locate 命中/不符分支、execute_list 演练编排通过。
- 实机截图：`docs/audit/custom_sell_collapsed_20261122.png`（收起态，三栏无遮挡）、
  `custom_sell_ui_20261122.png`（展开检索 4.6 + 顶置标签）。
- 测试清单文件已清理，临时截图脚本已删除，临时 GUI 进程已关闭。
