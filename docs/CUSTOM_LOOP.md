# 自定义常驻循环（custom_loop / reconcile / loop_plan / guard）

2026-11-22 新增。解决的是"程序关掉，生意还在走"的问题：制造是游戏内计时，
真正会断的只有两件事——**到点没人领**、**到窗口没人卖**。所以这里把"该在什么时候
做什么"写在磁盘上，进程只是执行器。

---

## 一、四个东西

| 文件 | 作用 | 会不会点界面 |
|---|---|---|
| `src/dfauto/reconcile.py` | 对账：读槽位/交易行/材料，和账本比，给裁决 | 只读（领取可选） |
| `src/dfauto/loop_plan.py` | 排程：把现实+意愿换算成待办时刻表 | 不点 |
| `src/dfauto/loop_lock.py` | 单实例锁 + 提交幂等日志（写前日志） | 不点 |
| `src/dfauto/resident.py` | 循环本体：对账→执行→排程→睡（**GUI 按钮与命令行共用同一份**） | 会点 |
| `tools/custom_loop.py` | 命令行薄壳：解析参数后交给 `resident.run_resident` | 不点 |
| `tools/dfauto_guard.py` | 看护：心跳判死、重启、预算 | 只拉进程 |

**两条入口，同一段代码**：

* GUI：底部「常驻循环」按钮 → 读你在「自定义制造层 / 自定义售卖」页填的数据 →
  一圈接一圈跑到你点「停止循环」或 F12。与「开始自动制造 (F9)」互斥（F9 跑完计划就
  结束，循环不会自己结束）。
* 命令行：`python tools/custom_loop.py [--until HH:MM]`，用于无界面/看护进程场景。

2026-11-23 之前循环只在 `tools/custom_loop.py` 里，GUI 只能跑一次性的 Supervisor
任务。用户要的是「在客户端填数据、点一下就整夜跑」，所以把本体搬进了包内
（`resident.py`），命令行留薄壳——否则两边各写一份，对账口径必然走偏。

数据都在 `data/loop/`：

```
schedule.json   几点该做什么（进程关了也留着）
ledger.json     在制批次 / 挂单 / 材料推演 / 收支
status.json     pid + 阶段 + 心跳 + 上次是否干净退出
commit.json     每次提交的写前日志（doing/done/failed/unknown）
owner.json      谁在操作游戏窗口（单实例锁）
meta.json       上次完整对账时间、计划指纹
```

---

## 二、试跑顺序（建议照这个走两遍）

### 第 1 步：只看排程，不碰游戏

```bash
cd D:/DELL/Documents/DFAuto
PYTHONPATH=src .venv/Scripts/python.exe -m dfauto.loop_plan --no-window
```

打印"未来会排哪些待办"。此时还没写盘。加 `--write` 才写入 `schedule.json`。

### 第 2 步：演练一轮（真读界面，绝不提交）

```bash
PYTHONPATH=src .venv/Scripts/python.exe tools/custom_loop.py --once --rehearse
```

它会：进特勤处读四个槽位 → 进交易行读售位/挂单/余额 → 对账纠偏 → **先重排程** →
打印本轮到期的待办并执行（演练下每个提交点都停手）→ 退出。

顺序是先排程再执行，所以"现在该做"永远是按当前现实算出来的，不会拿上一轮的
过期条目去执行。**演练不会领取 / 上架 / 开工**（每个提交点都传了 rehearse），
它只做定位与核对，因此也顺带告诉你"某个格子里现在到底有没有货"。

看三件事：
- `对账完成：裁决=...` 是否和你在游戏里看到的一致
- `到期待办 N 条` 是否符合预期
- 有没有 `对账备注` / `排程备注` 里的警告

### 第 3 步：实跑一轮

```bash
PYTHONPATH=src .venv/Scripts/python.exe tools/custom_loop.py --once
```

这一轮会真的领取/上架/开工。跑完 `Ctrl+C` 或等它自己退出。

### 第 4 步：常驻（手动停）

```bash
PYTHONPATH=src .venv/Scripts/python.exe tools/custom_loop.py
```

按 **F12** 停（走正常退出，会标记 `clean=true`）；直接关窗口算"非正常中断"，
下次启动会先对账再动手。切出游戏超过 15 秒会自动暂停点击，回到游戏 20 秒后接上。

### 第 5 步：带看护（无人值守）

```bash
PYTHONPATH=src .venv/Scripts/python.exe tools/dfauto_guard.py
```

看护按心跳判死（默认 180 秒没心跳）+ 预算重启（3 次/小时、10 次/天）。
主进程退出码 **3** 表示"需要人工"（对账 hold / 提交结果不明 / 验证码 / 维护），
看护**不会**重启它。

> 注意：GUI 和 `custom_loop` 不能同时跑（都点同一个窗口）。两边都做了互斥：
> `custom_loop` 启动时抢 `data/loop/owner.json`，抢不到会打印占用者并退出（退出码 2）；
> GUI 点「开始自动」时也会抢同一把锁，抢不到会提示"游戏窗口正被占用"并拒绝启动。
> GUI 运行期间每秒续心跳，停止后 1 秒内释放。

---

## 三、配置（`config.yaml` 的 `loop:` 段）

