# DFAuto · 三角洲行动 特勤处自动制造

> 一个 Windows 桌面工具：**抓行情 → 算最赚配方 → 自动在游戏里制造/领取**。
> 屏幕截图 + OCR + 拟人化键鼠，不读内存、不注入、不改包。

## 30 秒上手

1. 打开《三角洲行动》，保持**窗口化**，把窗口**完全拖进屏幕内**（别让右边超出屏幕）。
2. 双击 `启动.bat` → UAC 点「是」（游戏以管理员运行，本工具必须同级才能发键鼠）。
3. 界面里：`更新行情` → `生成计划` → 看「今日制造计划」。
4. 保持 `干跑: 开`，按 `F9` 试跑，观察右侧日志能正确识别界面、只记录不点击。
5. **阶段 5E 起 F9 只允许 dry-run**：真实提交链路关闭，GUI 不能关闭干跑。真实实跑需等独立实机授权；`F12` 随时急停。

详见 [docs/使用说明.md](docs/使用说明.md)。

## 当前状态（2026-11-17，以实际代码与最新集成报告为准）

| 项 | 事实 |
|---|---|
| 版本 | **0.1.5**（`src/dfauto/__init__.py`、`config/config.yaml`）；`dist/DFAuto/DFAuto.exe` 自检通过 |
| 阶段 | **7 整机集成**：真实 dry-run 全链路打通；真实资产提交 **BLOCKED** |
| 真实验证 | 960×540 **15/15**、1920×1080 **16/16**；真实只读 **23/23** 与 **7/7**；全量 **49/49 脚本 / 1182 断言** |
| 真实资产动作 | 购买 / 出售 / 制造提交 / 兑换提交 **均为 0**；唯一真实 craft 任务 `blocked`（材料不足）、`submitted=false` |
| 授权边界 | `supervisor/runtime.py` 强制 `dry_run=True`、`allow_real=False`，**不读取 config 的 `dry_run`**；`converter` 拒绝 `dry_run=False`；`gui_bridge` 禁 ENFORCE；GUI 干跑开关无法关闭 |
| 事实源 | `docs/audit/DFAuto_FULL_INTEGRATION_REPORT.md`（2026-11-17 13:45）+ `src/dfauto/` 实际代码 |

> 下面「功能」表描述的是**设计能力**；除本表所列的真实只读 / dry-run 验证外，制造、领取、交易行买卖、部门兑换的**真实提交均未验证（BLOCKED / NOT_RUN）**。
> 修改 `config.yaml` 的 `dry_run` 或 `safety.allow_*` **不会**放开真实提交；这需要改安全架构代码并取得用户逐项授权（见 `DSH_WORK_RULES.md` §2 / §6）。
> 真实 kill 恢复、真实资产对账、长跑稳定性、真实行情取价均为 NOT_RUN；上架成功识别原语、产品图标名称识别未实现。

## Debug Console（只读观察，已可用）

用于直接观察 DFAuto 的真实运行链路：截图 → OCR → ROI/模板 → State/UNKNOWN → 日志。
不提供制造/购买/出售/领取/升级按钮，不会向游戏发送键鼠。

```bat
:: 双击启动，或：
cd /d D:\DELL\Documents\DFAuto
启动DebugConsole.bat
:: 等价：.venv\Scripts\python.exe -m dfauto.debug_console
:: 主 GUI 日志栏也可点「打开调试窗口」（源码模式）
```

- 实时截图、OCR 框/坐标、ROI 可视化、State/evidence、UNKNOWN、日志；
- 暂停/继续、单次截图识别、模板扫描、保存证据；
- 手动 ROI 仅内存生效，可写独立 `data/debug_rois.json`，不覆盖生产 `data/rois.json`；
- 无 GUI 单次抓取：`python -m dfauto.debug_console --once`。
- 详情：[docs/debug_console/README.md](docs/debug_console/README.md)

## 功能

