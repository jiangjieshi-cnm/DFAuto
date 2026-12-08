# DFAuto 遗留大模块代码质量 / 效率审计（只读）

- 审计日期：2026-11-15
- 审计范围：`src/dfauto/` 下 9 个较大的遗留模块（flows / planner / gui / app / automation / session / safety / ammo / models），以及为判断重复实现而抽查的相邻模块（anchors / ocr / winio / fastio / uinav / sellflow / config）。
- 审计方式：**纯静态只读**。未修改任何代码，未运行游戏、未发送任何鼠标键盘输入，未执行会打开窗口的 e2e 测试。证据全部来自源码阅读 + `Select-String` / `grep` / 文件统计。
- 行号基准：按 UTF-8 文本 `splitlines` 计数（与编辑器/`Select-String` 一致）。注意：任务书里给的行数（如 gui.py 1587、flows.py 1175）与当前代码不一致，说明目标模块在任务书编写后仍有改动；本报告一律以**当前文件**为准。

## 0. 文件规模（当前实际）

| 文件 | 实际行数 | 任务书行数 | 主要职责 |
|---|---:|---:|---|
| `src/dfauto/gui.py` | 1754 | 1587 | tkinter 主界面、线程/事件泵、行情/计划/探针/录制/自动化按钮 |
| `src/dfauto/planner.py` | 1425 | 1317 | 配方/兑换加载、利润测算、报告渲染、行情拉取（CLI） |
| `src/dfauto/flows.py` | 1257 | 1175 | 游戏内高层流程（大厅→特勤处→制造→领取；部门；交易行） |
| `src/dfauto/safety.py` | 447 | 382 | 限频/花费上限/急停/干跑/全局热键 |
| `src/dfauto/app.py` | 422 | 364 | 入口、自检、CLI（--plan/--selftest） |
| `src/dfauto/session.py` | 359 | 317 | 截图/OCR 缓存/界面分类/拟人化键鼠 |
| `src/dfauto/automation.py` | 341 | 316 | 后台自动化主循环、失败保护、交易行可选钩子 |
| `src/dfauto/ammo.py` | 238 | 208 | 弹药口径 + 弹种严格匹配 |
| `src/dfauto/models.py` | 94 | 76 | Plan/ItemQuote/Material 等纯数据模型 |

---

## 1. 重复截图 / 重复 OCR / 重复初始化

### 1.1 调用点统计（9 个被审文件，`Ocr.read` 为类名限定写法，实际引擎调用见 `ocr.read` 列）

| 文件 | `Ocr(` | `RapidOCR(` | `ocr.read` | `self.ocr.` | `self.s.read(` | `read(force=True)` | `shot(` | `cap(` | `screenshot` | `grab(` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| flows.py | 0 | 0 | 0 | 20 | 28 | **26** | 0 | 0 | 1 | 0 |
| planner.py | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| gui.py | **1** | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| app.py | **1** | 0 | **1** | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| automation.py | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| session.py | **1** | 0 | **2** | 6 | 0 | 2 | 4 | 0 | 1 | 0 |
| safety.py | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| ammo.py | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| models.py | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

说明：
- 被审 9 个文件中**没有** `RapidOCR(`、`cap(`、`grab(`。`RapidOCR(` 只出现在 `src/dfauto/ocr.py:113`、`src/dfauto/fastio.py:42-46` 和 tools 脚本中。
- 产品主路径的截图/OCR 已收敛到 `GameSession`（`session.py:118` 的 `shot()`、`session.py:135` 的 `read()`），这是目前代码里做得最好的部分（帧缓存 + 1.5s 过期 + ROI 不污染整帧缓存，`session.py:143-151`）。
- `shot(` 的真实调用全部在 `session.py`：`session.py:118`（定义）、`session.py:144`、`session.py:315`；按纯字符串匹配 flows.py 会因 `screenshot(` 子串产生 1 次伪命中（`flows.py:115`），实际调用为 0。

### 1.2 典型重复模式（全部带证据）

**模式 A：GUI 每点一次「识别当前界面」就新建一整套 GameSession + OCR 引擎；预热用的引擎被直接丢弃。**
- `gui.py:1170`：`Ocr().read(np.full(...))` —— `_warmup_async` 新建一个 `Ocr` 实例，只为预热，随后引用即丢失。
- `gui.py:1195`：`session = GameSession(cfg, dry_run=True)` —— 每次点「识别当前界面」都新建 `GameSession`。
- `session.py:51`：`self.ocr = ocr or Ocr()` —— 新 `GameSession` 又新建一个 `Ocr`。
- `ocr.py:107-114`：`Ocr._ensure()` 里 `self._engine = RapidOCR(**kw)`，**没有全局单例/缓存**，每个 `Ocr` 实例首次识别才加载模型；`ocr.py:4` 注释自述“模型只加载一次…首次约 0.7s”。
- 结论：`gui.py:1170` 的预热对 `gui.py:1195/1201` 的探针**毫无帮助**（不是同一个引擎对象），探针首次点击仍要付一次模型加载成本；直接构造点为 `gui.py:1170`、`app.py:161`，另有 1 个间接构造点 `session.py:51`，被 `automation.py:146` 与 `gui.py:1195` 两处触发。
- 另外 `app.py:161` 的 `Ocr()` 属于一次性自检（`--selftest`），可接受，但同样会重复加载引擎。

