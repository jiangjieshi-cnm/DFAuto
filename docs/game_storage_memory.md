# 游戏本体「存储层 + 内存」只读勘察报告

> 目的：了解游戏**非对局内容**（大厅/特勤处/交易行/仓库/部门/制造）的数据与 UI 结构，为自动化提供比 OCR 更稳的结构依据。
> 原则：**只读**。不写游戏目录、不写进程内存、不注入、不创建远程线程。
> 风险提示：游戏带 ACE 反作弊（ACE-BASE.sys / ACE-CORE.sys 等内核驱动）。外部读取受保护进程内存有被反作弊记录/判定的风险，
> 本次仅做一次只读扫描用于研究，**不要**把内存读取接入日常自动化循环。

---

## 1. 安装结构（`D:\WeGameApps\rail_apps\DeltaForce(2001918)`，130.3 GB）

| 目录 | 文件数 | 内容 |
|---|---|---|
| `DeltaForce` | 2438 | 游戏主体（UE5 工程目录） |
| `WeGameLauncher` | 341 | WeGame 拉起/下载器（tinydl、tcls、Tenio） |
| `icreate` | 306 | 录制/回放（cut / recorder-release） |
| `Engine` | 88 | UE 引擎 |
| `tiny_cache` / `TCLS` / `rail_files` | 24 / 12 / 8 | 启动器与热更清单 |

`DeltaForce/` 内部是标准 **UE5** 布局：
- `Binaries/Win64/`：`DeltaForceClient-Win64-Shipping.exe`、`DeltaForceClient-Win64-ShippingBase.dll`、Oodle（`oo2core_8_win64.dll`）、
  `AntiCheatExpert/`（ACE-BASE/ACE-CORE/ACE-GAME 等 **内核驱动**、SGuard）、GCloud、MSDK、CrashSight、CEF/WebView2。
- `Content/Paks/`：**391 个 .pak，共 118.8 GB**（UE5 pak v11）。
- `PackContent/Paks/`：补充/可选 pak（多为小包，UI 相关内容常在这里）。
- `Saved/`：**最有信息量的地方**（运行期数据、缓存、Lua 热更代码）。

### 1.1 pak 加密情况（只读探测）
- 所有抽查的 pak 都是 UE5 pak v11；**索引区 AES 加密**（`index_head` 为随机字节，非明文 entry 表）。
- 结论：**不解密 pak 就拿不到资源清单/数据表**。不推荐为自动化去逆向 pak 加密（既难又有反作弊风险）；
  需要的数据改用「Lua 字节码 + 内存 + OCR」三条路。

## 2. Saved 目录结构（约 1.2 GB）

| 目录 | 内容 | 对自动化的价值 |
|---|---|---|
| `Config/WindowsClient/` | `LuaConfig.ini`、`UserSystemSettingHD.ini` 等 61 个配置 | 中（UI 偏好/阈值，无业务数据） |
| `LuaSource/` | **59 个 Lua 5.3 字节码文件（1.8 MB）** | **高**：UI 业务逻辑（交易行/仓库/制造/商店）字符串常量全在 |
| `Dolphin/…/Paks/` | 17 个热更 pak（85 MB） | 中：热更内容（UE5 pak，索引同样加密） |
| `pixuicache/` | 196 个文件（6.8 MB），**HTTP 图片缓存**（PNG/JFIF + `_head` 响应头） | 低-中：道具图标缓存（hash 命名，无 URL） |
| `webcache_4692/` | CEF/WebView2 缓存（IndexedDB `v.qq.com`、JS code cache、Local Storage） | 低：登录/活动 web 页，不是交易行 |
| `Logs/` | 12 个 `DeltaForce.log`（212 MB） | **低**：日志内容是**加密/混淆字节**，非明文 |
| `ElectraCache / Gamelet / Cdn` | 约 410 MB | 低：SDK/活动/下载缓存 |
| `PSOCache` | 507 MB | 无（着色器缓存） |