| 模块 | 说明 |
|---|---|
| 行情 | zxfps 知识站全量接口（制造利润/子弹涨跌/72h·7d·30d 历史）+ moligod/kkrb 备用源 |
| 计划 | 配方 × 材料价 × 手续费 × 耗时 × 价格潮汐 → 小时利润/保值分排序，`.300 BLK TTV` 置顶但会告诉你它是否真的最赚 |
| 制造 | 大厅→特勤处→四设施→选配方→(材料不足一键补齐/取消)→生产；自动领取 |
| 部门 | 军需处兑换（如 高级燃料 = 盒装挂耳咖啡 + 海盗弯刀 ×4），购买/兑换链路 |
| 交易行 | 购买（读单价→预算校验→数量→确认弹窗总价二次核对）与上架出售（数字键盘填价→≥最低价校验）；服务层设计上需 `safety.allow_market_buy/sell=true`；**当前运行时另有硬锁，见「当前状态」** |
| 识别 | OCR（RapidOCR）为主 + **模板匹配兜底** + 归一化锚点最后兜底；支持任意 16:9 窗口尺寸（960×540 与 1920×1080 实测） |
| 安全 | 干跑、动作限速、花费上限、失败截图+OCR转储、连续失败自动停、F12 急停 |

## 验证

| 测试 | 结果 |
|---|---|
| 全量离线回归（2026-11-17） | **49/49 脚本 PASS，1182 断言**（`docs/testing/logs/offline_suite_summary.json`） |
| 真实 dry-run 全链（2026-11-17） | 960×540 **15/15**、1920×1080 **16/16**；任务 `blocked` 于材料不足、`submitted=false`、0 提交 |
| 真实游戏只读（2026-11-17） | `real_game_readonly.py` **23/23**、`real_1920_probe.py` **7/7** |
| EXE v0.1.5 | `--version` / `--selftest` exit 0，0 失败；3 个 ONNX 模型齐全 |
| Mock 端到端（历史基线，11-15） | **15/15 PASS ×2**；5E 重跑因宿主无法把 Mock 窗口切到前台而 **BLOCKED**（0 点击、未触真实游戏） |
| 模板匹配 / 界面分类 / 计划器 / 价格库单测（历史基线） | 5/5 · 5/5 · 11/11 · 6/6 |
| 环境自检 / GUI 自检 / 命令行计划 | 均通过（静态 / 离线级） |

> 真实资产提交、Buy/Sell/Exchange 真实端到端、真实进程 kill/重启恢复、真实资产对账、全自动多任务与长跑稳定性均为 **BLOCKED / NOT_RUN**（见集成报告 §10）。
> 历史 Stage1–5E 验收基线因 6H 有意网络变更与旧 manifest 部分失败（R-108），未改断言掩盖；当前实际门禁是上表第一行。

详见 [docs/验证报告.md](docs/验证报告.md) 与 [整机集成报告](docs/audit/DFAuto_FULL_INTEGRATION_REPORT.md)。

## 业务服务层（阶段 4，离线交付）

`src/dfauto/services/` 是购买/出售/制造/兑换的**唯一生产编排层**：

- `BuyService` / `SellService` / `CraftService` / `ExchangeService` 统一返回
  `ok / dry_run / blocked / unknown / failed` 5 态结果；
- 所有提交动作经 `SubmitGate`：提交前检查（dry-run/授权/confirm/Safety/预算）
  → 单次隔离提交（异常不重试）→ 提交后验证；
- **默认 dry-run**，真实提交需显式构造 `dry_run=False` 且 `confirm=True`，
  并打开对应 `safety.allow_market_buy/sell`；兑换无授权配置时真实提交默认 BLOCKED；
- 旧 `flows` / `sellflow` / `tools` 入口保留（`services/compat.py` 适配），不删除旧实现；
- 离线测试：`python tests/test_services_gate.py` 等 4 个脚本（196 断言），
  覆盖率 `python tools/stage4_coverage.py`（buy/sell 行覆盖 100%），
  一键验收 `python tools/stage4_accept.py`。

**安全边界**：本阶段未启动游戏、未发送真实键鼠/Agent 命令、未执行任何真实买卖/制造/兑换。
详见 [阶段 4 报告](docs/audit/DFAuto_阶段4_完整实施报告.md)。

## 阶段 5（监督层 L5，5A–5E 离线实施完成）