**模式 B：同一条流程链里多次强制重截图。**
- `flows.py:353-390` `action_kind()`：先 ROI 强制重截 `flows.py:367`（`read(force=True, roi=..., scale=2.0)`），未命中再整帧强制重截 `flows.py:373`（`read(force=True)`）——一次按钮识别最多 2 次截图 + 2 次 OCR。
- `flows.py:444-458` `_verify_started()`：`while time.time() < deadline` 循环里，每轮先 `flows.py:451` 一次 action_roi 强制截图/OCR，再 `flows.py:454` 一次 timer_roi 强制截图/OCR；超时 3.5s、间隔 0.7s（`flows.py:444,457`），最坏 **约 10 次截图 + 10 次 OCR** 只为确认“制造是否开始”。
- `flows.py:264-266` `open_facility()`：`for _ in range(12)` 循环里每轮 `time.sleep(0.8)` + `self.s.read(force=True)`（`flows.py:265-266`）；`flows.py:229-231` `click_make_on_detail()` 也是 12 轮、每轮一次强制读。
- `flows.py:685-753` `craft_one()`：`action_kind()` 被调用于 `flows.py:694,698,708,742`，`click_action()` 自己又调一次（`flows.py:394`），而 `click_action()` 内部 `action_kind()` 又会 1-2 次强制截图 → 单件制造的最坏路径可累计 **30 次以上整帧截图/OCR**。
- 统计：`flows.py` 共 **26 处** `read(force=True)`，其中 **18 处不带 roi（整帧 OCR）**，8 处带 roi（`flows.py:178,196,211,231,266,290,373,412,476,620,634,673,820,870,929,954,1160,1223` 为整帧）。
- 每次强制截图都会走 `session.py:118-133`：如果游戏不在前台，先 `win.foreground()` + `time.sleep(0.2)`（`session.py:126`），再 `winio.capture_window_np`（`session.py:130`，整窗截图），最后才裁剪 ROI —— 即 **ROI 并不能减少截图成本**（`ocr.read` 的 roi 只是“截完再裁”，`ocr.py:139-146`）。

**模式 C：遗留的“整帧 OCR 不走 ROI”习惯仍在相邻模块大面积存在。**
- `uinav.py:45-60`：`AgentIO.cap()` 每次 `live_cli.send("cap")` 拿整窗图后 `self._ocr.read(img, scale=2.5)` **整帧 OCR**（无 ROI），且 `uinav.py:42` 每个 `AgentIO` 实例各建一个 `Ocr`。
- `fastio.py:49-65`：`_FastEngine.read()` 自己实现了一遍缩放 + RapidOCR 调用，与 `ocr.py:117-159` 的 `Ocr.read()` 功能重复（第二份 OCR 实现）。
- `fastio.py:30`：`_OCR = Ocr()` 是**死代码**（后文 5.1），模块级又白建一个包装对象。

**模式 D：重复初始化。**
- `ocr.py:103-114` 无单例；`session.py:51`、`gui.py:1170`、`app.py:161`、`fastio.py:30`、`uinav.py:42` 各自 `Ocr()`。
- `Templates()` 的懒加载是**正确示范**：`flows.py:462-464` 用 `self._tpl` 缓存，只建一次。
- `zx.get_client()` 是**正确示范**：`market/zxfps_client.py:443-450` 全局单例。

### 1.3 `AgentIO` / `FastAgentIO` / `LiveClient` / `live_cli` 实例化统计

| 标识 | 被审 9 文件中 | 全项目（src + tools，排除 research） | 位置 |
|---|---:|---:|---|
| `AgentIO(`（不含 `FastAgentIO(`） | 0 | 5 | `src/dfauto/uinav.py:87`、`tools/perf_bench.py:18`、`tools/probe_sell2.py:40`、`probe_sell3.py:40`、`probe_sell4.py:40` |
| `FastAgentIO(` | 0 | 17 | `src/dfauto/sellflow.py:128` + 16 个 tools 脚本（`batch_drill.py:37`、`craft_cycle.py:50`、`sell_*.py` 等） |
| `LiveClient(` | 0 | 0 | 不存在该类 |
| `from live_cli import` / `import live_cli` | 0 | 16 | `src/dfauto/fastio.py:25`、`src/dfauto/uinav.py:38`、`tools/game_boot.py:35` 及其它 13 个 tools 脚本 |

判断：
- **产品主路径不存在“每个动作新建连接/重新枚举窗口”**：`automation.py:146` 每次自动化运行只建 1 个 `GameSession`；`session.py:63-70` 的 `ensure_window()` 先检查 `self.win.is_alive()`，仅失效时才 `winio.find_game_window()`。产品路径也不走 `live_cli`，直接用 `winio`（`session.py:203,231,250,275`）。
- **但 GUI 存在“每 5 秒重新枚举窗口”**：`gui.py:953-964` 的 `_tick()` 每 5 个 tick（约 5s）调用 `_scan_game_async()`；`gui.py:1016-1038` 每次**新开一个 daemon 线程**，线程里调用 `winio.find_game_window()`；`winio.py:180-201` 的 `iter_windows()` 会 `EnumWindows` 枚举全部可见窗口，并对每个新 pid 调 `winio.py:205-217` `OpenProcess/QueryFullProcessImageNameW`。启动时 `gui.py:446` 还会额外调用一次。
- **遗留工具栈则是“每次动作一次 IPC + 一次整帧 OCR”**：`uinav.py:62-80` 的 `click/key/wheel` 每次都 `self._send(...)`（`live_cli` 提权代理），`uinav.py:45-60` 的 `cap` 每次截图都做整帧 OCR；`fastio.py:102-105` 的 `is_foreground()` 也是每次一个 `send("status")` 往返。这些仍在 `tools/` 与 `sellflow.py` 中使用，与产品主栈（session/winio）并行存在。

---

## 2. 固定 sleep / 无校验等待

### 2.1 统计

| 文件 | `time.sleep(` 次数 | 所属主要函数 |
|---|---:|---|
| flows.py | **40** | dismiss_any_popup(1)、esc(1)、ensure_specops_home(1)、_claim_on_detail_if_any(1)、click_make_on_detail(1)、open_facility(1)、click_action(1)、_post_action_guard(2)、_verify_started(1)、_click_recipe_row(2)、select_recipe(2)、_click_button(2)、dismiss_popup(1)、claim_from_production(1)、open_department(5)、find_department_item(1)、buy_department_item(3)、_market_click(1)、_market_ensure(1)、open_market(1)、market_find_item(2)、market_buy(3)、market_sell(4) |
| session.py | 10 | shot(1)、_delay(1)、click_norm(1)、click_text(1)、scroll(2)、key_ascii(2)、wait_for(1)、wait_until_screen(1) |
| safety.py | 3 | acquire(1)、_loop(2) |
| automation.py | 2 | _next_sleep(1)、_run(1) |
| planner.py / gui.py / app.py / ammo.py / models.py | 0（gui 用 `after()` 定时器，不计） | — |

