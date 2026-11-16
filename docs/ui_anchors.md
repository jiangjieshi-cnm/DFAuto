# 《三角洲行动》游戏内 UI 点击路径锚点库

> 研究日期：2026-11-14（UTC+8）｜只读研究：未运行游戏进程、未发送任何键鼠输入。
> 配套数据：`D:\DELL\Documents\DFAuto\data\ui_anchors.json`（14 个界面 + 6 条导航链 + 10 条 ESC 层级）
> 截图素材：`D:\DELL\Documents\DFAuto\research\oss\screens\`（8 张界面图 + `extra/` 补充 + `templates/` 按钮模板）
> 路径说明：`D:\` 根目录只读，实际落地根目录为 `D:\DELL\Documents\DFAuto\`。

---

## 0. 界面清单与"最可靠 OCR 关键词"（主定位手段）

原则：**OCR 文本关键词是第一定位手段，坐标只在关键词命中后用于点击/裁剪 ROI**。关键词均取"抗丢字"版本（见 §1.3）。

| # | 界面（id） | 最可靠的 2-3 个 OCR 关键词 | 判别探针 ROI（归一化） | 坐标来源 |
|---|---|---|---|---|
| 1 | 启动器 `launcher` | **开始游戏** | 无（整窗 OCR 按文字中心点击） | DeltaCrafting LaunchFlow |
| 2 | 模式选择 `mode-select` | **战役模式**；点「烽火地带」 | (0.04,0.655,0.23,0.055) | DeltaCrafting anchors |
| 3 | 活动公告 `promo-announce` | **继续**（公告底部） | (0.42,0.925,0.16,0.062) | DeltaCrafting anchors |
| 4 | 3D 基地 `safehouse` | **开始游戏**、**Tab** | (0.38,0.89,0.24,0.10) | DeltaCrafting anchors |
| 5 | 大厅 `lobby` | **行前备战**、**特勤处**（入口） | (0.79,0.865,0.18,0.062) upscale 1.5 | DeltaCrafting anchors |
| 6 | 特勤处总览 `specops-home` | **升级制造**、**空闲中**、**技术中心** | (0.06,0.075,0.14,0.07) | DeltaCrafting + DeltaForceSS 像素 |
| 7 | 制造页 `production` | **全部类型**、**一键补齐**、**生产** | (0.04,0.08,0.27,0.075) | DeltaCrafting + DeltaForceSS 像素 |
| 8 | 一键补齐清单 `replenish-popup` | **补齐清单**、**交易行**、**总价** | (0.19,0.20,0.17,0.10) | DeltaCrafting + DeltaForceSS 像素 |
| 9 | 领取结算 `collect-result` | **奖励**、**获得奖励**、**继续** | (0.40,0.185,0.20,0.09) | DeltaCrafting anchors |
| 10 | 中止确认 `abort-confirm` | **不退回**、**中止** | (0.36,0.40,0.28,0.075) | DeltaCrafting anchors |
| 11 | 仓库满 Toast `warehouse-full` | **仓库空间不足** | (0.42,0.135,0.18,0.065) | DeltaCrafting anchors |
| 12 | 交易行 `market` | **交易行**、**请输入想要查找的商品**、**购买** | 顶栏 y<0.12 / 搜索框区域 | DeltaForce-SS-Auto 相对区域 |
| 13 | 部门/军需处 `department-quartermaster` | **军需处**、**部门任务**、**兑换** | 无（OCR 关键词导航） | lhdd7536 fork 像素 |
| 14 | 仓库 `warehouse` | **仓库**、**整理**、**确认** | 无（OCR 关键词） | lhdd7536 fork 像素 |

截图覆盖：特勤处总览 ×2、制造页 ×3（技术中心/制药台/防具台）、一键补齐弹窗、部门/军需处、交易行购买页（见 §6）。

---

## 1. DeltaCrafting 的"界面识别 + 校准"机制（照这个思路做）

DeltaCrafting 是 MIT 许可、唯一把锚点做成**可校准数据文件**的实现。核心思想：**界面 = 一个探针(probe) + 若干点位(points) + 若干区域(rois)**，探针是"某 ROI 的 OCR 文本必须包含某关键词"；坐标全部存**客户区归一化比例**，与分辨率解耦；数据文件带 `calibrated` 门禁与 `revision` 版本号，未校准拒绝执行自动化。

### 1.1 数据结构（`anchors.json`，节选）

```json
"production": {
  "probe": {"roi": {"x":0.04,"y":0.08,"w":0.27,"h":0.075}, "mustContain": "全部类型"},
  "points": {"action-button": {"x":0.90,"y":0.881}},
  "rois": {
    "list-area":    {"x":0.046,"y":0.178,"w":0.254,"h":0.742},
    "detail-title": {"x":0.325,"y":0.148,"w":0.165,"h":0.056},
    "action-button":{"x":0.82,"y":0.85,"w":0.15,"h":0.062},
    "remaining-time":{"x":0.795,"y":0.788,"w":0.175,"h":0.062}
  }
}
```

### 1.2 关键实现代码（≤40 行，L0/AnchorTable.cs）

```csharp
public sealed class TextProbe {                 // 界面判据：ROI 里 OCR 出 MustContain 即认为在该界面
    public NRect Roi { get; set; } = new();
    public string MustContain { get; set; } = "";
    public double Upscale { get; set; } = 2.0;  // 不同字号最稳定的 OCR 放大倍率不同
}
public sealed class ScreenSpec {                // 一个界面的全部锚点
    public TextProbe Probe { get; set; } = new();
    public Dictionary<string, NPoint> Points { get; set; } = [];
    public Dictionary<string, NRect> Rois { get; set; } = [];
    public NPoint Point(string name) => Points[name];
    public NRect  Roi(string name)   => Rois[name];
}
public sealed class AnchorTable {
    public bool Calibrated { get; set; }        // false → 拒绝执行（不用占位坐标乱点）
    public int Revision { get; set; }           // 内置表比本地副本新 → 备份并替换
    public StateKeywords Keywords { get; set; } = new();
    public Dictionary<string, ScreenSpec> Screens { get; set; } = [];
    public ScreenSpec Screen(string name) => Screens[name];
}
// 归一化 → 物理像素（客户区矩形 left/top/width/height）
public static class PixelMapper {
    public static (int X, int Y) ToPixel(NPoint p, int left, int top, int width, int height) =>
        (left + (int)Math.Round(p.X * width), top + (int)Math.Round(p.Y * height));
    public static (int X, int Y, int W, int H) ToPixelRect(NRect r, int width, int height) {
        int x = Math.Clamp((int)Math.Round(r.X * width), 0, width - 1);
        int y = Math.Clamp((int)Math.Round(r.Y * height), 0, height - 1);
        int w = Math.Clamp((int)Math.Round(r.W * width), 1, width - x);
        int h = Math.Clamp((int)Math.Round(r.H * height), 1, height - y);
        return (x, y, w, h);
    }
}
// 编排层门禁（AutomationCoordinator）：未校准直接抛错
if (requiresCalibration && !_probe.Anchors.Calibrated)
    throw new StepFailedException("前置检查", "锚点尚未校准(anchors.json calibrated=false)。");
