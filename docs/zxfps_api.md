# 三角洲行动工具站 tool.zxfps.com — 数据来源与接口逆向报告

> 实测时间：2026-11-14 04:40–05:00（UTC+8）
> 结论先行：**该站所有行情数据都来自同源 XHR 接口 `/api/sjz/*`，无需登录、无需 Cookie，签名算法已完整还原，Python 可直接调用。**
> 客户端实现：`src/dfauto/market/zxfps_client.py`；全量抓取：`research/zxfps/fetch_all.py`；报告：`research/zxfps/report.md`。

---

## 0. TL;DR（给 DFAuto 的结论）

| 需求 | 是否可得 | 接口 |
|------|----------|------|
| 子弹当前价 + 24h/7d/30d 涨跌 | ✅ | `/api/sjz/item_list?a=ammo` |
| 制造产物当前价 + 7/30 日涨跌 | ✅ | `/api/sjz/item_list`（各分类）/ `/api/sjz/price` |
| 特勤处 4 台“每小时利润/总利润” | ✅ | `/api/sjz/manufacture?t=1..4` |
| 材料价格（航天冷却剂/海盗弯刀/挂耳咖啡/初级子弹零件/高性能燃油） | ✅ | `/api/sjz/item_list` |
| 材料价格（高级燃料/中级·高级子弹生产零件/燃油） | ❌ 游戏内**禁止交易** | 接口返回 `isGet=0, oid=0, price=0`，无历史；`item_info.desc` 明写“禁止交易”。**kkrb 备用源按“军需处兑换成本”给出估值：高级燃料 93,116/个**（见 §7） |
| 历史价格曲线 72h / 7d / 30d | ✅ | `/api/sjz/hour?id=` / `/api/sjz/day?id=&day=7|30` |
| 配方 / 材料消耗明细 | ❌ zxfps 不提供 / ✅ **kkrb 备用源提供**（四设施当前最赚产物 + 5 种子弹） | `/api/sjz/*` 无；`kkrb_client.py` → `getOVData`（见 §7.1） |
| 地图密码 / 钥匙卡补货预测 / 子弹自选包收益 | ✅ 附带 | `/api/sjz/map_pwd`、`keys_day`、`ammo_pack` 等 |

关键数字（2026-11-14 04:53 抓取，哈夫币）：

| 物品 | id | 现价 | 24h | 7d | 30d |
|------|----|------|-----|-----|-----|
| .300 BLK TAC-TX | 16 | 5,793 | +8.42% | +6.92% | +16.61% |
| .300 BLK TTV | 1757 | 7,427 | +5.69% | +17.76% | +22.42% |
| .300 BLK TIV | 1732 | 1,827 | −1.88% | −7.12% | −40.82% |
| .300 BLK FMJ | 35 | 1,792 | −7.25% | −8.90% | +13.27% |
| .300 BLK V-Max | 57 | 317 | −12.43% | −15.92% | −27.46% |
| 航天冷却剂 | 1458 | 343,713 | −3.90% | +5.71% | −12.94% |
| 海盗弯刀 | 258 | 26,137 | −5.27% | +12.53% | −21.77% |
| 盒装挂耳咖啡 | 214 | 346,327 | −9.20% | −7.06% | −9.20% |
| 初级子弹生产零件 | 322 | 20,158 | −15.15% | −17.65% | −12.50% |
| 高性能燃油 | 1253 | 146,146 | 0% | 0% | 0%（长期停更） |
| 高级燃料 | 237 | 禁止交易 | — | — | — |

当前全站最赚制造（04:53 快照，实时值见 `research/zxfps/report.md`）：**工作台 .300BLK（id16，5 级）约 40,199/小时，321,593/批（8h）**。

---

## 1. 站点结构