```yaml
loop:
  idle_seconds: 1800             # 只有"一条待办都没有"时才按这个间隔空转
  sleep_to_next: true            # 有待办直接睡到那件事（不切碎轮询）
  claim_delay_seconds: 120       # 完工后等 2 分钟再领
  check_interval_seconds: 21600  # 挂单/余额核对（6h）
  full_reconcile_seconds: 21600  # 完整对账（6h）；每次启动强制做一次
  yield_when_unfocused: true     # 游戏失焦 15s 暂停点击
  auto_sell: true                # 按 custom_sell_list.json 自动上架
  fail_limit: 0                  # 0=永不放弃（6h 内持续尝试）；>0 才彻底暂停
  fail_window_hours: 6
  fail_backoff_minutes: 10       # 连败 n 次 → 等 n×10 分钟，封顶 60
  fail_backoff_max_minutes: 60
  keep_batches: {}               # ★默认空=不自动开工
  max_batches_per_day: 4         # 每设施每天最多开工批次
```

**睡眠（2026-11-24）**：有待办时直接睡到那件事，8 小时的制造周期不再每 10 分钟
空醒一次；睡眠期间 F12 / 让位仍按 2 秒判定，`data/custom_*` 三个文件变动会在
60 秒内被发现并提前醒来重排。只有"无待办"（例如全部失败记录还在退避窗口内）
才用 `idle_seconds` 空转。**有失败记录时不睡到远处**：退避时刻是重排时换算的，
睡过去等于永不重试，所以先按 `fail_backoff_minutes`（默认 10 分钟）醒来排一次，
把重试时刻写成待办；之后直接睡到那条，不再空醒。

**`keep_batches` 是"要不要自己继续造"的总开关。** 留空 = 循环只做领取和售卖，
永远不主动买料/开新批次（安全）。要它自己续产就写：

```yaml
  keep_batches:
    工作台: 1
    防具台: 1
```

含义是"该设施最多保持 1 批在制"：槽位空了、账本没有在制、当天未超上限、
且处于开工窗口时，才会排一条 `craft`（材料不够会先排买入，仍受价格上限约束）。

---

## 四、执行时的安全口径（没有新开旁路）

- 所有提交仍走 `submit_guard.authorized_action` + `ModeController`（沿用 services）；
- 每次提交前写 `commit.json`：`doing` → `done`/`failed`/`unknown`；
- 进程在提交中途死掉 → 下次启动把 `doing` 迁成 `unknown`，**对账没确认前禁止重放**；
- 对账裁决 `hold` → 本轮一个动作都不做（连领取都不做），退出码 3；
- 上架价格底线仍由 `custom_sell.min_unit_price` 控制，低于底线 `price_below_min` 不挂。
- **还在制的东西不会提前排售卖**：账本里有在制批次的物品，`sell` 会被推到
  "完工 + 领取 + 5 分钟"之后（对账认领的批次没有产物名时，按"该设施有在制"保守处理）。
- **同一目标连续失败不再"3 次就静默 6 小时"**（2026-11-24 改）：默认
  `fail_limit: 0`，6 小时内持续尝试，间隔按连败次数递增（10/20/30… 封顶 60 分钟）；
  想恢复旧行为就把 `fail_limit` 设成 3。
- **卖窗判定接了两次**：排程时把 `sell` 排到窗口时刻（`custom_sell.respect_windows:
  enforce`），真上架前 `sell_gate()` 再判一次——计划过期、游戏关过、窗口移动都不会
  在窗口外点出去；不在窗口就把条目**改回 pending 往后挪**（不算失败、不吃退避次数）。

---

## 五、怎么读结果

```bash
PYTHONPATH=src .venv/Scripts/python.exe -m dfauto.duty          # 排程/账本/上次死因
PYTHONPATH=src .venv/Scripts/python.exe -m dfauto.loop_lock     # 锁 + 结果不明的提交
```

日志在 `logs/custom_loop_<时间戳>.log`。

常见日志含义：

| 日志 | 意思 |
|---|---|
| `认领在制：防具台 实际在制，剩余 ...` | 页面报提交失败但实际开工了，已回填账本 |
| `账本在制但槽位已空：... 关闭该批次` | 已领或被取消，避免重复排产 |
| `有 N 笔提交结果不明 ... 本轮不执行任何动作` | 需要你看一眼再决定（退出码 3） |
| `提交被拦（duplicate）` | 同一笔今天已经做过，幂等拦下 |
| `游戏不在前台 15s，暂停点击` | 让位中，心跳继续，不会被看护误杀 |
| `心跳停了 Xs，判卡死，杀掉重启` | 看护动作，重启后会先对账 |

---

## 六、已知限制（如实说明）

1. **挂单不能逐单读**：现在只能判"目标卡片在不在 + 售位计数 + 余额差"，无法读每张
   订单的价格和剩余时间。所以"被压价卖掉"这种情况只能从余额看出来。
2. **材料读取依赖配方面板布局**：`read_recipe_materials` 只认行内 `持有 N` 或 `2/12`
   两种写法；认不出就返回空、**不改你手填的值**。赛季改版后需要重新校准。
3. **让位判据是"游戏不在前台"**：你在游戏里但挂机不动，它不会让位（那要靠 F12）。
4. **看护不能救这五类**：要验证码、锚点大面积失效、维护/排队、提交结果不明、
   磁盘写不进——一律停机留证。