```

界面判定实现：`WhichScreenAsync()` 一次截帧、对候选界面依次 OCR 各自 `Probe.Roi`，返回第一个文本包含 `MustContain` 的界面名（一次截帧多次判定，避免时间错位）；`IsOnAsync()` 是单界面版。

### 1.3 关键词设计（从实测误读反推，直接照抄这份表）

| 场景 | 不要用 | 要用（抗丢字） | 原因 |
|---|---|---|---|
| 补齐弹窗 | 一键补齐清单 | **补齐清单** | 「键」字常被 OCR 吞掉 |
| 领取结算 | 获得奖励 | **奖励** | 首字/词语可能丢 |
| 中止确认 | 是否中止 | **不退回** | 该弹窗独有且不易误判 |
| 制造页 | 已解锁 | **全部类型** | 生产中「已解锁」标题会消失 |
| 大厅 | 进行游戏/开始 | **行前备战**（1.5x） | 1080p 2x 会把「战」读成「找」 |
| 模式选择 | 烽火地带 | **战役模式** | 大字被合并读成「亠地带」 |

另：OCR 文本先 normalize（去所有空白、全角冒号/逗号折半角），再做包含匹配；同形字折叠（0/O、1/I/l、×→X、毛→6）在**比较用规范形**里做，显示文本不动。

### 1.4 校准流程（`docs/构建与校准指南.md` 摘要）

1. 游戏手动开到目标界面 → 程序"截图并识别当前画面"，保存**整帧 PNG + 全文 OCR**（`%LocalAppData%\...\shots`）。
2. 用看图工具量像素坐标，换算比例：`x = 像素X ÷ 客户区宽`、`y = 像素Y ÷ 客户区高`（客户区不含标题栏）。
3. 逐界面填 `probe/points/rois`，核对 `keywords` 与游戏实际措辞一致。
4. 把 `calibrated` 改 `true` 保存；程序按文件修改时间**热重载**，无需重启。
5. 惯例：先"仅启动到大厅"→"进入特勤处"→"立即执行一轮"，每步失败都留 `fail-*.png` + `.txt`。

---

## 2. 两套坐标交叉验证（DeltaForceSS 像素 vs DeltaCrafting 归一化）

DeltaForceSS（GPL-3.0）用 1920×1080 固定像素；DeltaCrafting（MIT）用 2560×1440 标定的归一化比例。两者对**特勤处四设施槽位**的落点高度接近，可互相印证（同一布局、不同标定/版本）：

| 设施 | DeltaForceSS free 像素(1920) | 换算 normalized | DeltaCrafting 槽位 normalized | 差异 |
|---|---|---|---|---|
| 技术中心 | (240,436) | (0.1250, 0.4037) | (0.1435, 0.3956) | ~35px / 9px |
| 工作台 | (592,436) | (0.3083, 0.4037) | (0.3300, 0.3956) | ~42px / 9px |
| 制药台 | (240,788) | (0.1250, 0.7296) | (0.1435, 0.7164) | ~35px / 14px |
| 防具台 | (592,788) | (0.3083, 0.7296) | (0.3300, 0.7164) | ~42px / 14px |

结论：**槽位网格 2×2、位于页面左中区域**的结论一致；差异来自版本/标定，自研应以自己屏幕重新标定，不直接取任一方数值。四设施命名映射：`tech=技术中心`、`work(DeltaForceSS)/workbench=工作台`、`medical/pharmacy=制药台`、`armor/armory=防具台`。

DeltaForceSS 其他像素（1920×1080，已换算）：

| 元素 | 像素 | normalized |
|---|---|---|
| 页面探针 `tech_dep_region` | (194,252,90,35) | (0.101,0.233,0.047,0.032) |
| 配方列表 OCR 区 `list_point/size` | (182,162,348,816) | (0.095,0.15,0.181,0.756) |
| 单条配方标称尺寸 `item_size` | (368,84) | (0.192,0.078) |
| 列表滚动悬停点 `list_black_spot` | (110,540) | (0.057,0.50) |
| 「生产」按钮 `build_position` | (1682,950) | (0.876,0.880) |
| 一键补齐总价 OCR 区 `price_point/size` | (834,734,250,38) | (0.434,0.680,0.130,0.035) |
| 点价购买 `price_position` | (964,750) | (0.502,0.694) |
| 缺料图标（3/4 材料两套）`buy_points` | (846,856)/(886,856) | (0.441,0.793)/(0.461,0.793) |

> 注意：DeltaForceSS 的 `dash_page` 坐标是其"制造总览页"版本；`lhdd7536` fork 把探针从 `[194,252,90,35]` 微调到 `[194,245,90,35]`，说明**探针也需随版本重标**。

---

## 3. 各界面锚点明细

> 完整机器可读版见 `data/ui_anchors.json`；此处只列最常用界面。所有 ROI 为归一化 `{x,y,w,h}`（客户区）。

### 3.1 大厅 `lobby` → 特勤处入口（重点）

- 判别：右下 `行前备战` 探针 ROI (0.79,0.865,0.18,0.062)、**upscale 1.5**（默认 2x 会误读「战→找」）。
- 进特勤处：点顶栏「特勤处」→ normalized **(0.4375, 0.0507)**（2560×1440 实机 = 1120,73；1920×1080 ≈ 840,55）。
- OCR fallback：在顶栏 `y < 0.12H` 内找「特勤处」文字点其中心。截图证实顶栏顺序：开始游戏 / 仓库 / 特勤干员 / **部门** / **交易行** / **特勤处** / 改枪台。
- 返回大厅：特勤处总览点顶栏「开始游戏」`back-to-lobby` **(0.09, 0.0507)**。

### 3.2 特勤处总览 `specops-home`

- 判别：`升级制造` ROI (0.06,0.075,0.14,0.07)；DeltaForceSS 旧版用 `技术中心` 探针 (0.101,0.233,0.047,0.032)。
- 点位（DeltaCrafting 标定）：四设施槽位 `(0.1435,0.3956) / (0.33,0.3956) / (0.1435,0.7164) / (0.33,0.7164)`；`back-to-lobby (0.09,0.0507)`。
- 槽位 ROI（判"空闲中/倒计时/可领取"）：四块各 `(0.055|0.241, 0.309|0.629, 0.178, 0.175)`。
- 状态分类（建议）：含 `空闲中/空闲` → 未开工；能解析 `HH:MM:SS` → 制造中；有"时间形"文本但解析失败 → Unknown（重读，**不可判可领取**）；否则最长物品名 ≥2 字 → 可领取。
- 左侧页签：**升级 / 制造 / 收藏**；升级 tab 下同屏还有 仓库、指挥中心、训练中心、靶场、潜水中心、收藏室 等设施入口（截图可见）。

### 3.3 制造页 `production`（四设施同布局）

| 元素 | 归一化 | 说明 |
|---|---|---|
| 界面探针 | (0.04,0.08,0.27,0.075) `全部类型` | 顶部筛选栏 |
| 配方列表 OCR 区 | (0.046,0.178,0.254,0.742) | 左侧列表 |
| 详情标题 ROI | (0.325,0.148,0.165,0.056) | 选中后校验物品名 |
| 右下操作按钮 ROI | (0.82,0.85,0.15,0.062) | 文字即状态 |
| 剩余时间 ROI | (0.795,0.788,0.175,0.062) | 开工前=制造时长；开工后=剩余时间 |
| 按钮点击点 | (0.90,0.881) | 与 ROI 配套 |
| DeltaForceSS 「生产」按钮 | (0.876,0.880) | 交叉验证 |
| DeltaForceSS 列表区 | (0.095,0.15,0.181,0.756) | 交叉验证 |

三态按钮（**唯一状态真值**）：`一键补齐`=缺料 → 打开补齐弹窗；`生产`=可开工；`中止`=已在制造（异常）。开工成功判据 = 按钮变「中止」，然后读剩余时间；点击行后必须用详情标题强校验，防止选错行。截图可见的列表元素：筛选栏（价格/品质/全部类型）、「已解锁」分组、物品行（图标+名称+数量角标+置顶 ↑ 图标）、详情（名称、参考价格、交易行最低价、大图）、底部「材料」清单。

### 3.4 一键补齐清单 `replenish-popup`

- 判别：`补齐清单` ROI (0.19,0.20,0.17,0.10)。
- 确认购买：底部绿色总价按钮 normalized **(0.50,0.699)**（DeltaForceSS 点价购买点 `(0.502,0.694)` 交叉验证）。
- 布局（截图确认）：标题「⚠ 一键补齐清单」+ 右上 X；每行 [✓] [图标] [名称+来源（交易行/军需处兑换）] [单价] [小计]；底部绿色总价按钮（点击=确认购买）。
- 安全规则：OCR 总价 → 可配 `max_purchase_total` 上限 → **只点一次**（有副作用禁止重试）→ 等待「生产」出现或「仓库空间不足」Toast。

### 3.5 领取结算 `collect-result` / 中止确认 / 仓库满

| 界面 | 判别 ROI | 关键词 | 动作 |
|---|---|---|---|
| 领取结算 | (0.40,0.185,0.20,0.09) | 奖励 / 获得奖励 / 继续 | 点底部「继续」**(0.501,0.957)** 或 Space；关闭后可能回生产页(需再 ESC)或回总览 |
| 中止确认 | (0.36,0.40,0.28,0.075) | 不退回 / 中止 / 取消 | 点右侧「中止」**(0.582,0.622)**；坐标未校准(0,0)时拒绝点 |
| 仓库满 Toast | (0.42,0.135,0.18,0.065) | 仓库空间不足 | 立刻中止本轮 + 通知，禁止重复购买/领取 |

---

## 4. 交易行 / 军需处（无全校准坐标，按"关键词 + 相对区域"实现）

### 4.1 交易行 `market`

- 进入：顶栏「交易行」（`y<0.12H` 找文字点击）。
- 判别关键词：`交易行` / `请输入想要查找的商品` / `购买`；页面 tab：购买 / 出售 / 交易记录。
- 分类：收集品 / 电子物品 / 医疗道具 / 工具材料 / 家居物品 / 工艺藏品 / 资料情报 / 能源燃料 / 消耗品。
- 相对区域（来自 DeltaForce-SS-Auto `exchange.py`，实测 3 列 × 6 行网格）：
  - 卡片区域 `(0.14,0.06)-(0.85,0.92)` → `{x:0.14,y:0.06,w:0.71,h:0.86}`
  - 列中心 x ≈ **0.25 / 0.49 / 0.74**；行 y ≈ 0.17~0.85
  - 弹窗区域 `(0.22,0.28)-(0.80,0.95)` → `{x:0.22,y:0.28,w:0.58,h:0.67}`
  - 搜索框：OCR `请输入想要查找的商品`（x<0.22W）→ 点中心 → Ctrl+A → 剪贴板粘贴/Unicode 输入 → Enter；无缓存时兜底 `(0.115,0.13)`
  - 「兑换」按钮：先精确匹配（`y>0.8H`、`x>0.7W`、fuzzy≥0.85），失败放宽；按钮置灰=已兑换/不可用，**不点**
  - 折扣：从弹窗「兑换成本/预估」解析百分比，`< min_discount_percent`（默认 20%）不换
- 缺口：**「上架/出售」流程没有任何开源实现**（只有截图与 UI 关键词）。自研已在
  `src/dfauto/anchors.py::ANCHORS["market"]` 补了一套 `points/rois` 兜底值（购买/出售 tab、
  搜索框、数量 +/-、购买/上架/确认上架、价格输入、确认弹窗），**全部标注"待校准"**，
  以 OCR 文本定位为主，首次实机需按真实交易行 UI 重标。

### 4.2 部门/军需处 `department-quartermaster` + 仓库整理

路径（截图 + fork `core/replenishment.py` 双重确认）：**顶栏「部门」→「军需处」→ 部门卡片（战斗/医疗/后勤/战术，研发部门每日 12:00/20:00 刷新）→「收集品/特殊道具」→ 物品 → 数量+ / 填满 / 购买（两次，第二次是确认弹窗）→ ESC →「仓库」→「整理」→「确认」。**

坐标（lhdd7536 fork config.yaml `replenish_coords`，1920×1080 像素；归一化已换算进 JSON）：

| 元素 | 像素(1920) | 归一化 |
|---|---|---|
| 顶栏「部门」`dep_tab` | (580,55) | (0.3021,0.0509) |
| 「军需处」`quartermaster` | (464,107) | (0.2417,0.0991) |
| 医疗部门卡片 `medical_dep` | (555,680) | (0.2891,0.6296) |
| 收集品 tab `collectibles_tab` | (327,127) | (0.1703,0.1176) |
| 钛合金物品 `titanium_alloy.click` | (1173,481) | (0.6109,0.4454) |
| 钛合金数量区 `quantity_region` | (1668,774,12,19) | (0.8688,0.7167,0.00625,0.0176) |
| 高级燃料物品 `advanced_fuel.click` | (305,699) | (0.1589,0.6472) |
| 高级燃料数量区 `quantity_region` | (1593,774,12,19) | (0.8297,0.7167,0.00625,0.0176) |
| 数量+ `increase_btn` | (1762,833) | (0.9177,0.7713) |
| 填满 `fill_btn` | (1638,935) | (0.8531,0.8657) |
| 购买 `buy_btn` | (1057,754) | (0.5505,0.6981) |
| 仓库 tab `warehouse_tab` | (319,50) | (0.1661,0.0463) |
| 整理 `sort_btn` | (1210,904) | (0.6302,0.8370) |
| 确认整理 `confirm_sort` | (1749,957) | (0.9109,0.8861) |

> 数量只占 12×19 px，OCR 必须 `--psm 7 -c tessedit_char_whitelist=0123456789`（fork 原实现），且多遍读取；这类坐标来自 S10~S11 时代 fork，S12 需复核。

---

## 5. 从大厅进特勤处 & ESC 返回层级

### 5.1 冷启动 → 大厅 → 特勤处

```
启动器(OCR「开始游戏」→点击, ≤2次)
  → 模式选择(点「烽火地带」0.27,0.382)
  → [活动公告 ESC×N ≤8]
  → 3D 基地(Tab)
  → 大厅(探针「行前备战」)
  → 顶栏「特勤处」(0.4375,0.0507)   ← 进特勤处主入口
  → 特勤处总览(探针「升级制造」/「技术中心」)