合计 **55 处 `time.sleep`**，其中 flows.py 40 处、约 73%。

### 2.2 >2s 的固定等待点（按代码字面/常量）

| 位置 | 等待 | 对应游戏动作 / 用途 | 证据 |
|---|---|---|---|
| `automation.py:238` | `_next_sleep(600)`（`idle_sleep_seconds` 默认 600s，`config.py:55`） | 计划任务全部提交后的待机轮询（每 10 分钟查一次领取） | 分段睡眠，能被停止打断（`automation.py:132-139`） |
| `automation.py:244` | `_next_sleep(8.0)` | 主循环每轮固定等待（识别/动作后） | 同上 |
| `automation.py:326` | `_next_sleep(3.0)` | 界面无法识别（unknown）时的退避 | 同上 |
| `automation.py:341` | `_next_sleep(2.5)` | 单次失败/异常后的退避 | 同上 |
| `session.py:191` | `time.sleep(2.0)` | 动作频率超限惩罚（`click_norm`） | `session.py:189-191` |
| `session.py:266` | `time.sleep(2.0)` | 动作频率超限惩罚（`key_ascii`） | `session.py:264-266` |

> 说明：以上前 4 个是“分段可中断睡眠”（`automation.py:132-139` 每 0.25s 检查停止标志），不是裸死等，风险低于字面值；`session.py:191/266` 是**不可中断**的 2s 惩罚，且与 `session.py:175-179` 的限频窗口没有联动（限频判断后只 sleep，不重新校验）。

### 2.3 用固定 sleep 代替“条件轮询”的典型点（可靠性风险最高）

| 位置 | 固定等待 | 之后的动作 | 问题 |
|---|---:|---|---|
| `flows.py:148` | 1.8s | 大厅点「特勤处」后进入总览 | 网络/加载慢时后续识别必然失败；快时白等 |
| `flows.py:407` | 1.3s | 点制造页主按钮后返回 | 主按钮点击后的状态未立即校验，见 `_post_action_guard` 才开始读 |
| `flows.py:792` | 1.5s | 点「部门」入口后 | 同上 |
| `flows.py:868` | 1.3s | 部门购买按钮后 | 购买成功与否没有用等待文本校验（见 8. 第 4 行） |
| `flows.py:666` | 1.5s | 一键补齐「购买」后 | 同样未等待/校验购买成功文本，直接 `return "bought"` |
| `flows.py:993` | 0.7s（循环 8 次） | 点「交易行」后等页面 | 最坏空等 5.6s 后才 dump 失败，没有首帧条件检测 |
| `flows.py:132` | `wait` 参数默认 0.8s | `esc()` 每按一次 ESC 都固定等 | 可用 `wait_until_screen` 条件等待替代（该方法存在但未被调用，见 5.1） |
| `flows.py:764` | 0.8s | 收货后判断按钮是否变化 | 条件判断本身已有，固定等在前 |
| `session.py:301/309` | `interval` 0.8s / 0.6s | `wait_for`/`wait_until_screen` 轮询 | 这两处**是**轮询（合理），但 `wait_until_screen` 全项目 0 调用 |

结论：`flows.py` 大量“点一下 → 固定等 → 再识别”的写法，把游戏加载/网络抖动风险转成了固定时长；一次 `craft_one` 的最短固定等待约 `0.8+1.5+0.8+1.3+…`，粗算 **≥8s**（不含 OCR），最坏路径因 12 次循环可达 **30s+ 纯等待**。

---

## 3. 硬编码坐标

### 3.1 统计（形如 `(0.123, 0.456)` 的归一化坐标/ROI 字面量）

| 文件 | 被审文件内字面量 | 说明 |
|---|---:|---|
| flows.py | 2 | `flows.py:483`、`flows.py:834` 两处 `or (…)` **兜底 ROI**（见下） |
| session.py | 0（3 处数字对不是坐标） | `session.py:209` 是默认点击偏移 (0.0,0.0)，`252/277` 是 `random.uniform` 随机延迟范围 |
| planner.py / gui.py / app.py / automation.py / safety.py / ammo.py / models.py | 0 | — |

**结论：被审 9 个文件的坐标字面量已基本收敛到 `anchors.py`**（`anchors.py` 共 101 处坐标字面量、10 个界面段、35 个 point、27 个 roi）。这是遗留代码里正向重构的结果。但仍有三类问题：

1. `flows.py:4` 的模块 docstring 声称“坐标全部来自 anchors.py（归一化）”，实际 `flows.py:483`（配方列表 ROI 兜底 `(0.030, 0.130, 0.320, 0.960)`）和 `flows.py:834`（部门栅格 ROI 兜底 `(0.03, 0.15, 0.72, 0.75)`）在代码里硬编码了坐标 → 文档与代码不一致，改 anchors 时这两处会漂移。
2. `anchors.py` 里仍有 **13 处注释为“待校准”的坐标参与实跑**：`anchors.py:18`（部门入口 0.62,0.05）、`anchors.py:19`（交易行入口 0.72,0.05）、`anchors.py:120-130`（交易行搜索框/buy tab/sell tab/数量±/购买/上架/确认/取消/价格输入框共 10 处）。而仓库当前 `config/config.yaml:43` 是 `dry_run: false`（实跑），这些未校准点一旦被 `click_norm` 兜底使用（如 `flows.py:989-990`）就会误点。
3. `flows.py` 内还有 8 处**布局阈值魔法数**（不是坐标，但同样写死分辨率/版式假设）：`flows.py:190,218,304,344,480,543,626,824`（如 `cx > 0.55 and cy > 0.55`、`abs(x-cx) < 0.14`、`_ratio(...) < 0.35`；另有 2 处仅出现在注释/文档字符串：`flows.py:285,609`）。这些阈值没有集中管理，改分辨率/赛季 UI 时要逐处搜。