- 外层壳 `https://www.zxfps.com/tool/tool?url=https%3A%2F%2Ftool.zxfps.com` 只是“准星代售”的 iframe 包装页（46KB HTML），**不承载数据**。
- 真正站点 `https://tool.zxfps.com`：
  - **不是 Nuxt**。HTML 里是 `vue-2.6.14.min.js` + `element-ui` + `jquery-1.11.1` + `axios-1.6.5` + `crypto-js` + `token.js`，服务端直出（SSR 静态 HTML），页面数据全部由浏览器内 XHR 拉取。
  - 首页 `/sjz/` 与 `/` 返回同一份 HTML（29,865 B）。
  - 二级页面统一路由为 `/sjz/v/<menu-key>`，例如 `/sjz/v/ammo`、`/sjz/v/manufacture?t=1`、`/sjz/v/keys_day`。菜单共 31 个 key。
  - 页面里没有任何数据内嵌（无 `__NUXT__` / `window.__INITIAL_STATE__`），必须调接口。
- 关键静态资源：
  - `/static/js/token.js`（36,234 B，`jsjiami.com.v5` 混淆）：定义 `GetPath()`，**所有 API 的签名器**。
  - `/static/js/crypto-js.min.js`（48,316 B）：`GetPath` 内部用 `CryptoJS.MD5`。
  - `/static/js/axios-1.6.5.js`、`/static/js/highcharts.js`（价格曲线）。

---

## 2. 签名算法（已还原，可直接复现）

### 2.1 浏览器侧

页面 head 内联脚本：

```js
var BaseApiHost = "";                      // 空 => API 与页面同源
var TimeUnix = 1794602463;                 // 页面生成时的服务器时间
var TimeUnixBD = Math.round(new Date().getTime()/1000);
var TimeUnixDiff = TimeUnixBD - TimeUnix;  // 客户端与服务器的时钟差
function GetTimeUnix(){ return Math.round(new Date().getTime()/1000) - TimeUnixDiff; }
```

`token.js` 中的 `GetPath(query)` 返回：

```
query 非空:  ?<query>&token=<token>&timestamp=<ts>
query 为空:  ?token=<token>&timestamp=<ts>
token = md5( str(ts) + md5( query + str(ts) ) + SALT )
ts    = GetTimeUnix()  ≈ 服务器当前 Unix 秒
SALT  = "私自使用，后果自负！我方保留起诉权利！"
```

SALT 与公式的取得方式：用 Node 沙箱加载 `crypto-js.min.js` + `token.js`，把 `CryptoJS.MD5` 换成会打印入参的包装函数，再调用 `GetPath("id=1")`，得到两次 MD5 的真实输入：

```
MD5 input: ["id=11794603000"]
MD5 input: ["17946030006cad326a7e570be2581e7663ce9b572a私自使用，后果自负！我方保留起诉权利！"]
GetPath("id=1") = ?id=1&token=cddd5f6e7cb8631defbfffe37681d391&timestamp=1794603000
```

复现脚本见 `research/zxfps/run_token4.js`（本机 Node v24 实测可跑）。

### 2.2 Python 版（客户端已内置）

```python
import hashlib, time
SALT = "私自使用，后果自负！我方保留起诉权利！"
def sign(query: str) -> str:
    ts = int(time.time())
    token = hashlib.md5(f"{ts}{hashlib.md5(f'{query}{ts}'.encode()).hexdigest()}{SALT}".encode()).hexdigest()
    return f"?{query}&token={token}&timestamp={ts}" if query else f"?token={token}&timestamp={ts}"

url = "https://tool.zxfps.com/api/sjz/manufacture" + sign("t=1")
```

### 2.3 签名注意事项

| 事项 | 实测结果 |
|------|----------|
| 时间窗 | **极窄**。以本机时钟 `now` 为基准：`-2s ~ +8s` 全部成功，`-3s` 及更早全部 HTTP 403；`+60s` 也 403。服务器只认“当前秒”。 |
| 时钟偏差 | 本机比服务器慢 3s 就会 403。客户端用 `HEAD /` 的 `Date` 头计算 `offset = server - local`，403 时自动重算并重试。 |
| 参数顺序 | **参与签名，必须与站点原始顺序一致**。`item_list` 为 `a,top,p,grade`，`item_top` 为 `num,a,top,grade`，`day` 为 `id,day`。 |
| URL 编码 | 查询串里目前只有 ASCII；保持原始 `key=value` 直接拼接、不要二次编码，否则 token 对不上。 |
| token 复用 | 同一 `(query, ts)` 的 token 是确定值，窗口内可复用；但建议每次请求重新计算。 |
| 认证 | 不需要 Cookie / 登录 / Referer（不带 Referer 也 200）。UA 可省略，但建议带浏览器 UA。 |

