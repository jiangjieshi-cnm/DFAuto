# DFAuto 行情数据层实测报告（market/sources.py + store.py）

> 实测时间：2026-11-14 04:40–05:20（UTC+8）
> 代码：`src/dfauto/market/sources.py`（多源适配 + 名称归一 + 快照落盘）、
> `src/dfauto/market/store.py`（SQLite 历史库 + 趋势指标）
> 复用客户端：`market/zxfps_client.py`、`market/kkrb_client.py`
> 价格单位：**哈夫币（Havoc Coin, HB）**，全部为整数；时间一律 UTC+8。

---

## 0. TL;DR

| 数据源 | 可用性（实测） | 获取内容 | 延迟/更新 | 在 DFAuto 中的角色 |
|---|---|---|---|---|
| **zxfps** `tool.zxfps.com` | ✅ 200，免登录（需签名） | 全量 ~960 件物品现价 + 24h/7d/30d 涨跌 | 抓全量约 **12s**（4 线程）；站点刷新 1–10 min | **首选**（主源：全量+涨跌） |
| **moligod** `moligod.com` | ✅ 200（AES-GCM+gzip 加密 wire） | 232 条配方的产物价 + 材料价 + 设施升级材料价 | 快照 TTL 60s，抓取 **<1s** | **互补**（补 zxfps 缺失的材料价；含禁止交易材料的兑换折算价） |
| **kkrb** `kkrb.net` | ✅ 200（需 Cookie+CSRF POST） | 四设施 Top1 配方（材料单价/产物价）+ 10 个子弹曲线 + 4 个收集品现价 | 曲线 20 min/点，页面约每天更新 | 备用（补兑换材料价） |
| **dfapi** `dfapi.eleven.icu` | ✅ 200（kkrb 镜像） | 同 kkrb | 单次 **3~45s** 波动 | 最后兜底 |

`fetch_all()` 实测结果（2026-11-14 05:07）：主源 zxfps **963** 条 + moligod 补 **82** 条 =
**1045** 条报价，耗时约 13s；`.300 BLK TTV`、`高级燃料`、`航天冷却剂`、`海盗弯刀`、
`盒装挂耳咖啡` 全部可解析（高级燃料在 zxfps 为 0 价=禁止交易，由兑换链/ moligod 折算）。

关键价格样例（哈夫币，同一时点不同源可能相差几分钟的价格）：

| 物品 | zxfps | moligod | kkrb/dfapi | 备注 |
|---|---:|---:|---:|---|
| `.300 BLK TTV` | 7,427 | 7,427 | 7,347 | 工作台 5 级弹 |
| `.300 BLK TAC-TX` | 5,793 | 5,793（moligod 名 `金.300BLK`） | 5,793 | 工作台 5 级弹 |
| 高级燃料 | **0（禁止交易）** | 93,116–93,774（兑换折算） | 93,116（“军需处兑换”） | 只能军需处兑换 |
| 航天冷却剂 | 343,713 | 338,139 | 343,713 | 交易行可买 |
| 海盗弯刀 | 26,137 | 未提供 | 未提供 | 高级燃料兑换材料 |
| 盒装挂耳咖啡 | 346,327 | 未提供 | 346,327 | 高级燃料兑换材料 |

> 禁止交易物品（高级燃料、中级/高级子弹生产零件、燃油等）在 zxfps 返回
> `price=0, isGet=0, oid=0`，**不是 0 元**；DFAuto 将其标记为“无交易行价”，
> 成本改由军需处兑换链或配方快照折算。

---

## 1. zxfps（首选，全量行情）

- 站点：`https://tool.zxfps.com`，接口前缀 `/api/sjz`，全部 GET。
- 鉴权：无 Cookie，但每个请求必须带签名参数 `token` + `timestamp`：

  ```python
  SALT = "私自使用，后果自负！我方保留起诉权利！"
  ts = int(time.time() + server_offset)                # 服务器只认当前秒，窗口约 -2s~+8s
  token = md5(f"{ts}{md5(f'{query}{ts}').hexdigest()}{SALT}")
  url = f"{base}/api/sjz/item_list?{query}&token={token}&timestamp={ts}"
  ```

  query 的参数**顺序参与签名**，必须与站点一致（`item_list`：`a,top,p,grade`）。