阶段 5 的规划与架构审计、以及 5A–5E 的离线实施均已完成：`src/dfauto/supervisor/` 已实际新增，
生产执行链由 `gui_supervisor.py`（F9）→ `SupervisorRuntime` → Services 统一收口，服务层已有生产调用者；
任务/操作持久化、幂等、看门狗、结构化事件日志、资产对账（离线）均已实现。

> 纠偏说明（2026-11-17）：本节原保留「规划完成、**但未写任何监督层代码**、服务层尚无生产调用者、
> 持久化/幂等/看门狗/事件日志/对账均不存在」的旧段落，与同节下文及实际代码矛盾，已删除。
> 该描述仅对应阶段 5 规划期（2026-11-15 早段）的历史状态。

规划与实施文档：

- [PHASE_5_PLAN.md](docs/tasks/PHASE_5_PLAN.md)、[PHASE_5_PROGRESS.md](docs/tasks/PHASE_5_PROGRESS.md)
- [阶段 5 规划与架构审计报告](docs/audit/DFAuto_阶段5_规划与架构审计报告.md)
- ADR-0014~0019（分层、JSONL WAL、operation 幂等/UNKNOWN、旧入口治理、模式/看门狗、Safety 账本）

当前结论（2026-11-17）：真实 GUI、真实游戏窗口与只读导航已在阶段 6 / 7 实际执行；
真实进程 kill 恢复、真实资产对账仍为 **NOT_RUN**；上架数量语义、余额精度、交易记录结构、
Windows fsync/文件锁语义、看门狗阈值等仍为 **UNKNOWN**。真实资产动作仍需用户按项目规则逐项授权。

### 5A–5D 离线实施（2026-11-15）

- 已新增 `src/dfauto/supervisor/`：任务/操作模型与状态机、结构化事件日志、串行队列、
  Plan→Task 无损转换、ServiceAdapter/Executor、JSONL WAL+快照+恢复、提交 hooks、幂等/
  UNKNOWN_HOLD、Watchdog/模式、Reconciler（离线）。
- 新增 6 个测试脚本共 203 断言；阶段 4 回归 `stage4_accept.py` 63/63、549 断言保持。
- 运行时强制 dry-run/禁止真实提交；**真实 Agent/GUI/真实对账仍 BLOCKED**。
- 5E 已于 2026-11-15 完成：GUI F9 → `SupervisorRuntime` 唯一入口；16 个旧提交点接入统一守卫；
  工具/Agent 总线真实动作默认拒绝；统一 SafetyLedger；GUI 默认 OFF、dry-run 锁定、不开放真实 ENFORCE。
- 验收：`python tools/stage5e_accept.py`（阶段 5E）、`python tools/stage5_accept.py`（5A–5D）；
  报告：`docs/audit/DFAuto_阶段5E_完整实施报告.md`。
- 真实游戏/总线/交易/ENFORCE 仍 **BLOCKED**，离线测试不等于实机通过。

## 阶段 6 真实运行验证（6A–6I）

- **6I 设施真实验证：制药台/防具台 REAL_GAME_PASS**——管理员前台单设施导航：制药台 2 点击/1 ESC，防具台 1 点击/1 ESC；标题 ROI 分别确认制药台/防具台，3 帧稳定；名称/等级可读，槽位/状态/材料/时间/产品名 UNKNOWN；0 资产/0 对局/0 home/0 重试。
- 网络更新：26 节点/51 边；`facility_pharma`/`facility_armor` 标题签名 fixture，E020/E023/E024/E027 fixture/retry=0。6I 测试 44/44；全量 tests 37/37；离线证据与报告见 `docs/audit/overnight_20261116/`。
- 真实交易/生产/领取/购买/出售/兑换/升级仍禁止；产品图标名称识别未实现。

- **6A 启动能力：PASS**（实际执行）——Python 3.12.4 venv、依赖、配置 `dry_run=True`、日志
  `logs/dfauto_runtime.log`、Controller/Perception/Supervisor/UI Network 初始化、GUI 启动与退出均通过；
  修复了原先“无持久化运行日志”的问题。
- **6B 真实游戏感知：PASS（只读）**——用户手动启动游戏后，检测到进程/窗口 960×540；
  现有 Controller 截图完整、OCR 18 行、页面识别 `mode_select`、24 个 calibrated ROI、连续 3 帧稳定；
  未点击/未键鼠/未导航/未交易。