---

## 3. 接口清单

### 3.0 通用约定

- Base：`https://tool.zxfps.com`，统一前缀 `/api/sjz`
- 方法：全部 **GET**
- 响应头：`Content-Type: text/plain; charset=utf-8`（不是 application/json），body 为 UTF-8 JSON
- 响应包络：

```json
{"code":0,"message":"成功","msg":"成功","data": ...}
```

- `code` 非 0 时 `msg` 给原因；**未知路径返回 HTTP 200 + 空 body**（不是 404），客户端必须判空。
- 无 `Access-Control-Allow-Origin` 头 → 浏览器跨域调用会被拦，只能服务端 / 本地脚本用。
- 未发现请求频率限制；实测 0.1~0.25s 间隔连续 400+ 次请求无 429，仍建议 ≤ 5 req/s。

### 3.1 接口表

| # | 路径 | 参数 | data 形态 | 用途 / 备注 |
|---|------|------|-----------|-------------|
| 1 | `/api/sjz/item_list` | `a`(ammo/gun/helmet/armor/chest/bag/consume/collection，钥匙卡时留空)、`top`(默认 `1-2`)、`p`(页,从1)、`grade`(-1=全部；钥匙卡不用)、`mid`(钥匙卡分类0-6) | `count` + `data: [...]`，每页 10 条 | 全量物品行情，**含 24h/7d/30d 涨跌** |
| 2 | `/api/sjz/item_info` | `id` | 对象：`name/m_type/grade/weight/width/length/desc/pic` | 物品详情；`desc` 会写“禁止交易” |
| 3 | `/api/sjz/price` | `id` | `{price, bl, day_7_price, day_7_bl, day_30_price, day_30_bl}` | 单物品价格摘要（轻量） |
| 4 | `/api/sjz/hour` | `id` | `{a:[72个"YYYY-MM-DD HH时"], b:[72个价格]}` | 近 72 小时逐小时曲线 |
| 5 | `/api/sjz/day` | `id`, `day`(7 或 30) | `{a:[日期], b:[价格]}` | 近 7/30 天日线（今天为最新采样点） |
| 6 | `/api/sjz/manufacture` | `t`(1/2/3/4) | 数组：`id,name,grade,period,price,price_hour,oid,pic,primaryClass,secondClass,secondClassCN,isGet` | 特勤处制造收益：`price`=总收益/批，`price_hour`=每小时收益，`period`=小时 |
| 7 | `/api/sjz/item_top` | `num`(站点写死5)、`a`(空=全品类,`ammo`=只子弹)、`top`(空/`1`/`7-1`/`7-2`/`30-1`/`30-2`)、`grade`(-1) | 数组：`id,name,price,bl,grade,oid,pic,isGet` | 涨跌榜 Top5；`7-1`=7日跌幅榜，`7-2`=7日涨幅榜，`1`=当日变化 |
| 8 | `/api/sjz/ammo_pack` | 无 | `{包名: [{id,name,num,price,sy_price,bl,grade,oid,pic}]}` | 子弹自选包收益（9 种包） |
| 9 | `/api/sjz/ammo_day` | `mid`(0)、`grade`(-1) | 24 个 `{hour, data:[{id,name,grade,price,...}]}` | 子弹低价补货预测（按小时） |
| 10 | `/api/sjz/ammo_zr_yc` | `grade`(-1) | 数组：`{data:[{id,name,price,...}]}` | 昨日倒子弹最高收益（8 条） |
| 11 | `/api/sjz/keys_day` | `mid`(0-6) | 24 个 `{hour, data:[{id,name,mid,grade,price,...}]}` | 钥匙卡低价补货预测 |
| 12 | `/api/sjz/keys_day_yc` | `mid`(0-6) | 结构同上 | 【明日】钥匙卡预测（mid=0 实测空） |
| 13 | `/api/sjz/map_pwd` | 无 | `{a:["4256","2026-11-14"], b:..., c:..., d:..., e:..., f:...}` | 今日 6 张地图密码 |
| 14 | `/api/sjz/jzv3_gunList` | 无 | `{data:[...], time:...}` | 卡战备系统：枪械列表 |
| 15 | `/api/sjz/jzv3_pj` | 无 | 数组 | 卡战备：配件 |
| 16 | `/api/sjz/jzv3_tj` | 无 | 数组（5 条） | 卡战备：统计 |
| 17 | `/api/sjz/jzv3_zb` | `lv`(0/1/2/3/5) | `{data:[...], time:...}` | 卡战备：装备（按等级） |
| 18 | `/api/sjz/item_jz_list` | `a`(JSON 数组字符串如 `[1,2,3,4,5,6]`)、`top`(0/1)、`p`、`n` | `count` + `data:[...]` | “物品单格价值”排行 |