5. **时间基准是本机时钟**：本机时间错了，窗口和完工时间都会跟着错。启动时的时钟
   偏移校验还没做（计划里是"读游戏内剩余时间 vs 本机 clock 求偏移"）。
6. **位置漂移还没有"扫描兜底"**：坐标核对失败只会退避（次数由 `loop.fail_limit`
   决定，默认 6 小时内持续尝试、间隔递增），不会自己在同容器里找。所以位置变了
   要手动更新 `data/custom_sell_list.json`。
7. **循环里没启用材料实读**：`reconcile` 支持注入 `material_reader`，但 `custom_loop`
   目前不传（读配方面板要 10~15 秒/次）。账本材料靠"买入 +、开工 −"推演，会漂；
   开工前由 Supervisor 自己的材料闸门兜底（不够就 blocked，不会造错东西）。
   想启用：把 `flows.read_recipe_materials` 包一层传进去即可。

---

## 七、四条轴 → 一条主轴（2026-11-24）

买 / 兑换 / 造 / 卖 各自只回答"我最早什么时候能做"，不负责插队。所有待办统一
投影到一条时间轴，排序键是 `(到点时刻, 优先类, 号码)`：

* **到点时刻**：由各自的约束算出（价格窗口 / 开工窗口 / 卖窗 / 依赖）
* **优先类**：`claim 0 → buy 0 → exchange 1 → craft 2 → sell 3 → check 4`
* **号码**：`data/loop/tickets.json`，第一次出现时发号，跨重启/重排不变；
  想插队就在 `custom_layer_input.json` 写 `order: ["卖:.300 BLK TTV", ...]`

一轮之内的执行顺序：**领 → 造(料已齐) → 卖 → 造(要买料) → 核对**。两个例外：
卖单到点后等超过 30 分钟 → 提到造前面；要买料的造排在卖后面（买可能失败，
不能把界面时间耗在注定失败的开工上）。

**等待不占锁**：等价格、等窗口的条目只是一个未来的时间戳，不持有线程/设施/界面，
所以一条等 6 小时的买料不会让别的活停摆。

### 上架前的仓库整理

`custom_sell.warehouse_sort: true`（默认）：每次上架前先回仓库页触发游戏自带的
「进入仓库自动整理」（`flows.visit_warehouse_sort`，约 3 秒），让物品落到稳定位置
再核对。旧链路 `automation.warehouse_sort_before_sell` 一直是同一件事，只是常驻
循环之前没接。

### 持有量：先点开图标读品名

`custom_craft.holdings_bind_by_click: true`（默认）：数字式材料栏只有 `N/M` 没有
名字，原先按图标顺序硬配——两种"需要 1"的材料换位就会读反（2026-11-24 实跑把
粉碎钳 3 读成 0，于是去买 59,863 的粉碎钳、卡死 10 小时）。现在先逐个点开图标
读卡片品名，把「第几个图标 = 哪个材料」钉死再配数字；绑不上就整条放弃、退回
手填值。GUI 点「生成计划」时会先自动跑一次这段检测（读不到不阻断生成）。


## 2026-11-24 17:12 事故：在「购买页」上按出售坐标点了 6 分钟

现象：卖单报 `not_found`，失败现场截图停在交易行**购买页**的商品卡
（无菌敷料包 / 数量 1/10 / 平均单价 50,945 / 绿色价格按钮）。

链路：
1. 卖单位置核对失败（快照格子已空）→ 走"按品名逐格找"兜底；
2. 兜底前 `custom_sell` **无条件按了一次 ESC**（想收浮层，但那时根本没浮层）
   → 出售页被退掉，落回交易行默认的「购买」页（ESC 不进日志，只能从后续现象反推）；
3. 之后 `_market_ensure('sell')` 的 `_market_tab_ready` 被购买页字样骗过返回 True，
   一次「出售」tab 都没点（历史每次都会点）；
4. 容器键 (1304,242) + 逐格 16 击全部落在购买页的价格图与商品卡上。

已修（`tests/test_market_page_guard.py` 10 条锁住）：
* `flows._market_page_kind()`：用互斥词判页（sell: 上架交易行/放回仓库/已占用上架栏位/等待上架；
  buy: 待售列表/购买数/平均单价/挂单数）；
* `_market_ensure('sell')`：已在出售页直接返回、**不再 ESC**；在购买页只点「出售」tab，
  三次切不过去就报错放弃；
* `market_sell_prepare`：判到购买页 → `wrong_page` + dump，不点任何格子；
* `market_find_item_by_form` / `custom_sell.locate_and_verify`：购买页直接拒绝；
* `custom_sell` 兜底前不再按 ESC（表单真开着时 `locate_and_verify` 内部已关）；
* `resident`：收到 `wrong_page` → **整轮停下**，剩余卖/造/核对一起推迟 10 分钟；
* 日志新增一行 `交易行页面判定：sell|buy|other`，下次实跑可直接看出站在哪一页。


## 2026-11-25 01:30 修复：核对永远不执行 / 售卖改严格窗口 / 填写存档

### 1. `check` 条目永远排到"6 小时后"（真 bug，三天没跑过一次）