- 一键只读检查：
  ```bat
  cd /d D:\DELL\Documents\DFAuto
  .venv\Scripts\python.exe -m dfauto.app --selftest
  .venv\Scripts\python.exe tools\stage6_runtime_probe.py
  ```
- 报告与运行指南：`docs/PHASE_6_TEST_REPORT.md`、`docs/PHASE_6_RUNTIME_GUIDE.md`。
- **6C 真实点击/弹窗/ESC/TAB**：已审计；管理员点击生效后出现活动弹窗，未点击继续/参与；随后人工/受控恢复到 lobby。
- **6D 有限低风险操作：PASS**——管理员前台精确 OCR 点击大厅 `特勤处` 1 次，页面切换为特勤处部门页；无资产/无对局。
- **6E 短时间连续运行：PASS（受控范围）**——连续 10 帧只读截图/OCR/状态，10/10 稳定；0 点击/0 按键；超时/重试/异常恢复 NOT TESTED。
- 测试后单次 ESC 已返回 3D lobby；最终对局 0、资产操作 0、自动重试 0。证据：
  `docs/audit/stage6_logs/6de_lobby_specops_result.json`、`6de_return_lobby_once_result.json`。
- **6F 进入特勤处只读验证：PASS**——大厅单击 `特勤处`→部门页，再单击 `进入特勤处`→3D 第一人称特勤处；进入后 10/10 帧只读稳定，0 点击/0 按键；未点设施/生产/开始游戏。
  当前停留 3D 特勤处；证据：`docs/audit/stage6_logs/6f_specops_verification_summary.json`、`6f_specops_readonly_only_result.json`。
- **6G 设施导航审计：完成（0 次真实设施点击）**——修正 6F 首次 FAIL 的三层判定逻辑，15/15 回归；发现 `facility_bullets` 误分类技术中心、E016 坐标实为工作台、制药台/防具台无真实样本、入口边 retry=1 等问题。
- **6G 技术中心首次只读导航：PASS**——管理员前台执行 2 次点击（大厅 `特勤处`→部门页；`技术中心`→详情）+2 次 ESC（详情→部门→大厅）；标题 ROI=`技术中心`，3 帧稳定；名称/等级可读，槽位/状态/材料/时间/产品名 UNKNOWN；最终 lobby；0 资产/0 对局/0 home/0 重试。
  证据：`docs/audit/stage6_logs/6g_tech_readonly_result.json`、`6g_tech_02_detail_after_20261116_010306.png`、`6g_first_facility_plan.md`。
- **6H 页面识别与设施导航体系收敛：PASS_WITH_WARNINGS**——新增 `facility_tech`，`facility_bullets` 收窄为工作台；统一 `RecognitionResult`；设施信息 name/level 可读、其余 UNKNOWN；UI Network 26 节点/51 边；全量 tests 36/36 脚本 PASS。报告：`docs/audit/stage6_logs/6h_implementation_report.md`。
- 真实交易/生产/领取/购买/出售/兑换/升级仍禁止；制药台/防具台已真实进入但业务字段仍 UNKNOWN；产品图标识别未实现；历史 Stage1–5E 验收基线警告见 6H/6I 报告。

## 目录

```
启动.bat              管理员自提权启动
config/config.yaml    全部参数（优先级/费率/上限/热键）
data/recipes.json     63 条高价值配方（含 .300 BLK TTV、制药台、防具台）
data/exchanges.json   9 条部门兑换链
data/plan_report.md   最近一次制造计划（生成后）
data/prices.db        价格历史库（潮汐/保值分用）
src/dfauto/           源码（winio/ocr/vision/session/flows/planner/market/ui/services）
docs/                 架构、使用说明、经济模型、UI 锚点、自动化选型、调研报告
tools/                行情快查/界面录制/打包等工具
tests/                Mock 游戏界面与端到端测试
```

## 风险声明

《三角洲行动》用户协议禁止自动化脚本/鼠标宏，腾讯有封号先例（含长期封禁）。
本工具仅供**个人学习与自己的账号**使用，**使用风险自负**；建议先干跑、低频使用。