### 3.2 关键字段语义（已用日线序列交叉验证）

| 字段 | 含义 |
|------|------|
| `price` | 当前交易行价格（哈夫币）。`item_list` 里就是最新价。 |
| `bl` | **24h 涨跌 %** = 现价 ÷ 日线最新点（今天）− 1。验证：id16 现价 5793，日线今日 5343 → +8.42% ✓ |
| `day_7_price` / `day_7_bl` | 7 日窗口**起点**价格 / 现价相对它的涨跌。验证：5793/5418−1 = +6.92% ✓ |
| `day_30_price` / `day_30_bl` | 30 日窗口起点价格 / 涨跌。验证：5793/4968−1 = +16.61% ✓ |
| `price_hour` | 每小时收益 = `price / period`（四舍五入；四台全部吻合，最大误差 <1） |
| `period` | 制造耗时（小时） |
| `isGet` / `oid` | `1`/非 0 表示游戏内可交易；`0/0` 表示无交易行对象（禁止交易或未开放） |
| `grade` | 品级 1–6 |

> 样例文件：`research/zxfps/samples/`（148 个原始 JSON，含各接口响应；`_manifest.json` 为清单）。

### 3.3 页面 → 接口映射

| 页面 | 路由 | 调用的接口 |
|------|------|-----------|
| 经济学日报（首页） | `/sjz/`、`/sjz/v/index` | `keys_day`、`map_pwd`、`manufacture?t=1..4`、`item_top`（全品类+子弹，各周期） |
| 特勤处 技术中心/工作台/制药台/防具台 | `/sjz/v/manufacture?t=1..4` | `manufacture?t=` |
| 子弹列表 | `/sjz/v/ammo` | `item_list?a=ammo&top=1-2&p=&grade=-1` |
| 子弹涨跌 Top | `/sjz/v/ammo_pay` | `item_top?num=5&a=ammo&top=1-1/1-2/7-1/7-2/30-1/30-2&grade=` |
| 昨日倒子弹最高收益 | `/sjz/v/ammo_zr_yz` | `ammo_zr_yc?grade=` |
| 子弹自选包收益 | `/sjz/v/ammo_top` | `ammo_pack` |
| 子弹低价补货预测 | `/sjz/v/ammo_day`、`/sjz/v/zb_ammo_day` | `ammo_day?mid=&grade=` |
| 钥匙卡列表 | `/sjz/v/keys` | `item_list?a=&top=1-2&p=&mid=` |
| 钥匙卡补货预测 / 明日预测 | `/sjz/v/keys_day`、`/sjz/v/zb_keys_day` / `..._yc` | `keys_day?mid=` / `keys_day_yc?mid=` |
| 武器/头盔/护甲/胸挂/背包/消耗品/收集品 | `/sjz/v/gun` 等 | `item_list?a=gun/helmet/armor/chest/bag/consume/collection` |
| 物品单格价值 | `/sjz/v/item_jz` | `item_jz_list?a=[1..6]&top=&p=&n=` |
| 卡战备系统 | `/sjz/v/zb_ss` | `jzv3_tj`、`jzv3_pj`、`jzv3_gunList`、`jzv3_zb?lv=` |
| 我的关注 | `/sjz/v/follow` | `price?id=`（本地 localStorage 保存关注列表） |
| 价格曲线弹窗（所有列表页） | — | `hour?id=`（72h）、`day?id=&day=7/30` |