现象：`schedule.json` 里 check 的到点时刻一直在跟着现在跑：
`20:28→02:28`、`22:38→04:38`、`00:39→06:39`。日志里只有 `待办 ... check`，
从来没有一条"执行核对"。

原因：`build_entries` 每轮重排都写 `at = now + check_interval`，而重排间隔
（10 分钟～几小时）永远小于周期（6 小时），于是目标时刻被无限往后推。

修法（`tests/test_check_anchor.py` 5 条锁住）：
* `Meta.last_check_ok` 落盘记住「上次真的核对成功」的时刻；
* 下一次 = 锚点 + 周期；锚点已过期（睡很久/关机）→ `now + 60s` 立刻补；
* 从未核对过 → `now + min(周期, 600s)`，10 分钟后先做一次；
* `resident` 里只有 `verdict != hold` 才算成功并回写锚点（读不准不许算过）；
* 核对失败仍走原来的 `_retry_at` 退避（10/20/30…60 分钟）。

### 2. 售卖改严格窗口，但底价闸照旧优先

`custom_sell.respect_windows: advise → enforce`（用户口径 2026-11-25）。
执行顺序没变：**先算卖窗 → 到点后仍要过 `min_unit_price` 底线**，
低于底线返回 `price_below_min`（保留库存，不算失败）。

注意配置矛盾（未改，等用户定）：`min_unit_price.战地医疗箱: 200000`，
而 2026-11-22 报价只有 **187,011** —— 按现价永远过不了这条底线。
要么把底线降到 175,000 左右，要么接受医疗箱长期"留着不卖"。

### 3. 自定义窗口填写存档（新功能）

* 新模块 `src/dfauto/ui_state.py` → `data/ui_state.json`；
* 「生成买/换/造计划」成功后自动存一份（目标 / 持有量 / 兑换 / 希望买入）；
* 「生成售卖清单文件」成功后自动存一份（含位置坐标）；
* 下次打开：三个设施的下拉默认值、数量默认值自动回填上次的；
* 想整份恢复：点 **「载入上次填写」** / **「载入上次清单」**（`data/ui_state.py` 里
  只写运行文件、不自动生成；循环在跑时直接拒绝）。

边界（防衍生 bug）：
1. 存档只写 `ui_state.json`，**永远不动** `custom_layer_input.json` /
   `custom_sell_list.json`（循环读的那两份）；
2. 不自动覆盖，恢复必须点按钮；
3. 读写异常全部吞掉，坏存档最多让默认值不对，不会卡住生成或启动；
4. `tests/test_ui_state.py` 7 条锁住以上三条 + 损坏文件 + 空存档拒绝。

### 4. 截图清理

`tools/clean_shots.py`（默认只统计，不删）：
坐标/校准类（`calib_/probe_/boot_/_grid/_slots/_diag_/_anchor/_locate/_map`）永久保留；
出错现场（`fail/miss/not_found/timeout/unknown/blocked/mismatch/wrong/price_`）留 30 天；
其余（`*_ok_*` 等）留 3 天。当前统计：853 个文件，拟删 249 个 / 110 MB。

### 5. 2026-11-25 01:50 用户六项确认后的收尾

| 问题 | 口径 | 落地 |
|---|---|---|
| 底价 | 只医疗箱设底线，TTV/背心不设 | `min_unit_price: {战地医疗箱: 175000}` |
| 收工时间 | 不设，跑到手动停 | GUI 本来就不传 deadline，无需改 |
| 截图清理 | 删 3 天外的普通截图 | 已删 200 个 / 71.6 MB，清单留档 `_shots/CLEANUP_20261125.txt` |
| 存档 | **启动时自动载入** | `ui_state.auto_restore()` + GUI `__init__` 里写回并展开目标 |
| 卖窗重试 | 窗口内每 10 分钟，直到卖出 | `loop.sell_retry_minutes: 10`；`_retry_at(..., flat=True)` |
| TTV 数量 | 全部 | `SellEntry.qty = 0`（表单可售上限） |

**自动载入的保护**（不然会出「悄悄覆盖你的改动」）：运行文件 `custom_layer_input.json`
的 mtime 比 `ui_state.json` 的 `saved_at` 新 → 说明有人手动改过 → **保留运行文件**，
日志写「运行文件比存档新，保留运行文件」；要强制恢复点「载入上次填写」
（内部 `allow_newer_running=True`）。`tests/test_ui_state.py` 4 条锁住。

**卖单退避改成固定间隔**（`flat=True`）：原来 5 次连败要等 50 分钟、封顶 60 分钟，
而卖窗常常只有 1–2 小时 → 一个窗口只能试两次。现在固定 10 分钟，
买/造/兑换仍走递增退避（不受影响）。

**`_shots` 真正的大头不是截图文件，是 `live_bus/shots`**：2281 张全屏点击录制、
1.1 GB（11-14 起）。这就是"地图实况"级别的坐标素材，**本次一张没删**。
顶层 853 个文件里坐标/校准 56、出错 427、普通 84。


## 2026-11-25 13:45 修复：假开工 / 核对永不执行 / 兑换接执行链

用户口径：Q1/Q2/Q3/Q4/Q5 全 A（等降价不追、现在改、现在重启），Q6=B（兑换接上），
并追加一条：**高级燃料 / 钛合金存量不多，兑换组数默认 0**，要用时手填。

### 1. 假开工（P1，最严重）