- 时钟：本机偏差 >3s 会 403；客户端用 `HEAD /` 的 `Date` 头校时并在 403 时重试。
- 响应：`Content-Type: text/plain; charset=utf-8`，body 是 JSON
  `{"code":0,"message":"成功","msg":"成功","data":...}`；未知路径返回 **200 + 空 body**。
- 本次使用的接口：
  - `GET /api/sjz/item_list?a=<ammo|gun|helmet|armor|chest|bag|consume|collection>&top=1-2&p=<页>&grade=-1`
    每页 10 条，`data[]` 字段：`id/name/price/bl/day_7_price/day_7_bl/day_30_price/day_30_bl/isGet/oid/grade`
  - 字段语义：`price`=交易行现价；`bl`=24h 涨跌%；`day_7_bl`=现价相对 7 日窗口起点涨跌%；
    `day_30_bl`=30 日涨跌%；`isGet=0/oid=0` ⇒ 游戏内禁止交易（price 恒 0）。
- 限流：实测 0.05s 间隔、4 线程并发 8 个分类无 429；仍建议 ≤5 req/s。
- 代码路径：`sources.fetch_zxfps()` 用 `ThreadPoolExecutor(4)`，每个分类一个 `ZxfpsClient`
  （各自校时），全量约 12s；`fetch_item(name, slow=True)` 才走全量目录兜底。
- 落盘：`research/market/samples/zxfps_<YYYYmmdd_HHMMSS>.json`（含全部报价）。

## 2. moligod（加密快照，配方级全价）

- 接口：`GET https://moligod.com/api/market/special-ops-snapshot`
  - 请求头：`accept: application/octet-stream`，建议 UA
    `DeltaHarvestAdvisor/1.0 (personal low-frequency client)`。
  - 响应头（实测）：
    `Content-Type: application/octet-stream`、`Cache-Control: public, max-age=5`、
    `X-Special-Ops-Key: go-rewrite-special-ops-wire-v1`、
    `X-Special-Ops-Wire: aes-gcm+gzip`、`X-Special-Ops-Ttl: 60`、
    `X-Special-Ops-Generated-At: <ms>`、`X-Special-Ops-Raw-Gzip-Bytes: <n>`。
- **wire 格式 v1**：`[0x01][12B IV][ciphertext][16B GCM tag]`，payload = `gzip(json)`。
  - `key = sha256(响应头 x-special-ops-key 的 UTF-8 字节)`（32B，AES-256）
  - `AAD = b"special-ops-snapshot-v1"`
  - 解密：`AES-256-GCM(key, IV, ciphertext, tag, AAD)` → gunzip → JSON。
  - 实测 wire 31,183B（gzip 31,154B）→ 解密后 JSON 约 620KB，232 条配方，**耗时 <0.2s**。
  - 实现：`sources.aes_gcm_decrypt()` 为**纯 Python** AES-256-GCM（venv 无 cryptography/
    pycryptodome，不新增依赖）；已用 NIST GCM/AES 测试向量校验。
    注意 GCM 的 GHASH 输入必须是 **ciphertext**（不是 plaintext），且 tag = E(K,J0) xor GHASH。
- 解密后 JSON 结构：

  ```text
  {
    "status": "ok", "total": 232, "generated_at": 1794602660159, "ttl_seconds": 60,
    "encoding": "...", "filters": {"levels": [1,2,3], "places": ["armory",...]},
    "place_levels": [ {place, level, condition, requirements:[{name, display_name,
                        required_count, current_price, last_update, has_price, price_source}]} ],
    "recipes": [{
      "output_name": ".300 BLK TTV", "output_current_price": 7427,
      "output_last_update": "2026-11-14 04:43", "output_grade": "5",
      "output_item_id": 24905, "per_count": 120, "period_hours": 8,
      "duration_seconds": 28800, "fee_rate": 0.13,
      "required_level": 3, "place": "workbench", "formula_id": 372850003,
      "materials": [{"name":"高级燃料","required_count":1,"current_price":93116,
                     "last_update":"...","has_price":true,"price_source":"1m"}],
      "estimated_material_cost": 436364, "estimated_revenue": 889560,
      "estimated_fee": 115643, "estimated_profit": 337553
    }]
  }
  ```