---

## 4. 物品名与游戏内名称对应

### 4.1 命名规律

- zxfps 的 `item_list` 名称与游戏内交易行名称**基本一致**（例：`.300 BLK TAC-TX`、`航天冷却剂`、`海盗弯刀`）。
- 但 **`manufacture` 接口的 name 字段被站点二次简化**，存在大量重名，必须用 `id` 回查 `item_list` 才唯一：
  - t=2（工作台）里出现 5 条 `.300` 相关记录，其中 3 条都显示为 `.300BLK`（id=16/35/57），另两条为 `.300 BLK TIV`(1732)、`.300 BLK TTV`(1757)。
  - 正确写法：`.300BLK`(5级) = id 16 = 物品表里的 `.300 BLK TAC-TX`。
- 口径/弹药规格：`manufacture.secondClassCN` 给出游戏内口径名，`.300BLK` 家族 = **`7.62x35mm`**（`secondClass=ammo7.62x35`）。

### 4.2 关键物品对照表（zxfps id ↔ 名称 ↔ 可交易性）

| id | zxfps 名称 | 分类 | 可交易 | 备注 |
|----|-----------|------|--------|------|
| 16 | .300 BLK TAC-TX | ammo | ✅ | 工作台产物显示名 `.300BLK`(5级) |
| 35 | .300 BLK FMJ | ammo | ✅ | 工作台显示名 `.300BLK`(4级) |
| 57 | .300 BLK V-Max | ammo | ✅ | 工作台显示名 `.300BLK`(3级) |
| 1732 | .300 BLK TIV | ammo | ✅ | 工作台显示 `.300 BLK TIV` |
| 1757 | .300 BLK TTV | ammo | ✅ | 工作台显示 `.300 BLK TTV` |
| 1342/1343 | .300BLK SUB_4 / SUB_3 | ammo | ⚠️ isGet=1 但 price=0 | 无行情（活动/未开放），不要当 0 元用 |
| 237 | 高级燃料 | collection | ❌ 禁止交易 | item_info.desc：“该物品可由盒装挂耳咖啡同其他材料一次性兑换三个，禁止交易” |
| 208 | 高级子弹生产零件 | collection | ❌ 禁止交易 | desc：“局内获得，禁止交易” |
| 263 | 中级子弹生产零件 | collection | ❌ 禁止交易 | 同上 |
| 292 | 燃油 | collection | ❌ 禁止交易 | — |
| 322 | 初级子弹生产零件 | collection | ✅ | 20,158 |
| 1458 | 航天冷却剂 | collection | ✅ | 343,713 |
| 258 | 海盗弯刀 | collection | ✅ | 26,137 |
| 214 | 盒装挂耳咖啡 | collection | ✅ | 346,327 |
| 1253 | 高性能燃油 | collection | ✅ | 146,146（30 日无变化，疑似停更/控价） |

> 统计：全站约 1,000+ 个物品（每次抓取 1,014~1,027 条，随行情上下架波动），其中约 775 个 `price>0` 可交易，其余无价（禁止交易/未开放）。

### 4.3 为什么“禁止交易”物品没有价格？