现象：11-25 11:31 精英防弹背心那批，`开工执行完成 {"executed":3,"done":1,"failed":1,"blocked":1}`
但日志写 `开工 背心：done=1`，账本记 8 小时在制，排程排出 `19:33 防具台 完工领取`；
而防具台 11:26 起就是 `idle`，白等 1 小时 23 分。

根因：`ExecutionRecord` 只有 `task_state`，**没有任务类型**。`resident._craft_batch`
只能数「有几条 done」——买到料（buy done）也算成功。

修法：
* `supervisor/executor.ExecutionRecord` 新增 `kind` 字段，4 处生成点填 `task.kind`；
* `_craft_batch` 只认 `kind=="craft"` 那条：它 done 才算开工成功；
  blocked/failed → commit 记 failed，reason 落盘（不再"整批成功就吞掉失败原因"）；
  unknown_hold → 记 unknown，等人工对账；
* 老记录没有 `kind` 时退回旧口径并 warn（`tests/test_craft_verdict.py` 5 条）。

### 2. 核对仍不执行（P2，我上一版没修干净）

上一版写「没锚点 → `now + 600`」，而循环睡醒周期**正好 600 秒**：
每轮重排再推 10 分钟，永远差一步。日志实证 13:14→13:23→13:33 一路往后。

修法：**到期就写 `now`**（本轮立刻进 due），只有没到期才写未来时刻；
启动对账 verdict≠hold 时回写锚点。`tests/test_check_anchor.py` 加
`test_no_anchor_checks_now` / `test_no_anchor_does_not_drift_on_replan`。
实测：13:47 演练 → 锚点写入 → 下次核对 19:49（不再滚动）。

### 3. 兑换接执行链（Q6=B）

之前：`custom_exec.build_supervisor_plan` 只吐 buy_list+slots，`plan["exchange"]`
只用来打一行日志；`resident` 开工又把 `"exchange"` 写死成 `[]`。
执行器本身一直是好的（11-21 `exchange/高级燃料 → done`），只是没人调用。

现在（三层打通）：
1. `custom_layer`：第三层新增 **保底组数**（默认 0）。`groups = min(最多组数, max(缺口组数, 保底组数))`，
   计划里带 `trigger`（`gap`=库存不够 / `base`=你填了保底）。
2. `custom_exec`：`plan["exchange"]` 转成 `buy_list` 条目 `obtain="exchange"`，
   converter 出 `TaskKind.EXCHANGE`，优先级 = 买入 + 10，`budget_cost=0`（以物换物不花钱）
   → 时间轴天然是 **买料 → 兑换 → 开工**。一次确认框只换 1 组，N 组发 N 条（上限 20）。
3. `loop_plan`：`_load_exchange_plan()` + `_attach_exchange()`——兑换只挂给
   **本批配方真的用到**它的批次，每项只挂一次；`gap` 为空（料齐不买）时只挂 `trigger=base`。
4. `resident._craft_batch`：`exchange` 从 params 传（不再写死 `[]`）。

**默认 0 的行为**：`exchange` 恒空 → `buy_list` 无 exchange 条目 → 与改动前完全一致
（等价于"兑换永不执行"）。`tests/test_exchange_wiring.py` 11 条锁住。

### 4. 界面

第三层每个兑换品新增「保底组数」输入（默认 0），存进 `custom_layer_input.json`
的 `exchange[item].base_groups`，随 `ui_state.json` 一起存档/自动载入。

### 5. 验证

* 离线套件 **303 条全过**（原 286 + 新增 17）；
* 真实界面演练 `--once --rehearse` 通过：对账 ok、锚点写入、排程 4 条、兑换 0、干净退出。


## 2026-11-25 15:00 兑换改「计划内累计」/ 第三层删除 / 售卖复盘

用户口径：兑换次数不能靠界面识别（防具台经常「开造了识别成失败、失败了识别成开始」），
也不能每批重复换；生成计划不要实机扫描；第三层的兑换明细整块删掉；买 0 也要兑换。

### 1. 兑换计数怎么确认（不再依赖界面识别）

新增 `data/loop/exchange_done.json`：

```json
{"plan_id": "1764047000", "done": {"钛合金": 1}, "blocked": {}}
```

* `plan_id` = 计划生成时刻；**重新生成计划 → id 变 → 累计账清零**；
* 挂载时 `剩余 = 计划组数 − done`，换够（剩余 ≤ 0）就不再挂；
* 计数只认**兑换任务自己的执行结果**（`kind == "exchange"` 且 `task_state == "done"`），
  与开工成败、防具台识别成什么**完全无关**——所以「开造识别成失败」不会污染次数；
* 失败/blocked 记进 `blocked`，本计划内不再挂它，避免每批去撞同一个「一键补齐」；
* `ExecutionRecord` 新增 `subject`（物品名），否则只知道「有一条兑换」，不知道换的是哪一项。

### 2. 第三层删除，兑换自动推导

界面上「持有 / 最多组数 / 保底组数 / 每组材料持有」全部删除，改为一行说明。
新增 `custom_layer.derive_exchange(rows)`：目标配方里出现兑换品 → 自动建条目，
`hold` 取第二层你填的同名持有（参考记录），`max_groups = 0`（不设上限），
兑换料按需求全额进买入清单（仍受价格上限约束）。

