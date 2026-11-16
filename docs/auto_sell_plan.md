# 自动售卖（交易行上架）开发准备

> 配套：`docs/sell_ui_research.md`（界面与识别实测）、`src/dfauto/sellflow.py`（实现）、`data/sell_page_model.json`（页面模型）
> 时间：2026-11-15 05:10。**当前代码默认 dry-run，任何情况下不会自动提交上架。**

---

## 0. 一句话方案

`ensure_sell（到出售页） → 扫描网格非空格 → 模板/分类定位目标物品 → 点开读上架表单（在售最低价/参考价格/预期收入/数量） → 费率与到手价核算 → 价格闸门 → （人工确认后）点上架 → 读回上架数量核对`。

---

## 1. 已实现（`src/dfauto/sellflow.py`）

| 方法 | 作用 | 说明 |
|---|---|---|
| `ensure_sell()` | 到 交易行-出售 | 处理 交易行购买页/特勤处/大厅/设施页；**出售页面上不按 ESC**（无表单时 ESC 会退出交易行） |
| `scan_cells(img)` | 网格非空扫描 | cell `std>14` 判非空；返回 `r,c,x,y,std` |
| `match_icon(img, tpl)` | 图标模板匹配（全网格滑窗） | 多尺度阈值 0.68；**小模板易伪命中，仅作粗筛** |
| `identify_cells(img, tpl)` | **逐格识别（推荐）** | 只对非空格搜、每格取最高分、阈值 0.80；出售页 TTV 实测 0.86 |
| `open_cell(cell)` | 点开格子读表单 | 1.8s settle + `form_open()` 校验 |
| `read_form(img)` | 解析表单字段 | 在售最低价 / 参考价格 / 预期收入 / 出售数量 / 使用售位；金额走千分位容错正则 |
| `FormFields.fee_rate` | 反推费率 | `1 − 预期收入/(参考价格×数量)` |
| `FormFields.net_per_unit` | 到手单价 | 预期收入 / 数量（盈利判断用这个） |
| `close_form()` | 关表单 | 只在表单存在时 ESC，否则走 `ensure_sell()` 重进 |
| `submit_listing(confirm=False)` | **提交点（唯一）** | 默认抛 `PermissionError`；`confirm=True` 也要求再次确认表单存在，然后才点 (0.675,0.371) |

命令行：

```powershell
cd D:\DELL\Documents\DFAuto
$env:PYTHONPATH='src'
.\.venv\Scripts\python.exe -m dfauto.sellflow --scan            # 只扫描非空格
.\.venv\Scripts\python.exe -m dfauto.sellflow --probe 0 1       # 点开 r0c1 读表单（不提交）
.\.venv\Scripts\python.exe -m dfauto.sellflow --plan 300BLKTTV  # 用模板库定位 TTV 并读表单
```

### 模板库（已建，`data/templates/`）

`300BLKTTV / 300BLKTAC-TX / 300BLKFMJ / 300BLKTV / 300BLKV-MaX`，每个含原生（购买页 3D 图标）与 `_sell`（×0.45 预缩小）两版，来源与自检见 `tools/build_templates.py`。
实测：旧出售页截图 5/5 TTV 格子命中（0.862–0.864）；当前出售页无 TTV 时正确返回 0 命中（不误报）。

---

## 2. 关键决策依据（实测）

1. **到手价 = 预期收入/数量**，不是挂单价。实测扣费 13.1%~14.5% 浮动 → 每次都从表单读，不硬编码。
2. **在售最低价**是挂单闸门的核心：`在售最低价 ≥ 阈值` 才挂，且挂单价建议 = 在售最低价（或 −1 的整数位），保证排在最前。
3. **识别优先级**：图标模板（37 ms）> 点开读表单（~2.5 s/格）> OCR 小字（不可用）。
4. **不可售/已上架**：点开 3s 内无「上架物品」→ 标记 skip，**不按 ESC**。
5. 上架后核对：读 `上架数量 X/15` 与左栏卡片（名称/价格/倒计时）确认成功；失败即停止，不重试（防重复挂单）。

---

## 3. 阻塞项 / 待补（诚实清单）

| # | 阻塞 | 影响 | 解决路径 |
|---|---|---|---|
| 1 | **agent 没有文本输入**（只有 click/key/wheel/clicktext） | 无法直接把价格输入框改成目标价；只能靠 ± 按钮（步长未知）或接受默认参考价 | ① 给 `tools/live_agent.py` 加 `type_text`（SendInput KEYEVENTF_UNICODE）；② 或实测 `+/-` 按钮步长后按次点击 |
| 2 | ~~TTV 图标模板库未建~~ **已解决**（2026-11-15 05:05） | — | `tools/build_templates.py` 已从购买页建库：`data/templates/{300BLKTTV,300BLKTAC-TX,300BLKFMJ,300BLKTV,300BLKV-MaX}.png` + `_sell.png`；离线自检旧出售页截图 5/5 TTV 格子 score 0.86 |
| 3 | **价格输入框聚焦/清空行为未实测** | 改价流程不确定 | 下次允许“只读+输入不提交”时实测（点击输入框→全选→输入，再 ESC） |
| 4 | **上架提交** | 任何情况下都需要用户明确授权 | `submit_listing(confirm=True)` + 人工二次确认；先 dry-run 跑通再谈自动化 |
| 5 | TTV 不在网格时的分支 | 04:49 起弹药容器已找不到 241 发 TTV（疑似已手动上架/售出） | 代码里 `hits==0` → 记录并退出，不猜测 |
| 6 | 领取成交收益 | `当前有N笔交易可领取` 的领取按钮未实测 | 下次补录坐标与反馈 |

---

## 4. 建议的推进顺序（安全）

1. **建模板库**：购买页 `.300 BLK` 分类 → 逐行裁剪图标 + OCR 名称 → `data/templates/*.png`；
2. **干跑验证**：`--plan TTV` 在出售页跑通“模板定位 → 点开 → 读表单”，全程不提交；
3. **补 agent 文本输入**（UAC 在线时做），实测改价；
4. **模拟单件上架**（用户在场、明确授权一笔最小金额），验证 价格闸门 → 上架 → 核对 → 下架/成交；
5. 接入 3 批/天 调度（与 `docs/auto_craft_plan.md` 的 04:00/12:03/20:03 对齐）。

---

## 5. 与购买/制造链路的关系

```
买料（buy_coolant.py，已跑通） → 制造（craft_cycle.py 状态机 + 待补提交） → 售卖（sellflow.py dry-run 已跑通）
                    ↑                                                        │
                    └──────────── 资金/材料回补（军需处兑换待补） ←───────────┘
```

- 制造出的 TTV：04:00 前后挂售（吃 03:00–06:00 峰价），或囤到次日峰价；
- 售卖收入 → 买 航天冷却剂（≤358,000/发）→ 继续制造。