- 特点：名称与游戏一致（`.300 BLK TTV`），材料价覆盖**禁止交易材料**（高级燃料按兑换成本
  93,116/个折算）；**无 24h/7d/30d 涨跌**、无全量物品（只有配方产物/材料/升级材料，约 300 种）。
- 代码路径：`sources.fetch_moligod_snapshot()` / `fetch_moligod()`；落盘
  `research/market/samples/moligod_<ts>.json`。

## 3. kkrb / dfapi（备用）

- kkrb 接口（两步）：
  1. `GET https://www.kkrb.net/?viewpage=view%2Foverview` → 下发 `PHPSESSID`、`csrf_token` Cookie；
  2. `POST https://www.kkrb.net/getOVData`，body `globalData=false`（form-urlencoded），
     头 `X-Requested-With: XMLHttpRequest`、`X-CSRF-Token: <cookie>`、`Referer/Origin`；
     响应 `{"code":1,"msg":"获取成功","data":{...}}`（约 200KB）。
  - 注意：直接 `GET /getOVData` 会 **404**，必须按上面流程带 Cookie+CSRF。
- dfapi：`GET https://dfapi.eleven.icu/getOVData`，返回 `{"data": {...}}`，与 kkrb 同构，
  **实测响应 3~45s 波动**（超时放宽到 120s），仅作最后兜底。
- `data` 字段（两源一致）：
  - `spData.{tech|workbench|pharmacy|armory}`：四设施当前 Top1 配方，
    `itemName/ singlePrice / perCount / productionTime / requiredLevel /
    totalMaterialLists[{itemName,count,perPrice,totalPrice}] / profit / priceCurve`；
  - `sphData`：同 spData（带 hourlyProfit）；
  - `hapData`：10 个子弹的现价 + 20 分钟粒度曲线；
  - `smpData`：4 个高价值收集品（移动电缆/镜头/航天冷却剂/盒装挂耳咖啡）现价+曲线；
  - `ariiData`：研发部门集市兑换活动价；
  - `dtaData`：5 种子弹配方；
  - `bdData`：地图密码（与 zxfps 相同，可交叉校验）。
- **与任务描述的差异**：kkrb/dfapi 的 `getOVData` 并非“全物品价格列表”，
  而是四设施 Top1 配方 + 少量指定物品价格。DFAuto 的解析方式：
  `spData/sphData/dtaData` 的材料 `perPrice` → 材料价，`singlePrice` → 产物价；
  `hapData/smpData/ariiData` → 直接现价，并用 `priceCurve` 推算 1d/7d/30d 涨跌（不足则 None）。
- 代码路径：`sources.fetch_kkrb()`（复用 `KkrbClient.fetch_overview`）、`sources.fetch_dfapi()`。

---

## 4. 物品名清洗与别名

源之间名称有差异（空格/全角括号/等级后缀/颜色前缀/“军需处兑换”后缀），统一在
`sources.norm_name()` 处理，quotes 的 key 即归一化名：

- NFKC（全角→半角）、去零宽字符、`（）`→`()`、压缩空白、去 `*`；
- 去末尾 `(5级)` / `(军需处兑换)` / `(全新)` 等后缀；
- 别名表 `sources.alias_map()`（节选）：

  | 别名 | 规范名 | 说明 |
  |---|---|---|
  | `.300BLK TTV` / `.300 BLK TTV*` / `300 BLK TTV` | `.300 BLK TTV` | 空格/星号变体 |
  | `.300BLK` / `.300 BLK` | `.300 BLK TAC-TX` | zxfps 制造接口的简写 |
  | `金.300BLK` | `.300 BLK TAC-TX` | moligod 颜色命名（5 级，价对齐 5,793） |
  | `紫.300BLK` / `蓝.300BLK` | `.300 BLK FMJ` / `.300 BLK V-Max` | moligod 颜色命名（4/3 级） |
  | `高级燃料(军需处兑换)` | `高级燃料` | kkrb 后缀 |

- `lookup_item_ex(quotes, name)` 依次尝试：精确 → 归一化 → 别名 → 包含式模糊匹配，
  并返回匹配方式；planner 对 `fuzzy` 匹配会扣一点 confidence 并在报告备注。