### 3. 生成计划不再实机扫描

`_custom_generate` 去掉了「生成前先自动检测持有量」。原因：正在制造时材料不可见，
会被读成 0；防具台的状态还经常读反，计划跟着错。现在只用你填的「持有」算缺口，
真实库存交给循环启动时的 full 对账校正；要读真实值仍可手动点「读当前设施持有量」。

### 4. 买 0 也要兑换（顺手修掉「又换又买」）

* `resident._craft_batch` 去掉了 `if buy else []`——买 0 也把兑换带进批次；
* `_attach_exchange` 不再用「本批有没有买入」当开关；
* 新增 `_exchange_output()`：先把兑换定下来，再按「兑换能拿到多少」重算材料缺口。
  否则会出现「换 4 个钛合金 + 又去交易行买 1 个」的重复采购（实测复现并修掉）。

实跑验证（临时数据，已恢复）：
```
首轮: 买入 [原木木板1] | 兑换 [{钛合金,1}]     ← 钛合金缺口被 4 个产出覆盖，不买
记账后: 兑换 []                                  ← 换够即停
```

### 5. 售卖为什么没执行（复盘，不是排序问题）

| 事实 | 数据 |
|---|---|
| 排程快照时间 | `schedule.json` 13:50:36 |
| 售卖清单写入时间 | `custom_sell_list.json` **14:12:11** |
| 昨晚 22:28 启动时清单 | 空（11-24 19:00 为防误卖清空过） |
| 排程里的 sell | **0 条**（pending 只有 19:49 的 claim + check） |

结论：**不是被排序挤掉，是当时根本没有卖单可排**。`execute_due` 的顺序是
领 → 造(料齐) → 卖 → 造(要买料) → 核对，卖在中间，还有 30 分钟「等太久自动提级」
（`SELL_AGE_PROMOTE`），不存在被开工长期压住。

现在用真实数据重算：4 条卖单，医疗箱 16:50、TTV/背心/维修包次日 03:50
（`respect_windows: enforce`）。**但坐标有问题**：背心是 `主仓库 row0/col0`
（全 0 默认值），上架必然 `not_found`；TTV `拓展箱1 row1/col0` 也要核对。

## 2026-11-25 下午第二版：3 倍备料 + 兑换料填写回到第二层

用户口径原文要点：
1. 「生产一次需要 n，则购买后应该达到 3n；识别到有 m 个则买 3n−m；3n−m ≤ 0 就不买」；
2. 「白天价格不通过 → 通过历次对账持续更新 3n−m（m 会变）」；
3. 「兑换品 m ≤ 4 时，把兑换材料纳入购买清单，各买一个」；
4. 「把兑换材料的填写加回来，放在第二层兑换品那一行右侧」；
5. 「不做实机扫描，先用我填的持有当参考」。

### 代码落点

| 位置 | 改动 |
|---|---|
| `custom_layer.RESERVE_MULT = 3` | 目标库存 = 3 × 单批需求 |
| `custom_layer.EXCHANGE_TRIGGER_HOLD = 4` | 兑换品持有 ≤4 → 至少换 1 组 |
| `custom_layer.EXCHANGE_MAX_GROUPS = 20` | 单计划单品种兑换上限（游戏限购） |
| `build_custom_plan` | 普通材料 `3n−m`；兑换品 `3n−m` 折组，≤4 保 1 组；兑换料按组数买差额 |
| `LayerInput.reserve_mult` | 计划里带上倍数，便于核对 |
| `derive_exchange(rows, exchange_mats)` | 兑换材料持有量从界面传进来（不再恒为 0） |
| `load_input` | 补读 `buy_overrides` / `reserve_mult`（旧版「载入上次填写」会丢掉手填买入数量） |
| `loop_plan._material_gap(..., reserve_mult=3)` | 排程补料也按 3n；`config.loop.reserve_mult` 可调 |
| `resident._gap_with_holdings(..., reserve_mult=)` | 开工前实读持有量也用 3n；**兑换品不再进买入清单** |
| `gui._collect_cl_ui()` | 生成 / 自动存档共用同一份「读界面」逻辑 |
| `gui._cl_autosave()` | 输入停顿 1.5 秒自动落盘，重启能原样回填 |

### 「填 1 显示 0」的根因

* 旧版填写**只存在内存**，只有点「生成计划」才写 `custom_layer_input.json`；
  中途重启 → 全变 0（`ui_state` 里那份快照的 targets 也是空的，回填不了）。
* 旧版 `custom_layer.load_input()` 不读 `buy_overrides`，「载入上次填写」后
  手填的「希望买入」会静默丢失。

现在：任何持有 / 兑换料输入改动 → 1.5 秒后自动写运行文件 + 快照；
`_collect_cl_ui` 是唯一读取入口，生成与存档不可能再读成两个值。
行内还直接打印算式：`备 3 − 有 1 = 买 2`，不用自己猜。

### 实机口径核对（离屏 GUI 冒烟，2026-11-25 16:2x）

目标 `.300 BLK TTV`，填高级燃料持有 1、挂耳咖啡持有 1：
```
行内提示: 换 1 组（得 4）
买入: 海盗弯刀 ×1（挂耳咖啡已有 1，不买）、航天冷却剂 ×3（3×1−0）
兑换: 高级燃料 1 组（trigger=gap：3n=3 − 1 = 2 → ceil(2/4)=1）
```
即「清单会安排买用户所没有的」。