### 2.1 `LuaConfig.ini`（277 行，可读）
与市场/仓库相关的键（账号键前缀 `5274418786527021473_`）：
```
CONFIG_KEY_PREFER_MARK_ITEM=True
CONFIG_KEY_PREFER_HIGH_VALUE_ITEM=True
CONFIG_KEY_PRICE_THRESHOLD=24262
WAREHOUSE_LAST_SELECT_TABS_TO_SORT=number_1_2_3_4_5_6_7_10
```
`UserSystemSettingHD.ini` 里同样有 `SafeBoxPriceThreshold=24262`。
→ 说明客户端有「价值阈值/仓库排序 tab 组」等概念，但**真实价格/物品数据不落盘**（服务器下发，只在内存）。

## 3. LuaSource：UI 业务层的结构金矿（静态、只读）

59 个文件全是 **Lua 5.3 字节码**（头 `\x1bLuaS`），**字符串常量明文**（共 57,025 条）。
文件名是二次编码（字节 → U+00XX 再 UTF-8），不影响分析：直接提取内容即可。

### 3.1 提取到的业务模块（说明 UI 架构分层）
```
DFM.Business.Module.StoreModule.Logic.StoreLogic         商店
DFM.Business.Module.InventoryModule.UI.MainV2.Warehouse  仓库
DFM.Business.Module.InventoryModule.UI.Extension.WarehouseExtSubPanel
DFM.StandaloneLua.BusinessTool.StructTool.ItemConfigTool 物品配置工具
DFM.StandaloneLua.BusinessTool.StructTool.ItemOperaTool  物品操作
DFM.Business.Module.CommonWidgetModule...                通用控件
DFM.Business.Module.ComparePriceModule.ItemSourcing.SourcingProvider / ComparePriceConfig
AuctionServer / ShopServer / ComparePriceServer / StoreServer   （服务器代理接口名）
TableManager / GetTable / MediaResTable                   （配置表读取）
```

### 3.2 交易行/仓库相关关键符号
- 价格：`GetSingleSellPrice`、`GetTotalSellPrice`、`GetShopDynamicGuidePrice`、`GetShopDynamicGuidePriceByGid`、
  `SetIsToPricePool`、`ComparePrice`、`itemPrice`、`bIsMoreThanPrice`、`_mapCurrency2SellPrice`、`_SetSellPrice`、`_RefreshSellPrices`。
- 出售流程：`WarehouseWithTab._OnSellBtnClicked` → `CheckSellBox` → `_StartSell` → `_CancelSell`/`_OnConfirmSellBtnClick`，还有 `_OnSellAllBtnClick`。
- 仓库：`AutoArrangeWarehouse`、`_WarehouseArrangeFaild`、`GetWarehouseWidget`、`BackToWarehouse`、`Slot_Warehouse_SellSub`。
- 交易：`ClearAuction`、`AuctionAutoBuyAllItems`、`AuctionAllItemsExpired`、`AuctionUnlockOneSlot`、`AuctionSetAveragePrice`、
  `ExchangeByItemId`、`CheckItemIdIsOnSell`、`CheckTransactionSellIsOpenById`。
- 制造/特勤处相关：`WBP_BlackSite_*`（BlackSite=特勤处）、`WBP_BlackSite_ProduceItemItem_C`（制造物品格）。

> 这说明：**交易行/仓库/制造的前端逻辑都在 Lua 里**，数据来自服务器（`AuctionServer/ShopServer/ComparePriceServer`）；
> 客户端本地只有 UI 配置与缓存。要改逻辑不可行也不应该；要「用」逻辑，走界面操作（我们的路线）。

## 4. 内存只读扫描结果（一次，管理员权限）

方法：`OpenProcess(PROCESS_VM_READ | QUERY_LIMITED_INFORMATION)` + `VirtualQueryEx` 枚举 + `ReadProcessMemory` 分块搜索，
单次扫描 540 MB / 10.4 s / 4522 个内存区，命中 400 条（截图与数据：`data/mem_hits*.json`、`data/mem_dumps/*.bin`）。
注意：普通权限进程 OpenProcess 直接 `error=5`（被保护）；**必须管理员**，且此行为有反作弊风险。

