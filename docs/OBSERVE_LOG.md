# 无人值守观察台账

> 规则（用户 2026-11-25 夜定）：除修改/维护/优化外，**不介入运行**。
> 这里只按时间记录现象、证据（日志行/截图）、影响面；不下手改，除非用户点头。

## 2026-11-25 22:32 启动（run1）

配置：计划 = M2 + 背心 + TTV 三目标（TTV 已交回购买循环判断）；
兑换 unknown 不记账（只识别按钮并点击）；卖出照旧（主仓库第一格/全部/表单默认价）。

### 22:32:41 启动对账：曾被误判在总览页 → 已自动纠正

```
总览页疑似不对（设施名只认出 0/4），ESC 后退后重认（1/2）
22:33:01 点击 (1013,78) top_entry:特勤处
22:33:49 总览槽位: 技术中心=idle, 工作台=idle, 制药台=working(20203s), 防具台=working(17397s)
```
影响：无。这是 22:20 加的保护生效（旧版这里会 hold 并退出 code=3）。

### 22:41 TTV 开工入队 5 个（3 买入 + 1 兑换 + 1 craft）

```
22:40:59 实读持有 {'高级燃料': 3, '航天冷却剂': 0} → 需买入 航天冷却剂×3
22:40:59 兑换料补齐：盒装挂耳咖啡×1、海盗弯刀×1
22:41:00 开工窗口 TTV：当前 22:00 不在最佳窗口 [19,20,21]，最近窗口约 21 小时后
```
观察点（非故障）：22:00 不在窗口仍开工，完工约 06:41，已经错过 03–05 的卖窗。
`custom_craft.respect_windows` 当前不是 enforce，所以窗口只提示不拦。

### 22:44–22:47 三笔买入都是「基线 5 条、无增量」

```
22:44:02 / 22:45:42 / 22:47:31  T0 购买记录基线：5 条（酸奶 累计 1）
```
journal 里对应 blocked（价格上限，用户口径「等回落」）：
* 航天冷却剂 单价超 388,130
* 盒装挂耳咖啡 单价超 354,274
* 海盗弯刀 单价超 30,502

### 22:49:30 ⚠️ 导航失败：兑换走完后回不到工作台

```
未找到可点击文本: 工作台
22:49:30 未找到可点击文本: 工作台
22:55:22 失败现场已保存: _shots\225518_open_facility_workbench_fail.png
         / logs\open_facility_workbench_fail.txt
22:55:22 开工执行完成 {"executed":5,"done":0,"failed":1,"blocked":4}
22:55:22 开工未成功（craft 任务 failed：nav_fail: 无法进入设施 workbench）
```

**现象**：本轮顺序是「买入 → 兑换（军需处/医疗部门/收集品）→ 开工」。
兑换结束后界面停在部门页，`open_facility("workbench")` 直接在部门页找「工作台」
文字 → 找不到 → nav_fail，整个 craft 任务失败。

**影响面**：只要同一批里既有兑换又有开工，且开工排在兑换之后，就会撞。
背心/M2 在制时不明显；TTV 正是「买入+兑换+开工」三件套，所以稳定复现。

**可疑点**（未验证，仅供后续定位）：
* `scan_home_slots` 已有「设施名命中数」兜底，`open_facility` 走的是**另一条**
  导航路径，没有同样的兜底；
* 失败截图在 `_shots/225518_open_facility_workbench_fail.png`，OCR 转储在同名 txt。

### 22:55:23 进入退避

```
睡到 23:05:23（有失败记录等重试，先醒来按退避重排）
```
TTV 开工失败计数 +1，下次 20 分钟后重试（`fail_backoff`）。

### 待用户决定（不擅自改）

1. `nav_fail` 现在就修，还是等实验跑完再修？
2. TTV 在 22:00 非窗口仍开工（会 06:41 完工、错过卖窗），要不要把
   `custom_craft.respect_windows` 改成 enforce？

---

## 2026-11-25 23:11 修复后重启（run2）

### 用户追问「什么叫回不到工作台，导航失效了吗」→ 查清：不是导航失效，是三段叠加

证据链（run1 日志原文）：
```
22:48:34 点 top_entry:部门
22:48:47 点 军需处 → 22:48:55 医疗部门 → 22:49:02 收集品
22:49:07 点 dept_detail_for_action        ← 兑换详情页，界面留在部门子页
22:49:30 未找到可点击文本: 工作台
22:49:31 点击 (836,392) facility=workbench ← 退化成锚点坐标盲点
22:55:22 dump → screen=department（还在医疗部门商品页）
```