`item_info.desc` 明确写“禁止交易”，接口返回 `isGet=0, oid=0, price=0`，`price`/`hour`/`day` 均无数据（`hour/day` 返回 `code=400, data=[]`）。
这类物品（高级燃料、中级/高级子弹生产零件、燃油）是**制造材料**，只能局内拾取或兑换，成本必须由配方反推；**zxfps 不公开配方与材料明细**（制造接口只给已扣材料后的收益），所以 DFAuto 若要做“材料级盈利计算”，需要另找配方数据（游戏数据挖掘或社区配方表）。

---

## 5. 更新频率与新鲜度

- 站点**未标注**刷新频率，接口也不返回 `is_get_time` 之类的抓取时间戳。
- 实测证据：
  - 04:47 抓取 `航天冷却剂` = 334,423；04:53 再抓 = 343,713（**6 分钟内已变化**）。
  - 04:53 与 04:55 两次 `manufacture` 收益也在变动，说明前端拿到的是滚动更新的行情。
  - `hour` 曲线最后一个点 = 当前小时（如 `2026-11-14 04时`）；`day` 曲线最后一点 = 今天。
- 推断：站点自己缓存/聚合上游行情（与 orzice/三角洲数据帝、kkrb 同源），**刷新粒度在 1–10 分钟量级**。DFAuto 建议缓存 60–300 秒，做盈利计算时现取现算。
- `高性能燃油` 30 日价格恒定 146,146 → 该物品可能长期无人交易（价格冻结），不要据此推断“无潮汐”。

---

## 6. 限制、风险与注意事项

1. **时间窗极窄**：本机时钟偏差 >3s 就会 403。必须校时 + 403 重试（客户端已实现）。
2. **无 CORS**：不能从浏览器网页直接调；DFAuto 若做前端页面，必须走本地后端代理。
3. **未知路径返回 200 空 body**：探测新接口时不能只看 HTTP 状态码，要判 `code==0` 且 body 非空。
4. **响应是 `text/plain`**：`requests.Response.json()` 仍可用（它按内容解析），但要显式 `resp.json()` 而不是依赖 header。
5. **签名参数顺序敏感**：自己拼 query 时保持站点顺序，否则 403。
6. **制造收益口径**：`price` 已经是“扣除材料成本后的净利润”（站点标题为“总收益/每小时收益”），但**没有配方**，无法核验材料成本构成；也没有“手续费”明细。
7. **重名陷阱**：`manufacture.name` 不可作为唯一键，必须用 `id`。
8. **禁止交易物品**：价格恒 0，不要参与盈利排序；否则会把“高级燃料=0 元”算成免费材料。
9. **站点是个人工具站**：无 SLA，接口可能随时改/加签名。建议保存原始 JSON 快照（fetch_all.py 每次落盘）便于回溯。
10. **合规**：只读公开 HTTP 数据，不涉及登录态、不触碰游戏进程，符合任务约束。

---

## 7. 备用数据源评估（若 zxfps 不可用）