### 4.1 命中到的实时 UI/UObject 名称（比 OCR 更底层、可当「结构锚点」）
```
WBP_BlackSite_ProduceItemItem_C     特勤处-制造-物品格（图四制造页）
WBP_BlackSite_EnterDevice_C         特勤处-进入设施
WBP_AuctionSalesList                交易行-出售列表（上架/我的出售）
WBP_ShopItemTemplate_C              交易行-商品格
WBP_ItemDetailPanelBtn_C            物品详情按钮
WBP_ItemDetailCheckBox_C            物品勾选框   ← 出售用的「勾选」控件
WVP_Common_DragSelectedBox_C        拖拽选择框  ← 仓库批量选择
WBP_SlotCompTitle_C / MultiSelected_C / GreyMask_C   格子组件（标题/多选/灰罩）
WBP_CommonMessageTips_V6__wtTextContent_2            通用飘字
SourcingAuctionProvider:QueryQuotes fallback to AuctionServer cache   ← 报价查询走缓存回退
DFM.Business.Module.ComparePriceModule.ComparePriceConfig
Lua_Inventory_SellPriceText         出售价格文本（本地化 key）
```
另外直接命中到 UTF-16 的 **`.300 BLK TTV`**、**`交易行`**、**`参考价格`**、**`售位`** 等实时界面字符串。

### 4.2 对自动化的两个直接启发
1. **出售选择靠「勾选框/拖拽框」而不是单击**：`WBP_ItemDetailCheckBox_C`、`WVP_Common_DragSelectedBox_C` 说明
   上架时先勾选物品（或拖拽框选），再点「上架」；这也解释了之前单击物品只弹 tooltip、不进入上架对话框。
   → 自动化出售应改为：点物品格上的**勾选框**（格子左上角）→ 再点上架。
2. **报价查询有客户端缓存**（`QueryQuotes fallback to AuctionServer cache`）：说明交易行页面上的价格可能是缓存/回退值，
   与 zxfps 对不上时要以界面显示为准再做一次刷新（切换 tab/重新进详情）。

## 5. 结论与路线取舍

| 途径 | 可行性 | 风险 | 结论 |
|---|---|---|---|
| 解 pak（AES） | 技术上可行但成本高 | 高（逆向/反作弊） | ❌ 不做 |
| 读 Lua 字节码字符串 | ✅ 已做，信息量大 | 低（本地静态文件） | ✅ 作为结构参考/文案字典 |
| 反编译 Lua 逻辑 | 需 Lua5.3 反编译器 | 低-中 | ⏸ 有需要再做（如费率公式确认） |
| 读进程内存 | ✅ 已做一次 | **高**（ACE 可能判定） | ⚠ 仅研究，不接入自动化 |
| 日志 | 加密，不可读 | - | ❌ 无价值 |
| OCR（现有路线） | ✅ 稳定 | 低 | ✅ 自动化主路线 |

### 建议的自动化增强（基于本次发现）
1. 交易行出售流程改为「勾选/批量选择」路线（减少对单击 tooltip 的误判）。
2. 用 Lua 字符串里的本地化 key（如 `Lua_Inventory_SellPriceText`）建立**界面文案字典**，提升 OCR 锚点命中率（同义文案多套时优先匹配）。
3. 交易行价格确认时，若页面价与 zxfps 偏差 >5%，先切 tab/重进详情强制刷新，再读数。
4. 所有自动化仍以「截图+OCR+点击」为执行层，不依赖内存读取。

## 6. 本次产出的工具（全部只读）

| 工具 | 作用 |
|---|---|
| `tools/game_storage_scan.py` | 全目录清单 + 文本/二进制关键词扫描 → `data/game_storage_report.md` |
| `tools/game_deep_probe.py` | LuaConfig / 日志 / pixuicache / Dolphin pak 头探测 |
| `tools/lua_strings.py` | 提取 Lua 字节码字符串常量 → `data/lua_strings.jsonl`、`data/lua_keyword_hits.md` |
| `tools/lua_inspect.py` | 聚焦交易行/仓库/制造相关 Lua 符号 |
| `tools/pak_enc_probe.py` | pak 索引加密探测 |
| `tools/mem_open_test.py` | 权限探测（普通进程 error 5） |
| `tools/mem_probe.py` / `tools/mem_deep.py` | 管理员只读内存扫描 + 命中点转储 |
| `tools/analyze_mem.py` | 分析内存转储里的 UTF-16/ASCII 字符串与整数 |