```

### 5.2 ESC 层级（`from → action → to`）

| 从 | 动作 | 到 | 证据 |
|---|---|---|---|
| 领取结算 | 点「继续」(0.501,0.957) / Space | 生产页 或 特勤处总览（两分支都要校验） | CollectFlow；DeltaForceSS/Space |
| 生产页 | ESC | 特勤处总览 | CraftStartFlow.EscBackToHome；DeltaForceSS craft() |
| 一键补齐弹窗 | ESC（失败路径）；成功后自动回生产页 | 生产页/总览 | CraftStartFlow；DeltaForceSS buy_material() |
| 中止确认 | 点「取消」；ESC 仅推断 | 生产页 | AbortFlow（未实现 ESC，属 gap） |
| 特勤处总览 | 点顶栏「开始游戏」(0.09,0.0507) | 大厅 | anchors.json back-to-lobby |
| 活动公告 | ESC | 下一张公告/继续加载 | LaunchFlow（专用预算 ≤8） |
| 交易行（搜索/详情） | ESC（多次 + 页面判定重试） | 上级页面，最终回特勤处/主界面 | DeltaForce-SS-Auto `_back_to_search/_return_to_teqin` |
| 部门/军需处 | ESC | 主界面（补货代码 ESC 后点「仓库」tab） | core/replenishment.py |
| 大厅 | ESC（打开菜单，未验证） | 未获取 | gap |

---

## 6. 截图素材清单（离线 OCR/模板测试用）

主清单 8 张（`research/oss/screens/`，文件名=界面语义）：

| 文件 | 界面 | 尺寸 | 来源 | 用途 |
|---|---|---|---|---|
| `specops_overview_upgrade.png` | 特勤处总览（升级 tab，四设施槽位+倒计时） | 893×551 | [9game S7 制造/上交速览](https://www.9game.cn/sjzxd/11527312.html) | 槽位/等级/其他设施入口 OCR |
| `specops_overview_states.png` | 特勤处总览（技术中心「空闲中」+制药台/防具台倒计时） | 859×548 | 同上 | 状态分类（空闲中/倒计时） |
| `production_tech_center.png` | 技术中心制造页（筛选栏/列表/参考价格） | 600×291 | [游民星空 S7 制造任务攻略（9game 转载）](https://www.9game.cn/sjzxd/11551995.html) | 列表+筛选栏+详情 OCR |
| `production_pharmacy.png` | 制药台制造页 | 600×287 | 同上 | 制药台列表 OCR |
| `production_armor_station.png` | 防具台制造页 | 600×284 | 同上 | 防具台列表 OCR |
| `replenish_popup.png` | 一键补齐清单弹窗（含总价按钮） | 1237×801 | [ali213 阿萨拉牌盒兑换攻略](https://3g.ali213.net/gl/html/1789477.html)（游侠） | 标题/材料行/总价按钮 OCR |
| `department_quartermaster.png` | 部门/军需处（顶栏+二级tab+四部门卡片） | 1237×801 | 同上 | 军需处导航关键词/相对布局 |
| `market_purchase.png` | 交易行购买页（分类 tab + 商品网格 + 价格） | 902×556 | 9game 攻略 | 交易行关键词/网格布局 |

补充（`screens/extra/`）：
- `production_tech_center_photo.jpg` —— GitHub issue #10 用户实拍（3000×4000 手机照片）的技术中心制造页，含筛选栏/已解锁/PEQ-2 列表/置顶图标，适合做**低质量真实样本**鲁棒性测试。
- `market_item_detail.png` —— 交易行物品详情（液压破门器/飞行员眼镜/典雅咖啡杯等）。
- `replenish_popup_crop.png` —— 补齐弹窗裁切版。

按钮模板（`screens/templates/`，来自 [delta_auto](https://github.com/133SingalJia/delta_auto) 仓库 `images/`）：`btn_free.png`、`btn_space_continue.png`、`btn_create.png`、`btn_has_created.png`、`btn_add.png`、`btn_confirm_exit.png`、`tab_teqinchu.png`、`tab_continue.png`、`tab_upgrade_dept.png`、`tab_fenghuo.png`、`btn_wegame_start.png` —— 可用于模板匹配方案对照测试。

> 说明：GitHub issues 里另外 5 张（issue #6/#8/#9）是终端报错/桌面照片，非游戏界面，已丢弃；两张游戏照片保留在 `extra/`。攻略站图片有裁切/压缩，**不建议直接作为坐标标定基准**，只作 OCR/关键词回归测试集。

---

## 7. 待补项与风险

待补（`ui_anchors.json::known_gaps`）：
1. 交易行「上架/出售」流程：无任何开源实现，需自行标定+实机验证。
2. 领取结算若多页/带动画：逐页节奏与等待时间未获取。
3. 大厅/部门/交易行 的完整 ESC 返回层级未在单一实现中验证。
4. 军需处 `replenish_coords` 来自 S10~S11 时代 fork，S12 未复核。
5. 研发部门（12:00/20:00 刷新）特殊道具界面无坐标。
6. 无仓库提交的游戏截图数据集；现有截图分辨率/裁切不一。

风险：
- 只按坐标点击 → 赛季 UI 更新会错点（DeltaForceSS 每赛季换 config）→ **关键词为主、坐标为 fallback**。
- 同一文字跨界面出现（`开始游戏` 在启动器/基地/顶栏）→ 必须"ROI 探针 + 关键词"联合判定，不可全局找词点击。
- 中文 OCR 全角/半角与空格敏感 → 先 normalize 再比对；数字类（总价/库存）必须白名单+多遍+上限保护。
- 16:9 之外直接拒绝；1920 客户区可能 1919×1080（1px 偏差实测），ROI 换算要 clamp。

---

## 8. 参考

- DeltaCrafting（MIT）：https://github.com/ixekico/DeltaCrafting ｜`src/DeltaCrafter.Core/Data/anchors.json`、`L0/AnchorTable.cs`、`L2/ScreenProbe.cs`、`L2/LaunchFlow.cs`、`L2/SpecOpsNavFlow.cs`、`L2/CollectFlow.cs`、`L2/CraftStartFlow.cs`、`L2/AbortFlow.cs`、`docs/构建与校准指南.md`
- DeltaForceSS（GPL-3.0）：https://github.com/yi-zelin/DeltaForceSS ｜`main.py`、`config.yaml`、`readme.md`
- lhdd7536 fork（GPL-3.0）：https://github.com/lhdd7536/DeltaForceSS ｜`config.yaml::replenish_coords`、`core/replenishment.py`
- DeltaForce-SS-Auto：https://github.com/hebingking/DeltaForce-SS-Auto ｜`exchange.py`、`reader.py`、`workshop.py`
- delta_auto：https://github.com/133SingalJia/delta_auto ｜`images/` UI 模板
- 攻略/截图来源：https://www.9game.cn/sjzxd/11527312.html ｜ https://www.9game.cn/sjzxd/11551995.html ｜ https://3g.ali213.net/gl/html/1789477.html ｜ https://a.9game.cn/sjzxd/10506422.html（军需处/部门说明）
- issue 截图：https://github.com/yi-zelin/DeltaForceSS/issues/10
- 数据结构：`D:\DELL\Documents\DFAuto\data\ui_anchors.json`