## 2026-11-25 傍晚第三版：兑换只看存量 + 兑换料进采购单 + 演练不计数

用户口径（原文要点）：
1. 「兑换品按存有个数记：达到 4 个则不管；少于 4 则在下一批买入里增加相应材料」；
2. 「兑换时增加了也不管」；「兑换上限不管」；
3. 「兑换失败照旧执行，直到生产端识别到兑换物品不足、加入采购订单，在买入的
   执行过程中自然达成兑换」；
4. 「普通材料 3n，兑换品 1n」。

### 代码落点

| 位置 | 改动 |
|---|---|
| `custom_layer.build_custom_plan` | 兑换品**不再乘 3**：`groups = 1 if 存量 < 4 else 0`；`max_groups` 不再截断 |
| 同上 | 存量+兑换仍不够需求时写一条风险（不偷偷多换） |
| `loop_plan._material_gap` | 跳过 `EXCHANGE_ITEMS`：兑换品永不进交易行买入 |
| `loop_plan._exchange_material_gap`（新） | 本批兑换要用的**兑换料**缺口 |
| `loop_plan._merge_gaps`（新） | 把两份缺口按材料名合并进 `params.buy` |
| `loop_plan._load_exchange_plan` | `blocked` 只记原因，**不再拦截重试**（每轮都试） |
| `resident._run_crafts` | 演练（`--rehearse`）落 `skipped` 而不是 `failed` |

### 18:43 演练踩到的坑（已修）

`--once --rehearse` 把两条 craft 记成 `failed`，`recent_failures` 当成真实连败：
实跑首轮直接被退避 14 分钟；再演一次就撞 `fail_limit=3` 停 6 小时。
现在演练只落 `skipped`，并已把 18:48:09 那两条假失败清回 `skipped`。

### 18:48 实跑首轮（真机）

```
排程 5 条：craft 背心(兑钛合金1组) / craft TTV(兑高级燃料1组) / claim 制药台 19:49
          / check 00:54 / sell 重型突击背心 03:54
买入：航天冷却剂×3、盒装挂耳咖啡×1、海盗弯刀×1
      原木木板×3、高出力粉碎钳×2、可编程处理器×1、清新橘味能量凝胶×1
```
即「兑换料已经进采购单，不必等一键补齐」。

### 19:23 背心"材料不足却开造成功"的排查（未结案，证据在此）

事实链：
1. 实读 `{'钛合金': 1, '粉碎钳': 1, '原木木板': 1}`；配方表钛合金需要 2；
2. `parse_material_fractions` 会核 **需要列**（need 必须等于配方用量）→ 读数自洽，
   所以"需要 2" 没错；
3. 实际只买了原木木板×2（成交）、粉碎钳×2（交易行搜到条目未成交），
   **没买钛合金**（`_gap_with_holdings` 已排除兑换品）；
4. `exchange_done.json` 里钛合金既不在 done 也不在 blocked → 兑换任务是
   `unknown_hold`（提交了、结果既没核对成功也没判失败）；
5. 但 19:23:45 点「生产」成功、19:50 槽位显示 working(27208s) —— 确实开造了。

两种解释，二选一：
* A. 兑换其实**执行成功**了（1+4=5），只是结果没落账 → 累计账不知道，下批还会再换一组；
* B. 实读把持有读小了（真实 2/2 读成 1/2）→ 多买了原木木板/粉碎钳。

判定方法：下一次开造前看实读钛合金：≥5 走 A，=2 走 B。
待修：兑换任务结果 unknown 时，回读一次该兑换品「持有」，比开工前多 ≥ 每组产出
就按成功落账（否则永远重复换）。

## 2026-11-25 夜：兑换为什么"买完不换"（两个真实断点）

用户观察：「实际查看发现并没有在购买之后执行兑换」+「钛合金料够却没换」。
查日志（`logs/custom_loop_live2.txt`）+ 监督层 journal 得两条独立原因。

### 断点 1：兑换任务的排队优先级写反了

`converter.py` 里兑换写的是 `priority=_BUY_PRIORITY + 10`（900010），买入是 900000。
队列按 **`-priority` 降序**（`queue.claim_next`），所以**兑换排在买入之前**。

实测 20:26 那轮的时间线：
```
20:26:01 部门→军需处→医疗部门→收集品→dept_detail_for_action   ← 兑换先跑
20:26:26 交易行 → 3 笔买入（全部 blocked）
20:28:40 工作台 → 开造（blocked：缺料）
```
兑换跑的时候兑换料还没买，按钮是「一键补齐」→ blocked；等买入买完，兑换任务已经结束
不会回头。注释里写的「买料 → 兑换 → 开工」与实际行为正好相反。

修：`_EXCHANGE_PRIORITY = _BUY_PRIORITY - 10`（899990），固定
**买入 900000 > 兑换 899990 > 制造 score×1000**。回归测试
`test_custom_exec.test_exchange_runs_after_buy_before_craft`。

### 断点 2：兑换被绑在「本轮要开工的批次」上，宿主在制就整段消失