### 3.2 典型 10 处（含相邻模块的实际坐标集中地）

| # | 文件:行号 | 值 | 上下文 |
|---|---|---|---|
| 1 | `anchors.py:17` | `(0.4375, 0.0507)` | 大厅顶栏「特勤处」入口（`flows.py:147` 兜底点击） |
| 2 | `anchors.py:44` | `(0.870, 0.878)` | 制造页右下主按钮（收货/制造/一键补齐/中止），`flows.py:398/405` 兜底 |
| 3 | `anchors.py:54` | `(0.700, 0.790, 0.995, 0.940)` | 制造页主按钮 ROI（`flows.py:363` 用于 ROI OCR，节流性能关键） |
| 4 | `anchors.py:66` | `(0.795, 0.824)` | 设施详情页右下绿色「制造」（`flows.py:227` 兜底点击） |
| 5 | `anchors.py:26-29` | `(0.1435,0.3956)` 等 4 个 | 特勤处总览 4 个设施卡片中心（`flows.py:258` 按设施兜底点击） |
| 6 | `anchors.py:50` | `(0.030, 0.130, 0.320, 0.960)` | 制造页左侧配方列表 ROI（与 `flows.py:483` 硬编码兜底重复） |
| 7 | `anchors.py:121` | `(0.30, 0.10)` | 交易行「购买」tab（**待校准**，`flows.py:970` 使用） |
| 8 | `anchors.py:125` | `(0.87, 0.89)` | 交易行右下「购买」（**待校准**，`flows.py:1157` 兜底） |
| 9 | `flows.py:483` | `(0.030, 0.130, 0.320, 0.960)` | `_list_roi()` 的硬编码兜底（与 anchors 重复，违反自身 docstring） |
| 10 | `flows.py:834` | `(0.03, 0.15, 0.72, 0.75)` | `_grid_scroll_point()` 的硬编码兜底（部门栅格） |

> 作为对照：不在被审清单、但同属产品 src 的 `sellflow.py` 仍有 38 处坐标字面量（`sellflow.py:39-52` 等，如 `LIST_BTN=(0.6820,0.6930)`、`SELL_TAB=(0.169,0.103)`），`uinav.py` 8 处（`uinav.py:349` 等）。坐标集中化没有覆盖到这两套遗留栈。

---

## 4. 异常吞噬（`except` 后 `pass` / 无日志 return）

### 4.1 `except ...: pass`（完全无日志）共 **33 处**

| 文件 | 次数 | 具体行号（except-pass 对） |
|---|---:|---|
| gui.py | **19** | 298-299、490-491、496-497、513-514、522-523、567-568、836-837、870-871、883-884、903-904、1205-1206、1572-1573、1577-1578、1582-1583、1587-1588、1591-1592、1598-1599、1677-1678、1685-1686 |
| flows.py | 4 | 126-127、563-564、596-597、618-619 |
| automation.py | 3 | 90-91、173-174、334-335 |
| session.py | 3 | 87-88、98-99、114-115 |
| planner.py | 2 | 1311-1312、1383-1384 |
| app.py | 1 | 53-54 |
| safety.py | 1 | 390-391 |
| ammo.py / models.py | 0 | — |

**最危险的几处（会直接吞掉故障证据 / 造成误判）：**
- `flows.py:126-127`：`dump()`（失败现场截图+OCR 落盘）里 `except Exception: pass` —— 一旦落盘失败，**失败现场证据直接丢失且无日志**，排障时只能看到“没有 dump 文件”。
- `flows.py:368-369`、`flows.py:436-437`、`flows.py:471-472`、`flows.py:493-494`、`flows.py:618-619`：OCR/ROI 读取异常被当成“没有文本/没有结果”，流程继续走兜底点击 → 在识别失败时仍可能点固定坐标。
- `automation.py:334-335`：`flows.dump("failure")` 失败静默；`automation.py:173-174`：每日窗口提示异常静默；`automation.py:90-91`：日志回调异常静默（可接受）。
- `session.py:87-88`、`session.py:98-99`：窗口“挪进屏幕/还原位置”失败静默 → 若窗口在屏幕外，后续截图黑边只能靠 `session.py:84-86` 的另一个分支告警，可能漏报。
- `gui.py:1205-1206`：读 `_frame.screen_score` 失败静默（影响小）。
- `gui.py:1572-1592`：`_on_close` 里 5 个 `try/except pass`（stop hotkeys/runner/destroy），关闭阶段可接受，但应至少写一条日志。
- `safety.py:390-391`：热键日志回调异常静默（注释已说明“绝不能拖垮轮询线程”，可接受）。

### 4.2 无日志的静默兜底（`except ...: return False/None/[]`，非 pass）

典型位置：
- `session.py:106-107`：`is_admin()` 异常直接 `return False`（无法区分“非管理员”与“ctypes 调用失败”）。
- `automation.py:117-118`：每日窗口数据解析失败直接按“ok”放行（等于忽略窗口约束）。
- `flows.py:436-437/471-472/493-494`：ROI OCR 失败返回空。
- `planner.py:247-248`（兑换文件解析失败 `raw_rows=[]`）、`planner.py:294-295`（趋势失败 `trend=None`）、`planner.py:825-826`（制造利润接口失败 `return None`）、`planner.py:912-913`（item id 解析失败）。
- `gui.py:347-348`（`_coerce_plan` 失败返回 None）、`gui.py:992-993`（`_runner_is_running` 失败返回 False）、`gui.py:1278-1279`（录制异常走事件队列，最终有日志）。

### 4.3 影响