1. **兑换把界面留在了 `department`**，不是总览；
2. 开工前的 `ensure_specops_home()` 在 department 下只做有限次 ESC（预算 7 次），
   而部门页是「商品页 → 部门首页 → 大厅」逐层后退；回到大厅后点顶栏「特勤处」
   这一步**刚切页那一帧常常读不到**（23:13 实测仍出现 `顶栏未找到精确入口`），
   而旧 `click_top_entry` 只读一次就判失败；
3. 于是 `open_facility` 拿着「不在总览」的界面继续：找「工作台」文字失败 →
   退回锚点 (836,392) 盲点 → 点在商品卡上 → 12 次等待（约 6 分钟）全落空 → nav_fail。

离线回放确认分类器没错：把失败快照喂给 `navigation.recognize()` 得到
`department / 内容页优先:department(17>1)`，即「判定是对的，但没人去纠正」。

### 修了两处

| 位置 | 改动 |
|---|---|
| `flows.at_specops_home_visual()`（新） | 硬判据：能认出 ≥2 个设施名才算在总览 |
| `flows.force_specops_home()`（新） | 已在对→直接用；否则点顶栏「特勤处」；读不到就回大厅再点；再不行 ESC 后退重来，最多 3 轮 |
| `flows.open_facility()` | 用上面两个替代 `ensure_specops_home()`；回不去就 `dump` + 明确报「不盲点」，不再退化成坐标盲点 |
| `navigation.click_top_entry()` | 顶栏读不到时最多重读 3 次（每次 0.7s + 强制刷新），修「刚切页假失败」 |

回归测试：`tests/test_nav_home_visual.py`（5 条，含 22:49 那张真实部门页必须判否）。
全套 **330 条通过**。

### 23:21 run2 排程（正常）

```
TTV 23:35 重试（已失败 4 次，退避 18 分钟）
背心 03:25 领取 → 03:30 卖窗
M2   04:12 领取
check 05:17
```

### 23:45 验证：导航修复生效

```
23:45:14 详情页点「制造」@(0.807,0.838)     ← 兑换走完后一次进到工作台（run1 这里 nav_fail）
23:45:42 开工执行完成 {"executed":5,"done":0,"blocked":4,"unknown_hold":1}
23:45:42 兑换未成功（只记原因，下一轮仍会再试）：高级燃料（一键补齐，不点）
23:45:42 开工 blocked：材料不足
```
对比 run1 同位置：`nav_fail: 无法进入设施: workbench` → 现在变成正常的 `blocked: 材料不足`。
即**导航问题解决，剩下的是纯价格问题**。

### 买入「结果不明」的代码流转（只记录，未改）

1. `flows._market_verify_buy_in_records()` 判据：
   `delta_ok`（同物品累计数量增加）**或** `after is not None and page_changed`。
2. 23:42 那次是 `before=None after=None page_changed=True`：
   记录页文本变了，但**没解析出该物品的记录行** → after 为 None → 两条件都不成立
   → 返回 False → `compat.verify_bought()` 返回 `"unknown"`。
3. `ServiceAdapter` → `UNKNOWN_HOLD`；`resident.drain(stop_on_unknown=False)` 所以
   **不会中断整批**，继续执行后面的兑换/开工。
4. 后果（设计如此）：买入 unknown **不写账本**，下一轮缺口仍在 → 会再买一次。
   即「宁可多买一个，也不让兑换/开工缺料」，与 `_material_gap` 注释一致。
5. 旧路径 `flows.market_buy()` 的同一情形会 dump `market_buy_unconfirmed_*` 并返回
   `"failed"`；compat 路径返回 `"unknown"`。两条路径语义不同，属历史遗留，
   **当前无人值守走的是 compat 路径**。

### 兑换「结果不明」的代码流转

`services/exchange._verify_barter()`：先等成功弹窗（`verify_received`），
没抓到就看按钮是否从「兑换」翻成「一键补齐」；都不成立 → `unknown`。
`resident._record_exchanges()` 对 unknown **不写累计账**（用户口径），
条目记 done（本轮不再重试），下一轮排程重新发该兑换（时刻跟着同一批买入）。

### 23:58 空档期改动（已作废，见下一节）

原打算把兑换空跑间隔 10 分钟改成 20 分钟（`EXCHANGE_RETRY_MIN = 20*60`）。
用户随即指出这是给一个本不该存在的参数改值——**兑换没有自己的节奏**。

### 00:05 回滚：兑换改回「伴随买」

删除 `EXCHANGE_RETRY_MIN`。计划级兑换条目的到点时刻 = 同一批开工/买入的时刻，
本轮没有开工批次则为 now；失败退避走全局 `fail_backoff_minutes`。
测试改为 `test_exchange_retry_uses_common_backoff` /
`test_exchange_follows_batch_time`。详见 `docs/CUSTOM_LOOP.md` 同节。