| 数据源 | 可用性（2026-11-14 实测） | 字段/形态 | 更新频率 | 结论 |
|--------|---------------------------|-----------|----------|------|
| **zxfps**（本报告） | ✅ 200，免登录 | 见上，字段最全（价格+7/30 日+制造收益+历史） | 1–10 分钟级 | **首选** |
| `g.aitags.cn/manufacture` | ✅ 200（106KB SSR HTML） | 每台只展示 Top1 卡片：`技术中心/工作台/制药台/防具台` + `时利/总利`，如工作台 `.300BLK` 时利 40,199 / 总利 321,593（**与 zxfps 完全一致**，同源） | 页面实时渲染 | 只能做**交叉校验**，无全量/无历史 |
| **kkrb.net `getOVData`** | ✅ 200，需先取 `PHPSESSID` + `csrf_token` Cookie（**已接入**：`src/dfauto/market/kkrb_client.py`） | 见 §7.1：四设施配方（材料清单/单价/利润/每批数量）、子弹 20 分钟曲线、收集品现价、地图密码 | **20 分钟**粒度（priceCurve 每 20 分钟一个点，最新点滞后 ≤20 分钟） | **zxfps 的最佳补充**：补配方与材料成本（含高级燃料估值） |
| `orzice/DeltaForcePrice` `price.json` | ⚠️ `raw.githubusercontent.com` 连接被重置；镜像 `cdn.jsdelivr.net/gh/orzice/DeltaForcePrice@master/price.json` ✅ 200（175,574 B）。本机已存 `research/oss/DeltaForcePrice/price.json`（184,297 B，1,246 条） | `[{id, is_get_time, name, price, secondClassCN}]`，无 7/30 日涨跌、无制造收益 | 上游公告 **2026-01-11 停更**；实测数据时间戳 2026-01-10 → **已过期约 10 个月** | ❌ 不能做实时；只可当静态物品元数据/兜底 |
| `www.kkrb.net`（页面） | ✅ 200（148KB 一图流 HTML） | 图片/表格站，页面本身无公开 JSON；数据走 XHR `getOVData`（见上） | 20 分钟 | 走 `getOVData` 即可，不用解析页面 |
| `gamegrids.io/delta-force/zh/quartermaster/` | ❌ 403（Cloudflare “Just a moment...”） | — | — | 需无头浏览器过盾，放弃 |
| `delta.shopping/market` | ❌ 依赖自建 Worker + `ORZICE_TOKEN` 代理，未配置时 404 | — | 5 分钟缓存 | 不可直接用 |
| `orzice.com/work` 开放平台 | 🔑 需申请 TOKEN（work-api.apifox.cn 文档） | 实时物品价格/制造利润/价格曲线 | 10 分钟推送 | 有 token 时可作官方替代 |

**结论**：zxfps 是首选（免登录 + 全字段 + 历史曲线），**kkrb 是必需的第二源**（补配方/材料成本/更密的 20 分钟曲线）；其余只能交叉校验或作静态元数据。

### 7.1 kkrb 接入细节（已实现 `src/dfauto/market/kkrb_client.py`）

```
1) GET  https://www.kkrb.net/?viewpage=view%2Foverview     # 取 Cookie: PHPSESSID, csrf_token
2) POST https://www.kkrb.net/getOVData
   headers: X-Requested-With: XMLHttpRequest; X-CSRF-Token: <csrf_token>;
            Referer/Origin: https://www.kkrb.net; Content-Type: application/x-www-form-urlencoded
   body:    globalData=false
   resp:    {"code":1,"msg":"获取成功","data":{...}}   (~200KB)
```

`data` 结构：

| 字段 | 内容 |
|------|------|
| `spData.{tech,workbench,pharmacy,armory}` | 四设施**当前最赚产物**：`itemName/itemID/itemGrade/productionTime/requiredLevel/perCount(每批产量)/singlePrice/totalMaterialLists[{itemName,itemID,count,perPrice,totalPrice}]/totalMaterialValue/profit/yesterdayHighestPrice/priceCurve(20min)/pic` |
| `sphData` | 同上（含 pic） |
| `smpData` | 4 个收集品现价 + 昨日最高/最低 + 曲线：移动电缆/镜头/航天冷却剂/盒装挂耳咖啡 |
| `hapData` | 10 种子弹的 20 分钟价格曲线（504 点/7 天） |
| `dtaData` | 5 种子弹的制造配方（5.45x39mm BT、9x19mm RIP、12 Gauge 8.5mm 鹿弹、12 Gauge 独头 RIP、5.7x28mm R37.F） |
| `bdData` | 地图密码（与 zxfps `map_pwd` 完全一致，可交叉校验） |
| `ariiData` / `bcicData` | 研发部门集市兑换活动 / 容器能量表 |

**交叉验证**（2026-11-14 05:00，两站独立抓取）：