## 5. 价格库（store.py）

- 默认 `data/prices.db`（SQLite）：

  ```sql
  CREATE TABLE quotes(name TEXT, price INTEGER, ts REAL, source TEXT, bucket INTEGER,
                      PRIMARY KEY(name, bucket));   -- bucket = int(ts // 60)
  ```

- 幂等：同一 `(name, 分钟)` 只保留第一次写入（`INSERT OR IGNORE`）；`price<=0` 不入库。
- `PriceStore.record(quotes)` / `history(name, days=30)` / `trend(name) -> Trend`：
  - `Trend.last / min_7d / max_7d / pct_rank_30d / slope_7d(%/天) / volatility(%) / samples`；
  - 30 日分位 0=历史最低；7 日斜率用价格对天数的线性回归（相对均价折算 %/天）；
  - 波动率=相邻报价涨跌幅的样本标准差（%）。
- 多次运行 `python -m dfauto.planner` 会累积历史，planner 自动优先用 30 日分位 + 7 日斜率
  计算保值分；历史不足 5 个样本时退回 zxfps 的 7/30 日涨跌。

## 6. 如何换源 / 调参

- 换源顺序：`config/config.yaml`

  ```yaml
  market:
    source_order: ["zxfps", "moligod", "kkrb", "dfapi"]
    refresh_seconds: 600      # fetch_all 内存缓存 TTL
    sell_discount: 0.98
    fee_rate: 0.13
  ```

  `fetch_all()` 按顺序尝试，第一个成功者为主源；之后自动用 moligod 补主源缺失的物品
  （主源为 moligod 时用 kkrb 补兑换材料价）。全部失败抛 `MarketUnavailable`。
- 代码入口：

  ```python
  from dfauto.market import fetch_all, fetch_core, fetch_item, PriceStore
  quotes = fetch_all()                 # 全量（~13s，带 600s 缓存）
  quotes = fetch_all(force=True)       # 强制刷新
  quotes = fetch_core()                # 快速源 moligod+kkrb（<2s，GUI 用）
  q = fetch_item(".300 BLK TTV")       # 单物品核价（游戏中用）
  ```
- 离线复算：`python -m dfauto.planner --quotes-json research/market/samples/<source>_<ts>.json`
  （`sources.load_quotes_json()` 可读任意快照）。
- 单源自检：`python -m dfauto.market.sources --source moligod`。

## 7. 已知限制与风险

1. zxfps 是个人工具站：无 SLA、签名可能改；403 时客户端自动校时重试一次。
2. zxfps 全量目录不含部分可制造材料（如“高分子布料”“血氧仪”等），由 moligod 补价。
3. moligod 是第三方聚合快照（TTL 60s），材料“当前价”对禁止交易物品是**兑换成本折算值**，
   不是交易行成交价；报告中已按来源标注。
4. kkrb/dfapi 只覆盖 Top1 配方与少量物品，**不能**单独支撑全量计划；dfapi 响应可能 40s+。
5. 各源刷新时点不同：同一物品可能相差几分钟的价格，planner 统一用主源价、补源只补缺失项。
6. 合规：全程只读公开 HTTP 数据；不登录游戏、不读内存、不操作游戏进程。

## 8. 实测命令与产物

```powershell
# 验收：拉真实行情 → 存 data/prices.db → 生成 data/plan.json + data/plan_report.md
cd D:\DELL\Documents\DFAuto
.\.venv\Scripts\python.exe -m dfauto.planner

# 快速模式（仅 moligod+kkrb，约 1-2s）
.\.venv\Scripts\python.exe -m dfauto.planner --fast

# 测试
.\.venv\Scripts\python.exe tests/test_planner.py
.\.venv\Scripts\python.exe tests/test_store.py
```

> 环境说明：venv 里没有 pytest（且不新增依赖），测试脚本自带 `assert` + `main()`，
> 也可 `python -m pytest tests`（若另行安装 pytest）。
> `src/` 已通过 `venv/Lib/site-packages/dfauto_src.pth` 加入 venv 的 import 路径，
> 因此项目根目录下可直接 `python -m dfauto.planner`，无需设置 `PYTHONPATH`。