- 33 处 `pass` + 一批静默 return：故障定位成本高（尤其 `flows.dump` 吞异常、GUI 回调吞异常）；部分吞异常会把“识别失败”退化成“按固定坐标点”，可靠性风险直接上升。
- 建议：统一改成 `log.debug(..., exc_info=True)`（或至少 `log.warning`）；`dump()`、`_on_close` 这类关键路径必须记录。

---

## 5. 死代码 / 重复实现

### 5.1 调用点 = 0 的函数（用 grep 全项目验证，排除 research）

| 文件:行号 | 符号 | 验证结果 | 备注 |
|---|---|---|---|
| `session.py:304-310` | `GameSession.wait_until_screen()` | `\.wait_until_screen(` 全项目 0 次调用 | 明明是为“条件等待”准备的，却没人用（见 2.3） |
| `safety.py:82-94` | `SafetyLimits.to_config()` | 0 次调用 | 设置写回由 `gui.apply_settings` 手工完成（`gui.py:1523-1536`） |
| `safety.py:229-250` | `Safety.acquire()` | 0 次调用 | 限频等待的唯一封装，未被使用 |
| `safety.py:276-281` | `Safety.check_spend()` | 0 次调用 | 花钱前校验入口，未被使用 |
| `safety.py:321-326` | `Safety.summary_line()` | 0 次调用 | GUI 自己拼状态文本（`gui.py:966-978`） |
| `safety.py:201-226` | `Safety.check_action()` / `note_action()` | 除自身 docstring（`safety.py:111`）与 `__main__` 自检（`safety.py:429-430,433`）外，仅被**同样无人调用的** `acquire()`（`safety.py:241-242`）调用 | **自动化路径完全没有调用**，见 6.2 |
| `planner.py:541-546` | `_material_table_row()` | 0 次引用 | 报告表格行渲染的遗留版本 |
| `ammo.py:171-175` | `by_id()` | 0 次调用 | planner 用 `by_canonical` |
| `ammo.py:227-238` | `family_table()` | 0 次调用 | planner 在 `_ammo_family_section`（`planner.py:786-813`）自己实现了一遍 |
| `flows.py:776-815` | `GameFlows.open_department()` | 仅 `tests/test_e2e_mock.py:505` 调用 | 产品代码 0 调用 |
| `flows.py:837-879` | `GameFlows.buy_department_item()` | 仅 `tests/test_e2e_mock.py:510,642` 调用 | 产品代码 0 调用；且购买成功无校验（见 8. 第 4 行） |
| `session.py:320-356` | `price_near()` / `timer_near()` | 仅 `tools/session_test.py:29-30` 调用 | 产品代码 0 调用 |
| `fastio.py:30` | `_OCR = Ocr()` | 全文件 0 次使用（`fastio.py:180` 用的是 `_FAST.read`） | 模块级死对象 |

### 5.2 只写不读的对象字段

- `automation.py:47` `self._actions_done = 0` —— 全文件只有定义，从不读写。
- `automation.py:44/160` `self._flows` —— `automation.py:160` 赋值后没有任何读取。
- `automation.py:48/330` `self._last_error` —— `automation.py:330` 赋值后没有读取。
- `automation.py:41` `self.safety = safety` —— **只在构造时保存，全文件再无任何使用**（`self.safety` 仅 1 次引用，即赋值本身）；这是 Safety 护栏失效的直接证据。
- `gui.py:451` `_error_seq`、`gui.py:452` `_start_error_seq`、`gui.py:442` `_runner_running` 等字段至少还有赋值/局部使用，不算死。

### 5.3 同一功能的多份实现

| 功能 | 实现 1 | 实现 2 | 实现 3 / 更多 |
|---|---|---|---|
| **读价格/金额** | `flows.py:637-648`（一键补齐弹窗读总价） | `flows.py:846-855`（部门详情读最大金额） | `flows.py:1027-1045` `_market_unit_price`；`flows.py:1047-1066` `_market_popup_total`；`flows.py:1068-1075` `_market_read_price_input`；`session.py:320-339` `price_near` —— **共 6~7 份** |
| **读倒计时** | `flows.py:431-442` `_read_timer` | `flows.py:313-317`（scan_home_slots 内联 `parse_duration`） | `session.py:341-356` `timer_near`（未被产品调用） |
| **列表回顶 + 逐屏滚动查找** | `flows.py:556-597` `select_recipe` | `flows.py:819-830` `find_department_item` | `flows.py:1013-1025` `market_find_item` —— 3 份近似循环 |
| **弹窗/确认处理** | `flows.py:73-87` `popup()` | `flows.py:89-108` `dismiss_any_popup()` | `flows.py:410-429` `_post_action_guard()`；`flows.py:670-683` `dismiss_popup()` —— 4 套语义重叠 |
| **“点文本，失败点锚点”** | `flows.py:651-653` 局部 `_click_button()` | 内联重复 19 次 `click_text` + 32 次 `click_norm` | 如 `flows.py:96-104,146-148,256-262,398,414-416,425-427,789-791,800-803,861-867,875-877,987-990,1156-1158,1177-1180,1219-1222,1250-1252` |
| **交易行购买/出售流程** | `flows.py:1109-1257`（产品，OCR+ROI+校验） | `sellflow.py:126-470`（遗留，FastAgentIO 另一套 OCR/表单读取/上架） | `uinav.py` 的另一套导航（`uinav.py:83-380`） |
| **Ocr 封装** | `ocr.py:100-194` `Ocr` | `fastio.py:33-68` `_FastEngine` | — |
| **行情获取** | `gui.py:197-257` `load_market_sync`（3 个函数名探测 + zxfps 兜底） | `planner.py:1300-1307` `fetch_all_detailed/fetch_core`（planner 自己拉） | — |

### 5.4 影响

- 删改一处逻辑要同步改 3~7 处；当前已出现“同类逻辑不同校验强度”的问题（交易行 `market_buy` 有回读/二次核对，部门购买/一键补齐则没有，见 8. 第 4 行）。
- Safety 的一半公开 API（acquire/check_spend/check_action/summary_line/to_config）是“为未来准备的死接口”，增加了误以为已有护栏的风险。

