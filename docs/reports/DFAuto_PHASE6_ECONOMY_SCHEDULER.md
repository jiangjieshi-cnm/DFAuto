# DFAuto 阶段 6：经济层纯化与独立调度（离线验收）

- 日期：2026-11-17（Asia/Shanghai）
- 范围：`economy.market` 统一行情入口、planner 网络依赖注入、独立 scheduler、
  固定 quotes fixture 的 quote→plan→task→checkpoint 离线验收、主 GUI 调试入口。
- 边界：未请求真实行情、未点击游戏、未执行真实购买/出售/制造/兑换；真实执行仍 BLOCKED。

## 1. 代码边界

| 文件 | 作用 | 约束 |
|---|---|---|
| `src/dfauto/economy/market.py` | `MarketSnapshot`、`fetch_market(cfg, fast, force, fetcher)`、`load_fixture(path)` | 新代码唯一行情入口；不导入 planner；fetcher 可注入 |
| `src/dfauto/scheduler.py` | `TaskBatch`、`build_task_batch`、`create_runtime_for_plan` | 只编排 dry-run；执行仍走 SupervisorRuntime → ServiceAdapter → SubmitGate |
| `src/dfauto/planner.py` | `generate_plan(market_loader=..., window_client=...)`；`build_plan(window_client=...)` | 未注入时保持原默认联网行为；固定 fixture 可完全离线 |
| `src/dfauto/gui.py` | 日志栏「打开调试窗口」按钮 | 只启动独立只读 Debug Console；EXE 模式提示 bat；不发输入 |

## 2. 确定性链路

```text
tests/fixtures/post_debug/quotes.json
  → economy.market.load_fixture
  → planner.generate_plan(market_loader=..., window_client=...)
  → planner.build_plan(quotes, recipes, exchanges, window_client=...)
  → supervisor.converter.plan_to_tasks / scheduler.build_task_batch
  → supervisor.TaskQueue
  → supervisor.ServiceAdapter(dry_run=True)
  → FakeBuyBackend / FakeCraftBackend
  → checkpoint/WAL + events
```

固定输入两次运行：计划指纹一致、任务 ID 可复现（注入固定 task_id_factory）、任务终态 DONE、
dry-run 真实提交计数为 0、checkpoint 落盘、batch 与 run 的 plan_fingerprint 关联。

## 3. 测试证据

| 测试 | 结果 | 覆盖 |
|---|---|---|
| `tests/test_economy_scheduler.py` | **23/23 PASS** | fixture 解析、统一入口注入、纯计划指纹、固定任务 ID、window client 注入、TaskQueue→ServiceAdapter→fake backend→checkpoint、零真实提交 |
| `tests/test_gui_debug_entry.py` | **13/13 PASS** | 主 GUI 按钮绑定/标签顺序、Popen 启动参数、PYTHONPATH/UTF-8、EXE 降级提示 |
| `tests/test_planner.py` | **12/12 PASS** | 原有利润/槽位/报告/趋势逻辑无回归 |
| `tests/test_supervisor_legacy_guard.py` | **26/26 PASS** | `scheduler.py` 显式加入 5E 入口白名单，其余旧业务仍禁止直接依赖 supervisor |

运行：

```bat
cd /d D:\DELL\Documents\DFAuto
.venv\Scripts\python.exe tests\test_economy_scheduler.py
.venv\Scripts\python.exe tests\test_gui_debug_entry.py
.venv\Scripts\python.exe tests\test_planner.py
```

## 4. 未完成 / 不冒充

- `fetch_market` 未注入 fetcher 时默认仍联网；`_attach_daily_windows` 在
  `daily_window_targets` 非空且未注入 `window_client` 时仍可能联网。两者已可注入，
  未强制全局离线开关。
- 端到端链路使用 ServiceAdapter 的 fake 业务后端；没有把 `FakeController`/
  `Perception` 冒充接入该链。Controller/感知契约由独立测试覆盖。
- 真实 1920×1080、真实 Agent 动作、真实资产操作、kill/对账：BLOCKED。
- 当前 EXE 未包含本轮源码变更，需后续重建；本轮未重新打包。

## 5. 回退

- 代码级：`src/dfauto/economy/`、`src/dfauto/scheduler.py` 为新增，可直接移除；
  `planner.generate_plan`/`build_plan` 新参数均为可选，删除参数与默认 loader 分支即可回到
  旧行为；`gui.py` 删除按钮和 `on_open_debug_console` 即可。
- Git tag 见主报告；不覆盖既有 `_backups/post_debug_*` 锚点。