`_attach_exchange` 只在 craft 循环内调用。钛合金是给背心用的，而背心 19:23 已开工，
本轮 `working_cnt >= want` 直接 continue → 没有背心 craft 条目 → 钛合金没人认领
→ 兑换消失，累计账里既没 done 也没 blocked（用户看到的就是"料够却不换"）。

修：`build_entries` 末尾新增「计划级兑换」兜底——没被任何 craft 认领的剩余组数
补成独立 `action="exchange"` 条目，带自己的兑换料买入（`_exchange_material_gap`），
并给 **flat 10 分钟退避**（不递增；也不能 at=now，否则 next_wake 立刻返回、循环空转忙跑）。
执行侧新增 `resident._run_exchanges`（走同一个 supervisor 队列，所以仍是先买后换）。
回归测试 `tests/test_plan_level_exchange.py`（4 条）。

### 断点 3（连带）：买入全部被价格上限挡住

journal 原文：
```
21:44:23 buy 可编程处理器      blocked 单价 79449 超过上限 74177
21:46:12 buy 清新橘味能量凝胶   blocked 单价 49306 超过上限 44288
20:27:04 buy 航天冷却剂        blocked 单价 496998 超过上限 389388
20:27:46 buy 盒装挂耳咖啡      blocked 单价 377022 超过上限 352264
20:28:28 buy 海盗弯刀          blocked 单价 46507 超过上限 30472
```
上限是「4 天最低价邻域均值」。用户口径（2026-11-25 夜）：**不放，等价格回落**。
所以买入 blocked 是预期行为；兑换仍会尝试——仓库里常有平时捡回来的料。

### 断点 4（连带）：兑换结果 unknown 会每轮重复换

21:47 那轮点了「确认」，但成功弹窗没抓到、按钮也没从「兑换」翻成「一键补齐」
→ `unknown_hold` → 旧逻辑不记账 → 下一轮又发一次兑换（4 → 9 → 13 越换越多）。
修：`_record_exchanges` 对 `unknown_hold` 按「已换 1 组」乐观记账并打 warn，
条目状态记 done（不再重复发）。真没换成时下一批会被「材料不足」拦住，重新生成计划即可。

### 断点 5：启动对账把交易行当成总览页 → 退出 code=3

21:21 那次 `scan_home_slots` 读到 4 个 unknown：分类器被交易行顶部导航条里的
「特勤处」三个字骗了，判成 SPECOPS_HUB，于是不导航、直接 OCR 交易行页面。
修：`scan_home_slots` 增加**设施名命中数**兜底（真总览页至少认出 2 个设施名），
不够就 ESC 后退重认，最多 2 次。

### 22:15 实跑验证（链路已通）

```
22:09:23 到期待办 1 条：exchange(钛合金×1组，含 2 项买入)
22:11~22:13 交易行买 可编程处理器 / 清新橘味能量凝胶 → 均 blocked（价格）
22:14:24 部门 → 军需处 → 医疗部门 → 收集品 → dept_detail_for_action
22:15:02 dept_buy → 22:15:12 确认
22:15:29 兑换执行完成：{"done": 1, "blocked": 2}
22:15:29 兑换成功并入账：钛合金（本计划内不再重复换）
exchange_done.json: {"plan_id":"1795612723","done":{"钛合金":1},"blocked":{}}
```
即「买入被价格挡住，但兑换照样执行并成功」——正对用户口径
「我玩游戏捡回来一些材料足够兑换」。

## 2026-11-25 夜（23:56 后）：兑换改回「伴随买」，删掉 20 分钟独立节奏

用户原话：「你为什么老要我改编原来没有出相关问题的设置，就比如说现在的兑换间隔，
之前一直设置的附属买，什么时候买就什么时候兑换…把兑换改回伴随买。」

是我把「兑换什么时候做」当成了一个可以单独调的参数，才造出 `EXCHANGE_RETRY_MIN`
（10 分钟 → 20 分钟）这种特例。**兑换从来不是独立任务，是买入的附属步骤**，
没有自己的节奏可调。改动：

1. 删除 `EXCHANGE_RETRY_MIN`。计划级兑换条目的 `at` 不再固定 `now` + flat 退避，
   而是**对齐同一批开工/买入的时刻**：
   - 本轮有 craft 条目（会买料）→ `at = min(craft.at)`，那一轮买完立刻换；
   - 本轮没有任何开工批次（料齐 / 宿主在制）→ `at = now`，没有"买"可伴随，直接换。
2. 失败退避回到全局那套（`fail_backoff_minutes`，连败递增 10→20→30…封顶 60 分钟），
   与领取 / 开工 / 核对的规则完全一致，不再给兑换开小灶。
3. `_run_exchanges` 异常落 `failed`（原 `skipped`）：`at=now` 的场合不记失败就没有
   退避，下一轮会在原地再跑一遍，变成空转忙跑。
4. 执行链不变：仍然是 `买入(900000) → 兑换(899990) → 制造`，同一个 runtime 内
   "买完就换"；`execute_due` 里兑换依旧排在开工之前（避免开工撞缺料 blocked）。

回归：`tests/test_plan_level_exchange.py` 6 条（新增
`test_exchange_follows_batch_time` / `test_exchange_waits_at_now_when_nothing_to_buy`，
旧的「固定 20 分钟」断言删除）；全套 332 条通过。