---

## 6. 模块耦合 / 分层

### 6.1 内部 import 关系（`src/dfauto`，含函数内惰性 import）

```
app.py      -> config, __version__, ocr, elevate, winio, gui(惰性)
gui.py      -> config, __version__, elevate, winio, safety, models, market,
               planner(惰性), flows(惰性), session(惰性), ocr(惰性), automation(惰性)
automation  -> config, anchors, winio, flows, session
flows.py    -> anchors, ammo, vision, ocr, session, templates(惰性)
session.py  -> config, ui_map, vision, winio, ocr
planner.py  -> config, market, models, ammo(惰性), windows(惰性)
sellflow.py -> fastio, ocr          （遗留栈，产品未 import）
uinav.py    -> dfauto.ocr + tools/live_cli（遗留栈，产品未 import）
windows.py  -> market
```

被审 9 个模块本身没有循环 import（`flows` 只在 `flows.py:463` 惰性 import `templates`；`planner` 在函数内惰性 import `ammo`/`windows`），这一点是好的。

### 6.2 违反分层的点

| # | 问题 | 证据 | 影响 |
|---|---|---|---|
| 1 | **GUI 直接构造并驱动游戏会话（截图/OCR/游戏识别）**，而不是只调 automation/service | `gui.py:1195` `GameSession(cfg, dry_run=True)`；`gui.py:1199` `GameFlows(session)`；`gui.py:1200-1201` 直接 `flows.screen(force=True)` + `session.read()`；`gui.py:1024` 直接 `winio.find_game_window()` | 界面层与动作层耦合；探针按钮成为“第二套游戏入口”，复用了错误的重初始化方式（1.2 模式 A） |
| 2 | **CLI 依赖 GUI 模块** | `app.py:323` `from . import gui`；`app.py:330` `gui.load_market_sync(...)`；`app.py:340` `gui.build_plan_sync(cfg, quotes)` | 无头 `--plan` 也必须能 import tkinter（`gui.py:25-27`）；行情/计划逻辑散落在 UI 模块里 |
| 3 | **GUI 通过反射/鸭子类型适配 planner** | `gui.py:260-317` `_smart_call` 用 `inspect.signature` 按参数名猜 `cfg`/`quotes`；`gui.py:366-397` 依次尝试 `generate_plan/build_plan/make_plan/create_plan/build/plan` 及 `Planner` 类方法；`gui.py:320-349` `_coerce_plan` 接受 dict/duck-type | planner 已有稳定入口 `planner.generate_plan(cfg=None, quotes=..., ...)`（`planner.py:1277`），适配层是历史遗留，增加理解成本和隐藏失败路径（`gui.py:372-377` 会把真实异常吞进 errors 列表） |
| 4 | **自动化运行器完全不使用 Safety** | `gui.py:436` 创建 `Safety`；`gui.py:1426` 传给 `AutomationRunner`；`automation.py:41` 仅保存；全文件再无 `self.safety`；动作限频由 `session.py:175-206` 另起一套（读 `cfg`，与 Safety 双轨） | 花费上限、急停标志、`check_action` 校验全部不生效；GUI 的“本小时花费”状态（`gui.py:967-973`）永远为 0（因为没人 `note_spend`） |
| 5 | **planner 内嵌网络 I/O，且与 GUI 的行情获取重复** | `planner.py:878` `client = zx.get_client()`；`planner.py:857-919` 每日窗口分析逐材料/逐目标调网络；`planner.py:1300-1307` `fetch_all_detailed/fetch_core`；`planner.py:824` `fetch_craft_profit` | planner 从“纯计算”变成“联网模块”，计划生成慢、不可中断、错误面扩大；GUI 还有另一条 `gui.py:197-257` 行情路径 |
| 6 | **两套 IO/流程栈并存** | 产品栈：`session.py:118-133`（winio 截图）+ `session.py:185-206`（winio 点击）；遗留栈：`uinav.py:34-81`（live_cli + 整帧 OCR）、`fastio.py:71-307`、`sellflow.py:126-470`；`uinav.py:26-27` 还通过 `sys.path.insert` 把 `tools/` 加进模块搜索路径 | 同一功能两套截图/OCR/点击/交易行实现；维护者难以判断哪套是在用；`tools` 不再是“工具”，而是被 src 依赖 |
| 7 | **legacy 栈直接反向依赖 tools** | `fastio.py:25` `from live_cli import send`；`uinav.py:38` 函数内 `from live_cli import send`；`uinav.py:26-27` 修改 `sys.path` | src 包依赖仓库外脚本，打包（PyInstaller）与部署边界模糊 |

> 关于任务书提示的“planner 直接操作鼠标”：**当前代码不存在**。`planner.py` 没有任何 `winio`/`click`/`mouse`/`hotkey` 调用，只有 `windows` 的价格分析（`planner.py:863,914`）。真正的越界是 6.2 第 1/2/4/5 条。

### 6.3 线程/状态耦合（补充）

- `gui.py:815-818` 的 `_log` 依赖“非主线程就入队”，但 `automation`/`session` 的回调链（`automation.py:85-91`、`session.py:109-115`）都可能在任意线程触发；`session.py:109-115` 的 `log_cb` 异常被 `pass` 吞掉（见 4.1）。
- `gui.py:1016-1038`、`gui.py:1073-1080`、`gui.py:1110-1118`、`gui.py:1261-1283` 每类任务都**新建一个 daemon 线程**，没有线程池/取消机制；关闭时只对 `runner`/`record` 做 stop（`gui.py:1574-1588`），其它线程靠 `_closing` 自检（`gui.py:954`、`1017`）。
- `session.py:175-198` 的动作计数 `_actions` 在 `_rate_ok()` 中无锁读写，而帧缓存用了 `self._lock`（`session.py:142`）；目前靠“GUI 探针用 dry_run 独立 session”规避，属于隐性约束。