| 项目 | zxfps | kkrb | 说明 |
|------|-------|------|------|
| 工作台 .300BLK（id16）收益 | 330,957/批，41,369/h | 366,665/批（profit 字段）；材料 252,027 | 口径略不同（kkrb 未扣交易手续费，zxfps 扣），数量级一致 |
| .300 BLK TAC-TX 单发价 | 5,793 | 5,793 | 完全一致 |
| 航天冷却剂 | 343,713 | 343,713 | 完全一致 |
| 盒装挂耳咖啡 | 346,327 | 346,327 | 完全一致 |
| 地图密码 | a=4256,b=0831,c=8793,d=2375,e=8542,f=4236 | 同 | 完全一致 |

**kkrb 给出的 .300BLK（5 级）配方与材料单价**：

| 材料 | 数量 | 单价 | 小计 |
|------|------|------|------|
| 高级燃料 (军需处兑换) | 2 | 93,116 | 186,232 |
| 初级子弹生产零件 | 1 | 20,158 | 20,158 |
| 低级燃料 | 3 | 13,912 | 41,736 |
| 角磨机 | 1 | 3,901 | 3,901 |
| 合计 | | | **252,027**（每批 120 发，单发 5,793） |

其他材料单价（kkrb 配方口径）：特种钢 31,612 / 钛合金(军需处兑换) 28,619 / 芳纶纤维 23,745 / 无线便携电钻 30,445 / 原木木板 4,025 / 螺丝刀 2,741 / 镜头 449,761 / 移动电缆 275,391。

> `高级燃料`、`钛合金` 游戏内禁止交易，93,116 / 28,619 是 kkrb 用**军需处兑换成本**折算的估值，不是交易行价格。

---

## 8. 复现步骤（本目录已有脚本）

```powershell
# 1) 还原签名（Node 沙箱跑 token.js，打印 MD5 入参）
node research/zxfps/run_token4.js

# 2) 单接口探测
python research/zxfps/probe_signed.py

# 3) 全量抓取 + 报告
$env:PYTHONPATH = "D:\DELL\Documents\DFAuto\src"
python research/zxfps/fetch_all.py
```

- `research/zxfps/` 下脚本：`crawl_pages.py`（页面/接口发现）、`dump_js_calls.py`（页面→接口映射）、
  `run_token4.js`（签名还原）、`probe_signed.py` / `probe_details.py` / `probe_targets.py`（接口探测）、
  `probe_kkrb.py`（备用源 kkrb 接口复核）、`fetch_probe_all.py`（首轮全量）、`fetch_all.py`（正式全量+报告）、
  `verify_bl.py`（字段语义验证）、`test_client.py`（客户端功能自测）。
- `research/zxfps/data/latest/`：catalog / manufacture_t1..4 / tops / 预测 / history / kkrb_recipes / kkrb_materials / summary.json。
- `research/zxfps/samples/`：各接口原始 JSON 样例（`_manifest.json` 为清单，含 `kkrb_getOVData.json`）。
- 客户端：`src/dfauto/market/zxfps_client.py`（主源）、`src/dfauto/market/kkrb_client.py`（备用/配方源）。

---

## 9. 给 DFAuto 的接入 TODO

- [x] `zxfps_client.py`：签名/校时/重试/超时/UA、`fetch_ammo_prices()`、`fetch_craft_profit()`、`fetch_item_price()`、`fetch_price_history()`、全量目录、涨跌榜、预测类接口。
- [x] `kkrb_client.py`：配方/材料单价/20 分钟曲线（补 zxfps 缺口；`.300BLK` 每批 120 发、高级燃料估值 93,116）。
- [ ] 配方全量化：kkrb 只给“每设施 Top1 + 5 种子弹”，其余产物配方仍需游戏数据挖掘或社区配方表。
- [ ] 制造“净收益/小时”排序时，把 `price<=0` 的产物与禁止交易材料剔除（客户端已给 `tradable` 标记）。
- [ ] 定时任务建议 5 分钟抓一次 `manufacture + item_list(ammo/consume/collection)`，落 SQLite 做潮汐分析。
- [ ] 价格潮汐判定：用 `bl`(24h) / `day_7_bl` / `day_30_bl` 三档 + 72h 曲线斜率，识别“低点补货窗口”。