---

## 7. 测试覆盖

- **存在 `tests/` 目录**（8 个测试脚本 + 1 个 mock 游戏辅助），因此**不能**标记“无自动化测试”。但工程化程度很低：

| 项 | 现状 | 证据 |
|---|---|---|
| 测试文件 | 8 个测试脚本：`test_ammo/test_e2e_mock/test_flows_static/test_planner/test_real_screens/test_store/test_templates/test_windows` + 辅助 `mock_game.py`（1134 行） | `tests/` 目录 |
| 测试框架 | **无 pytest/unittest 依赖**；多数脚本是 `if __name__ == "__main__": … assert/main()` 自跑 | `requirements.txt` 无 pytest；全仓库无 `pytest.ini`/`pyproject.toml`/`setup.cfg`；`tests/test_e2e_mock.py:4` 明确“不依赖 pytest，直接执行” |
| 函数级测试数 | 18 个 `def test_`：`test_planner.py` 12 个、`test_store.py` 6 个；其余 6 个脚本 0 个 `def test_` | grep `^\s*def test_` |
| 覆盖模块 | ammo、planner、PriceStore、templates、windows、ui_map、flows（静态/ e2e mock）、session（间接） | `tests/*.py` 顶部 import |
| **未覆盖模块** | `gui.py`（1754 行）、`safety.py`（447 行）、`automation.py`（341 行）、`app.py`（422 行）、`session.py` 的 click/OCR 分支、`flows.py` 的交易行购买/出售分支 | 无对应测试文件 |
| CI / 定期执行 | 无（无 `.github/` 等 CI 配置；`tests/__pycache__` 只有 3 个 pyc，说明部分脚本被跑过） | 仓库根目录结构 |

- 结论：**“有若干可独立运行的冒烟/单测脚本，但没有测试框架、没有 CI、GUI/安全/自动化层 0 覆盖”**。对本次审计关注的高风险区（Safety 接线、GUI 探针、自动化循环、交易行资金动作）没有回归保护。

---

## 8. 问题汇总表（按严重度排序，共 20 行）

| # | 严重度 | 问题 | 证据（文件:行号） | 影响 | 建议 |
|---|---|---|---|---|---|
| 1 | **高** | Safety 护栏（限频/花费上限/急停）未接入任何动作路径 | `safety.py:201-226,276-290`；`automation.py:41`（保存后再无使用）；`session.py:175-206`（另一套限频）；`gui.py:1426`（传入却被忽略） | 安全/可靠性：机器人可绕过每小时花费上限；“已急停”标志对动作无约束；GUI 花费统计恒 0 | `AutomationRunner` 每次动作前调 `safety.check_action/note_action`，花钱动作调 `check_spend/note_spend`，主循环检查 `safety.stopped`；删掉 session 里的重复限频 |
| 2 | **高** | GUI 每次「识别当前界面」新建 GameSession→新 Ocr，预热的 Ocr 被丢弃 | `gui.py:1170`、`gui.py:1195`、`session.py:51`、`ocr.py:103-114` | 性能：每次探针重复加载 OCR 模型（`ocr.py:4` 注释约 0.7s，实际更久）；预热无效 | 让 `Ocr` 成为注入的单例；GUI 复用同一个 `GameSession`；预热实例与使用实例同一对象 |
| 3 | **高** | flows 强制重截图/整帧 OCR 放大：26 处 `read(force=True)`（18 处整帧），同链多次重截 | `flows.py:367-373,444-458,264-266,229-231,685-753`；`session.py:118-152` | 性能：单件制造最坏累计 30+ 次整帧 OCR（每次 0.7~1.5s）；且每次截图都可能 `foreground+0.2s` | 合并 `action_kind`/`click_action`/`_verify_started` 为一次“UI 状态快照”；用帧差/短轮询代替重复强制截屏；ROI 用区域截图而不是整窗截图后裁剪 |
| 4 | **高** | 花钱动作缺成功校验即返回成功（部门购买、一键补齐） | `flows.py:665-668`（点购买→sleep→return "bought"）；`flows.py:860-879`（部门购买无成功提示校验） | 可靠性：可能“没买到/买错价”也上报成功；与 `market_buy` 的严谨校验（`flows.py:1160-1185`）不一致 | 统一 `wait_for("购买成功|获得")` 失败即 dump + 返回 failed；复用 market_buy 的二次核对思路 |
| 5 | 中 | 固定 sleep 替代条件轮询 55 处（flows 40 处），单流程空等可达 30s+ | `flows.py:107,148,407,666,792,868,993` 等；`session.py:126,191,252,266,277,301,309` | 性能/稳定性：游戏加载慢时误动作，快时白等 | 用已有的 `session.wait_until_screen`（`session.py:304`，当前 0 调用）+ `wait_for` 改造；固定 sleep 只留动作后最小间隔 |
| 6 | 中 | >2s 无校验等待 6 处（含不可中断的 2s 限频惩罚） | `automation.py:238,244,326,341`；`session.py:191,266` | 性能：待机/退避粒度粗；限频惩罚不可被急停打断 | 待机改 `Event.wait`；限频惩罚改 `safety.acquire` 或分段 sleep 检查 stopped |
| 7 | 中 | 异常吞噬 33 处 `except: pass`，关键路径也静默 | `flows.py:126-127`（dump 失败静默）、`gui.py:298,490,836,870,1205,1572-1592`、`automation.py:90,173,334`、`session.py:87,98,114`、`planner.py:1311`、`app.py:53`、`safety.py:390` | 可维护性：故障无法定位；识别失败被静默降级为固定坐标点击 | 至少 `log.debug(exc_info=True)`；dump/关闭/识别失败路径必须 warning |
| 8 | 中 | 死代码/只写不读字段成片 | `session.py:304`（0 调用）；`safety.py:82,229,276,321`（0 调用）；`planner.py:541`（0 引用）；`ammo.py:171,227`（0 调用）；`automation.py:41,44,47,48,160`；`fastio.py:30` | 可维护性：误以为已有能力/护栏；阅读成本 | 删除或标 `@deprecated`；Safety 死接口与 1 号问题一起接线 |
| 9 | 中 | 价格/金额读取 6~7 份重复实现 | `flows.py:637-648,846-855,1027-1045,1047-1066,1068-1075`；`session.py:320-339` | 可维护性：校验规则不一致（有的 >100，有的 >0） | 抽 `read_amount(lines, roi=None, anchor=None, min_value=…)` 单一实现 |
| 10 | 中 | 列表回顶/滚动扫描 3 份、弹窗处理 4 套、点击兜底模式 19+32 处重复 | `flows.py:556-597,819-830,1013-1025`；`flows.py:73,89,410,670`；`flows.py:651-653`（局部 helper 未复用） | 可维护性/可靠性：改一处漏两处；弹窗语义重叠易误判 | 抽 `scan_list()`、`handle_dialog()`、`click_text_or_anchor()` 公共 helper |
| 11 | 中 | GUI 每 5s 新开线程重枚举全部窗口（EnumWindows + 逐 pid OpenProcess） | `gui.py:953-964,1016-1038`；`winio.py:180-217,224-240` | 性能/线程：持续线程创建与系统调用；窗口句柄不缓存 | 单后台线程 + 缓存 `WindowInfo`，只做 `is_alive()` 轻量检查；关闭时统一停 |
| 12 | 中 | GUI↔planner 反射适配器（6 候选函数名 + `inspect` + 鸭子类型） | `gui.py:260-317,320-349,352-397`；planner 实际入口 `planner.py:1277` | 可维护性：真实异常被吞进 errors 列表；接口变更静默降级 | 直接 `from .planner import generate_plan`，删除适配层 |
| 13 | 中 | CLI（无头 --plan）依赖 tkinter GUI 模块 | `app.py:323,330,340`；`gui.py:25-27` | 分层：无头模式被 UI 依赖绑架 | 把 `load_market_sync/build_plan_sync` 迁到 `service.py`/`market`，app 与 gui 都调它 |
| 14 | 中 | planner 内嵌网络 I/O，且与 GUI 的行情加载路径重复 | `planner.py:857-919,1277-1319,824`；`gui.py:197-257` | 分层/性能：计划生成慢、不可取消、错误面大 | planner 只接受 `quotes`；行情获取只保留一处（market/service） |
| 15 | 中 | anchors 中 13 处“待校准”坐标参与实跑（交易行全部 8 个点） | `anchors.py:18,19,120-130`；`config/config.yaml:43`（`dry_run: false`） | 可靠性：未校准坐标在实跑模式会被兜底点击（`flows.py:989-990,1157`） | 未校准点禁用兜底点击（只允许 OCR 命中）；实跑前强制干跑验证 |
| 16 | 低 | `flows.py` docstring 称坐标全来自 anchors，实际有 2 处硬编码 ROI 兜底 | `flows.py:4` vs `flows.py:483,834` | 可维护性：改 anchors 时这两处漂移 | 去掉兜底字面量，缺键直接报错/dump |
| 17 | 低 | 两套 IO/流程栈并存（session/winio 产品栈 vs fastio/uinav+live_cli 遗留栈），且 src 反向 import tools | `session.py:118-133,185-206`；`fastio.py:25,33-68`；`uinav.py:26-27,34-81`；`sellflow.py:126-470` | 可维护性：重复实现、打包边界模糊 | 明确标注 legacy 并停止新增；打包前移除或迁入 `tools/` |
| 18 | 低 | `config.yaml` 当前为实跑（`dry_run: false` + `respect_daily_windows: enforce`）而代码默认干跑 | `config/config.yaml:43,58`；`config.py:45,56` | 可靠性：仓库内配置与代码默认相反，误提交即实跑 | 提交前检查 dry_run；加启动横幅强提示 |
| 19 | 低 | GUI 回调异常被吞（Tk 原生 traceback 被抑制且写日志失败也静默） | `gui.py:1594-1599`；`gui.py:903-904` | 可维护性：界面异常难复现 | 写文件日志 + 保留 `_last_log_error` |
| 20 | 低 | 测试无框架/无 CI，GUI/safety/automation 零覆盖 | `tests/test_planner.py:120-330`、`tests/test_store.py:26-124`；`requirements.txt` | 可维护性：重构无回归保护 | 引入 pytest + 为 Safety 接线、`_verify_started`、探针初始化加单测；CI 跑 `tests/test_*.py` |

---

## 9. 审计方法与可复现证据

本次使用的只读检查（均在 `D:\DELL\Documents\DFAuto` 下执行）：

```powershell
# 统计模式出现次数（大小写敏感）
Select-String -Path src\dfauto\*.py -Pattern 'Ocr\(|RapidOCR\(|read\(force=True|time\.sleep\('
# 全项目 IO 类实例化
Select-String -Recurse -Filter *.py -Pattern 'AgentIO\(|FastAgentIO\(|live_cli'
# 未调用函数验证（示例）
Select-String -Recurse -Filter *.py -Pattern '\.wait_until_screen\('
# 静默异常（Python splitlines 行号，与编辑器一致）
python -c "..."  # 逐文件检测 except 后紧跟 pass
```

说明与限制：
- 未做运行时性能测量；OCR 单次耗时引用 `ocr.py:4` 的代码内注释（“首次约 0.7s，之后 0.7~1.5s/帧”），属注释估算而非本次实测。
- 未运行 `tests/test_e2e_mock.py` 等会打开窗口的脚本（审计要求不运行游戏/不操作键鼠）。
- `gui.py` 等文件的 `Get-Content` 行数与 UTF-8 `splitlines` 不一致（PS 5.1 的已知行为），本报告行号统一以 `splitlines`/`Select-String` 为准，并已用 `gui.py:436,1170,1555` 等点交叉校验。
