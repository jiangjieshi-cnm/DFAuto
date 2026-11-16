# 《三角洲行动》特勤处自动制造 —— 开源方案拆解与借鉴（Prior Art）

> 研究日期：2026-11-14（UTC+8）
> 研究方式：只读抓取/克隆公开仓库 + 公开数据接口，未运行任何游戏进程、未向游戏发送键鼠输入。
> 路径说明：本机 `D:\` 根目录对普通用户只读，原任务要求的 `D:\DFAuto\` 实际落地为 **`D:\DELL\Documents\DFAuto\`**，子目录结构不变。
> 本地材料索引：
> - 主仓库克隆：`D:\DELL\Documents\DFAuto\research\oss\DeltaForceSS\`
> - 对比仓库：`...\research\oss\DeltaCrafting\`、`...\DeltaForce-SS-Auto\`、`...\delta_auto\`、`...\shoucai\`、`...\df_desktop_assistant\`、`...\zhenxun_plugin_DFMInfo\`（lhdd7536 增强 fork 仅通过 GitHub API 读树/README，未本地克隆）
> - 价格仓库：`...\research\oss\DeltaForcePrice\`，样本 `...\research\oss\price_sample.json`
> - 结构化数据：`D:\DELL\Documents\DFAuto\data\recipes_oss.json`（232 条配方）、`...\data\layout_oss.json`（两套布局/锚点）

---

## 0. 结论速览（TL;DR）

| 问题 | 结论 |
|---|---|
| DeltaForceSS 实际架构 | 单文件 `main.py`（739 行）：dxcam 全屏截图 → OpenCV Otsu 二值化 → pytesseract(内置 Tesseract 5.5.0 + chi_sim) → rapidfuzz 模糊匹配 → pyautogui/keyboard 模拟键鼠。**没有状态机类**，是"每轮重新截图判断四设施状态 + 按队列开工"的轮询循环。 |
| 它靠什么定位 | 固定像素坐标 `config.yaml::departments_coords`，以 1920×1080 为基准，按 `屏幕宽/1920` 线性缩放，仅接受 1080p/1440p/2160p 且必须是 16:9（游戏分辨率=桌面分辨率，无边框/全屏）。 |
| 配方数据 | **DeltaForceSS 的 config 里没有配方**（无材料、数量、时长、手续费），只有 229 个物品名清单 + 页面坐标 + OCR 参数。232 条带材料/数量/时长的配方另从 moligod 加密快照解出，已写入 `data/recipes_oss.json`。 |
| price.json 现状 | orzice/DeltaForcePrice 已停更：README 写明 2026-01-11 停止，最后一次数据 2026-01-10 23:19（1246 条、5 字段、~11 分钟粒度），最后 commit 2026-01-15。3 个 fork 均无新增数据；jsDelivr 只镜像旧文件。替代源：kkrb.net 与镜像 `dfapi.eleven.icu`（实测 2026-11-14 仍实时）、moligod 快照（1 分钟级物料价）。 |
| 最值得借鉴 | ① 归一化锚点 + 界面探针(probe)的坐标体系；② "一帧多区域 OCR + 多遍共识 + 倒计时单调性校验"的抗误读设计；③ 把"生产/一键补齐/中止"三态按钮当作唯一状态真值 + 仓库满异常显式中止。 |
| 最该规避 | ① 固定像素坐标 + 单帧 OCR 定案（DeltaForceSS 路线，赛季必坏）；② 无金额上限的自动购买/无仓库满检测（会烧钱）；③ 宣称"截屏宏不会封号"——腾讯已明确将鼠标宏/自动化脚本列为外挂并封号，必须按高风险产品设计。 |

---

## 1. 开源仓库清单（许可证是关键）

| 仓库 | 语言/形态 | 许可证 | 活跃度（截至 2026-11-14） | 对我们的价值 |
|---|---|---|---|---|
| [yi-zelin/DeltaForceSS](https://github.com/yi-zelin/DeltaForceSS) | Python 单文件 + 打包 exe | **GPL-3.0** | 280★，最后 commit 2026-10-14（S11），Release v3.3（zip 108MB，含 Tesseract） | 主研究对象：完整可跑流程、坐标、OCR/输入细节、真实坑 |
| [ixekico/DeltaCrafting](https://github.com/ixekico/DeltaCrafting) | C# .NET8 / WinUI3 | **MIT** | 7★，v0.4.0（2026-07-30） | **架构范本**：L0-L3 分层、归一化锚点、多遍共识、调度、利润推荐 |
| [hebingking/DeltaForce-SS-Auto](https://github.com/hebingking/DeltaForce-SS-Auto) | Python（RapidOCR + ctypes SendInput） | 无 LICENSE（默认保留权利） | 3★，pushed 2026-11-08 | OCR 后端抽象、版面配对、一键补齐购买/兑换流程、多账号 |
| [133SingalJia/delta_auto](https://github.com/133SingalJia/delta_auto) | Python（easyocr + 模板匹配） | 无 LICENSE | 0★，pushed 2026-05-10 | "图片模板匹配"路线与 WeGame 启动自动化的对照 |
| [lhdd7536/DeltaForceSS](https://github.com/lhdd7536/DeltaForceSS)（增强 fork，公开版亦见 [liguangdangge-bit/DeltaForceSS](https://github.com/liguangdangge-bit/DeltaForceSS)） | Python + tkinter GUI | GPL-3.0 | 26★，pushed 2026-11-07 | 多账号/WeGame 切换/每日 2:00 军需处补货/GUI；说明"基于 yi-zelin（GPL v3）" |
| [maofaw/shoucai](https://github.com/maofaw/shoucai) | JS（Node + Web） | 无 LICENSE | 0★，pushed 2026-10-19 | 配方/价格/利润建模与"买料时机"，含 moligod 解密与 228 配方派生逻辑 |
| [coofly/df_desktop_assistant](https://github.com/coofly/df_desktop_assistant) | Rust + Tauri | 无 LICENSE | 0★，pushed 2026-10-10 | kkrb.net 全套会话抓取实现（备用） |
| [ThelevenFD/zhenxun_plugin_DFMInfo](https://github.com/ThelevenFD/zhenxun_plugin_DFMInfo) | Python 插件 | Apache-2.0 | 6★ | 免费数据镜像 `dfapi.eleven.icu` 的用法示例 |
| [orzice/DeltaForcePrice](https://github.com/orzice/DeltaForcePrice) | 数据仓库（price.json） | 无 LICENSE | 87★，**已停更** | price.json 字段与历史样本 |

许可证结论：
- **GPL-3.0 的 DeltaForceSS/增强 fork 只能"读思路"，不能把代码搬进闭源/自研产品**；照抄会触发 copyleft。
- **DeltaCrafting 是 MIT，最接近可合法借鉴的架构范本**（仍建议重写实现、保留版权声明）。
- 无 LICENSE 的仓库（DeltaForce-SS-Auto、delta_auto、shoucai、df_desktop_assistant、DeltaForcePrice）严格说是"保留所有权利"，只可学习思路，不可复制代码/数据文件；数据接口另行按各站 ToS 评估。

---

## 2. DeltaForceSS 深拆（主研究对象）

### 2.1 模块与运行流程（`main.py` 739 行，无类、无状态机）

```
[启动]
  beep → FindWindow('UnrealWindow','三角洲行动  ') → ShowWindow(SW_RESTORE)
  → set_screen_resolution()  # pyautogui.size() 必须是 1920x1080/2560x1440/3840x2160
  → scale_factor = 宽/1920，把所有 departments_coords 同比缩放
  → update_wait_list()       # user_config.yaml 每设施一个 [物品名, 次数] 队列
[每轮]
  dash_page():
    is_main_page()           # OCR 科技中心探针区域，含"技术中心"才算在制造总览页
    截图全屏 → department_status() ×4：
        区域 OCR 含"空闲中"        → -2 未开工
        倒计时区域 OCR "HH:MM:SS"   → 剩余秒数（制造中）
        读不到时间                  → -1 已完成
    对 -1：点 free 坐标 → sleep3 → 按 space（领取）→ sleep3 → 变 -2
    对 -2 且有队列：write_user_config() 队列 -1 → 点 free → list_page() 选物开工
    再观察一次四设施 → remain = min(剩余秒) + 30s → sleep(remain)（期间可 alt-tab 最小化）
[list_page 选物]
    循环 ≤100 次：截图列表区域 → Canny → HoughLinesP 找横线 → 按线切行
    → 逐行 Tesseract OCR → rapidfuzz 与 config 该分类物品名表比对
    → 命中目标且 score ≥ OCR_factors[设施] → 点该行 → craft()
    → 否则滚轮 -120×4；若"列表首行物品名与上次相同"（滚不动）→ 判定未找到并 ESC
[craft 开工]
    点行 → 截图找"缺料可购买"图标（3 材料/4 材料两套坐标，白色像素比 ≥5%）
    → 有：点购买入口 → OCR 清单总价 → 最多 11 次尝试点价购买（交易行波动/缺货/兑换物买不到）
    → 买齐后再点 build_position 开始制造；最后 ESC 回总览
```

要点：
- **不负责导航**：要求用户把游戏手动停在"特勤处制造总览页"，程序只做"总览→设施页→总览"的循环；不做启动器/登录/大厅/特勤处进入。
- **状态只有 3 种**，靠 OCR 关键字和倒计时解析推断；完成态没有"领取按钮"概念，直接点槽位再按 Space。
- **队列在 YAML 里**：`user_config.yaml` 形如 `tech: [[3/7可调倍率狙击镜, -1]]`，次数 -1 视为无限；每开工一次回写 YAML（用 ruamel.yaml 保注释）。
- 轮询节奏：一轮结束后 `min(剩余)+30s` 定时，程序自己不维护"下次完成时间"持久状态。

### 2.2 截图与窗口定位

| 项 | 实现 |
|---|---|
| 采集 | `dxcam.create()`（DXGI Desktop Duplication，直接读显存），`camera.grab(region=(x,y,x+w,y+h))`；失败 `None` 重试 3 次；支持全屏或区域 |
| 预处理 | `cv2.cvtColor(RGB2BGR/BGR2GRAY)` → **Otsu 阈值**（下限 50，全屏再 -10）→ 二值图；另有 `combined_binary`（二值 XOR 红色通道 Otsu）用于价格/材料弹窗 |
| 窗口 | `win32gui.FindWindow('UnrealWindow', '三角洲行动  ')`（注意标题带尾随空格）→ `ShowWindow(SW_RESTORE)`；无客户区几何换算，**默认游戏窗口=主屏且分辨率一致** |
| 分辨率约束 | 只认 16:9 三档；`scale_factor = 屏宽/1920`；README 明确"以游戏分辨率为准"；不支持普通窗口模式（像素转换函数全要改） |
| 为什么不用 win32 截屏 | README"已修复：截图不稳定：概率截到纯黑 or 只有背景（win32）"→ 换 dxcam 解决；这与 DeltaCrafting 用 GDI BitBlt 而非 PrintWindow 的结论一致（DX 游戏 PrintWindow 常黑屏）。 |

### 2.3 OCR 方案（Tesseract 5.5.0 + chi_sim）

- 打包自带 `dist/Tesseract-OCR/`（实测 `tesseract v5.5.0.20241111`、leptonica 1.85.0，含 `chi_sim.traineddata` 2.36MB、`eng.traineddata` 4.1MB、`osd`）。
- `pytesseract.pytesseract.tesseract_cmd = user_config['TESSERACT_PATH']`（默认 `.\Tesseract-OCR\tesseract.exe`）。
- 各字段参数（`config.yaml::OCR_configs`）：

| 字段 | 参数 | 说明 |
|---|---|---|
| 设施空闲判定 | `-l chi_sim` | 输出与"空闲中"做 `fuzz.partial_ratio > 60` |
| 倒计时 | `--psm 7 -c tessedit_char_whitelist=0123456789:` | 纯数字+冒号单行；解析失败→视为已完成（**隐患：误读会被当成已完成**） |
| 物品名（tech/medical/armor） | `--psm 7 -l chi_sim` | 行级 OCR |
| 物品名（work 工作台） | `--psm 7 -l chi_sim -c tessedit_char_whitelist= 0123456789.ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz+双头弹独箭形号霰射鼠` | 因弹药名以拉丁字符为主 |
| 价格 | `--oem 3 --psm 6 -c tessedit_char_whitelist="0123456789,"` | 去非数字后转 int |
| 页面探针 | `-l chi_sim --psm 7` | 科技中心区域含"技术中心" |
| 容错 | 手动替换 `番→盔`（防具名误读）；rapidfuzz `ratio` 阈值 tech 71 / work 96.5 / medical 80 / armor 80 | 阈值写死在 config，品类不同阈值不同 |
| 失败重试 | 页面探针 2 次；价格最多 11 次；README 称"OCR 失败 1 分钟后自动重启程序" | 没有"多遍共识"，单次读数直接定案 |

### 2.4 列表切行（这是它最"取巧"也最脆弱的部分）

列表区域固定 `list_point=[182,162]`、`list_size=[348,816]`，用 Canny+HoughLinesP 找横向分割线切行：

```python
list_edge_img = cv2.Canny(list_OCR_img, 10, 40)
lines = cv2.HoughLinesP(list_edge_img, 1, np.pi/180, threshold=100,
                        minLineLength=list_size[0]*0.8, maxLineGap=50)
horizontal = [l[0][1] for l in lines if abs(l[0][3]-l[0][1]) < 5]
cells = cut_by_lines(list_OCR_img, horizontal, minArea=int(item_w*item_h*0.8))
# 每行 (cell_img, y_center)，对 cell OCR + 与候选名表比对
```

脆弱点（README/issue 已证实）：置顶物品、瞄准镜分类滚动到底、不同 UI 缩放下行高变化、横线缺失都会导致切行失败；作者用"`侧置` 特判""同首行判断到底"等补丁硬撑。**我们应改用 OCR 行框（DeltaCrafting/RapidOCR 的 bounding box）直接当行，不再依赖画线。**

### 2.5 鼠标键盘模拟

- `pyautogui.moveTo(x, y, duration=0.3)` + `pyautogui.click()`；滚轮 `pyautogui.scroll(-120)` ×4，间隔 0.1s。
- `keyboard` 库发 `esc` / `space` / `alt+tab`（`alt_tab()` 手动 press/release，带 0.13/0.1/0.02s 间隔）。
- **无随机化、无驱动级注入、无 SendInput 直接调用**；延迟靠大量 `time.sleep(1~3s)` 堆出来（稳定但慢，一轮很久）。
- 必须管理员运行（否则输入被系统静默丢弃——与 DeltaCrafting 的 SendInput 返回 0 结论一致）。

### 2.6 config.yaml 与 user_config.yaml 的真实字段

`config.yaml`（4 个顶层块）：
1. `departments`：`tech`（枪/瞄具/握把/枪口/枪托/战术 6 类，96 项）、`work`（level_6/5/4/3，76 项）、`medical`（13 项）、`armor`（44 项），共 **229 个物品名**——**只有名字，没有材料/数量/时长/手续费**。
2. `departments_coords`（1920×1080 像素）：
   - `dash_page.{tech,work,medical,armor}.{free,free_size,timmer,timmer_size}`
   - `standard_screen: [1920,1080]`、`list_black_spot: [110,540]`、`list_point: [182,162]`、`list_size: [348,816]`、`item_size: [368,84]`
   - `price_point: [834,734]`、`price_size: [250,38]`、`buy_points: [[846,856],[886,856]]`、`buy_size: [36,36]`、`build_position: [1682,950]`、`buy_positions: [[866,874],[906,874]]`、`price_position: [964,750]`、`tech_dep_region: [194,252,90,35]`
3. `OCR_configs`（每设施 Tesseract 参数，见 2.3）
4. `OCR_factors`（匹配阈值 tech 71 / work 96.5 / medical 80 / armor 80）

`user_config.yaml`：`tech/work/medical/armor` 各为 `[物品名, 剩余次数]` 列表；`TESSERACT_PATH`、`background_mode`（一轮结束最小化，长时间后台会断网，默认 false）、`debug_mode`（保留每轮截图到 `./log`）。
完整结构化版本见 `data/layout_oss.json::deltaforcess_pixel_1920x1080`。

### 2.7 已知限制与坑（含作者自述/issue）

- 路径**必须纯英文**（Tesseract C/C++ 接口只支持 ASCII）；必须**管理员**运行；只支持 **16:9** 三档分辨率；游戏要**窗口化/无边框且与桌面同分辨率**。
- `.300 BLK` 三种子弹同名，**需手动置顶**才能命中；技术中心置顶/瞄准镜位置曾导致漏检（issue #10，v1.0.3 修）。
- 赛季更新就要换 `config.yaml`（S9/S10/S11 都是"布局常规更新"），说明**坐标硬编码的维护成本**。
- 720p 不可用（OCR 识别率不足，作者想做汉字特征库但没做）；后台过久要重连网络。
- 交易行缺货/兑换物（钛合金、高级燃料）买不到：代码里只能识别"价格 OCR 不到"或"多次失败"后放弃，**无法自动兑换**。
- README 声称"不会读取/更改游戏数据，所以不存在封号风险"——与官方口径冲突（见 §6），这是**风险认知上的坑**。

### 2.8 核心代码片段（≤20 行，仅作理解）

```python
def department_status(dash_img, dep_coords):
    x, y = dep_coords['free']; w, h = dep_coords['free_size']
    if OCR_is_free(cropImage(dash_img, (x, y, w, h))):   # '空闲中' partial_ratio>60
        return -2                                        # 未开工
    x, y = dep_coords['timmer']; w, h = dep_coords['timmer_size']
    remain = OCR_remain_time(cropImage(dash_img, (x, y, w, h)))  # psm7 + 数字冒号白名单
    remain = time_to_seconds(remain)
    return -1 if remain is None else remain              # 解析失败=已完成（危险）
```

```python
def initalize_preparation():
    buy_state = find_buy_state()          # -1 无缺料图标 / 0 三材料 / 1 四材料
    if buy_state == -1: return True
    click_position(departments_coords['buy_positions'][buy_state]); time.sleep(3)
    price = buy_material()                # OCR 价格→点价买；-1 超次数/缺货，0 兑换物买不到
    buy_state = find_buy_state()
    return buy_state == -1                # 复检：缺料图标消失才点"生产"
```

---

## 3. DeltaCrafting 深拆（架构范本，MIT）

### 3.1 分层

```
L3 编排层 (AutomationCoordinator) → L2 流程层 (LaunchFlow / SpecOpsNavFlow / CollectFlow / CraftStartFlow / AbortFlow / ScheduleEngine)
→ L1 能力层 (GameWindowBrick / ScreenCaptureBrick / OcrBrick / InputBrick / ProfitAdvisorBrick)
→ L0 领域模型 (AnchorTable / CraftPlan / TextMatch / ItemCatalog)
UI 只消费 L3 与 L0；依赖单向
```

### 3.2 截图 / OCR / 输入（与 DeltaForceSS 的关键差异）

- **截图**：GDI `BitBlt` 从 **屏幕 DC** 拷客户区（`SRCCOPY|CAPTUREBLT`），注释明确"游戏为 DX 渲染，PrintWindow 常得黑屏；流程保证捕获前窗口已前台"；`GetDIBits` 取 32bpp 自顶向下。先 `ClientToScreen` 拿客户区屏幕矩形，**所有坐标都是物理像素**（进程 PerMonitorV2）。
- **OCR**：`Windows.Media.Ocr`（系统简体中文 OCR），**不依赖 Tesseract、无 ASCII 路径限制**；默认**最近邻放大 2 倍**再识别（小字），低对比大字用 1x；自动按 `OcrEngine.MaxImageDimension` 降倍率；返回每行文本 + 行中心像素坐标（还原到整帧坐标）。
- **输入**：`SendInput` 绝对坐标（虚拟桌面 0..65535 归一化）、先移动悬停 70ms → 按下 60ms → 抬起 80ms；滚轮每格 50ms；`SendInput != 1` 立即抛错（提示管理员/安全软件拦截）。
- **窗口**：`EnumWindows` 按标题/类名匹配且**客户区 16:9（容差 2%）且宽 ≥960** 找游戏客户端（用比例区分同名启动器小窗）；最小化窗口先 `SW_RESTORE`；抢前台失败时**按一次 ALT** 解除限制再重试。

### 3.3 归一化锚点（最值得抄的"数据设计"）

`anchors.json`：坐标全为**客户区归一化 0..1**，2560×1440 实机标定，任意 16:9 分辨率按比例还原；每个界面一条记录，含三类信息：

```json
"production": {
  "probe": {"roi": {"x":0.04,"y":0.08,"w":0.27,"h":0.075}, "mustContain": "全部类型"},
  "points": {"action-button": {"x":0.90,"y":0.881}},
  "rois": {
    "list-area": {"x":0.046,"y":0.178,"w":0.254,"h":0.742},
    "detail-title": {"x":0.325,"y":0.148,"w":0.165,"h":0.056},
    "action-button": {"x":0.82,"y":0.85,"w":0.15,"h":0.062},
    "remaining-time": {"x":0.795,"y":0.788,"w":0.175,"h":0.062}
  }
}
```

配套工程化：
- `calibrated=false` 时**拒绝执行**（宁可明确拒绝，不用占位坐标乱点）；
- `revision` 号 + 启动时若内置表更新则备份并替换 `%LocalAppData%` 本地副本；
- `keywords` 单独抽表（空闲中/生产/一键补齐/中止/领取/开始游戏）；
- 失败时保存**整帧 PNG + 全文 OCR 转储**（`fail-*` 前缀），校准文档教用户"像素坐标 ÷ 客户区宽高 = 比例"；
- 界面流锚点已含启动器/活动公告/3D 基地/大厅/特勤处/生产/补齐弹窗/领取结算/中止确认/仓库已满 10 个界面。

### 3.4 状态机与抗误读（比 DeltaForceSS 高一个档次）

- **总览四槽位"多遍共识"**：最多 5 遍，交替 2x/1x OCR；同一槽位**两票一致才采信**；制造中两票倒计时必须随真实流逝单调递减（容差）；读空/误读判 `Unknown`，**不投票也不清除已有票**；"可领取"是负向推断，**不得推翻已持有的"制造中"正向证据**；截帧时刻做剩余时间补偿。
- **分类规则**：含"空闲"→Idle；能解析出倒计时→Crafting；有"时间形"行（含冒号/℃ 且 ≥2 数字）却解析不出→Unknown；最长非时间行 ≥2 字→ReadyToCollect。
- **三态按钮是唯一真值**：生产页右下同一位置按钮文字 = `一键补齐`(缺料)/`生产`(可开工)/`中止`(已在制造)。开工成功判据 = 按钮变"中止"，随后读"剩余时间"作为**唯一调度依据**。
- **一键补齐只点一次购买**（有副作用动作禁止重试），随后并行等待"按钮变生产"或"仓库空间不足 Toast"；补齐后仍缺料=兑换物买不到，显式受阻返回，**不循环烧钱**。
- **列表定位**：滚动直到整页 OCR 文本不再变化（到底）或 20 页上限；行匹配两级（规范形包含 → 子串编辑距离 ≤1 且严格唯一最优），点击后**用详情标题强校验**，选错行必大声失败而不是静默造错物品。
- **调度**：`下次执行 = 启用设施中最早需求点（完成时刻+缓冲 / 现在 / NeedsManual 不触发）`，失败退避内不早于退避截止；到点前 120s 预启动到大厅；下一轮 ≤90s 则保持游戏开启直接衔接。
- **异常分层**：`StepFailedException`（步骤失败，退避+通知）、`WarehouseFullException`（仓库满，立即中止+通知）、`Blocked`（材料不足/未配置，业务结果，不算失败、不触发退避）。

### 3.5 倒计时解析与文本规范化（可直接借鉴的规则表）

- 折叠 OCR 形近字：`O/o/О/о/口/囗/〇/○→0`、`l/I/|→1`、`S→5`、`B→8`、`Z→2`、`℃→":0"`、`：/，→:`；支持 `HH:MM:SS`、`剩余时间：07、59 52` 三数字组、`X天X小时X分X秒` 三种格式；分/秒域 0-59 校验，**解析失败绝不猜默认时长**。
- 物品名比较规范形：去空白 + 去弱标点（`. ` · ' ’ ‘ ´ , ，`）+ 同形折叠（`0/O`、`1/I/l`、`×→X`、`毛→6`）+ 转大写；显示文本永不经过规范化。
- 实测误读例：`7.62×51mm BPZ`→`7\`62×51mmBPZ`、`.6`→`毛`、`04:03:05`→`04：03℃5`、`11:31:48`→`11：31，48`。

---

## 4. DeltaForce-SS-Auto 深拆（工程化最"现代"的 Python 版）

- **OCR 后端抽象**：默认 [RapidOCR](https://github.com/RapidAI/RapidOCR)（onnxruntime，离线、中文好、无 ASCII 路径问题），可回退 Windows OCR；裁剪 ROI 后按 `max_dimension` 限制尺寸、`native_upscale=2.0` 放大（LANCZOS）；另建"快读引擎"把 `det_limit_type` 改为 `max`、`det_limit_side_len=1152`，**小 ROI 不再被无意义放大，实测快 1.8×**（1.2.3 版必须同时传 `det_model_path=None` 的坑也写了注释）。
- **版面按坐标配对而非固定画线**：全屏截图一次 OCR → 找 4 个工位标签 → 用"标签下方纵向间距 ≈ 0.1825H、容差 0.06H + 水平重叠率 ≥0.3"把倒计时行配给工位，失败再按行主序兜底；比 DeltaForceSS 的 HoughLinesP 稳。
- **制作流程**：点"标签中心 + 0.125H"→ 用关键字判断进入"获得奖励"还是"制作页"（`一键补齐/放入生产图纸/参考价格/仓库数量`）→ Space 关奖励 → 选物（x<0.42W 区域找行，找不到滚动 6 次再回滚）→ 找右下按钮（y>0.72H、x>0.55W，fuzzy≥0.85）→ `生产` 直点；`一键补齐` 则 OCR 弹窗总价（支持千分位），**可配 `max_purchase_total` 金额上限**，点击购买后等"生产"按钮出现；OCR 不到价格时用**像素颜色找绿色按钮**（`g>110 && g>r+35 && g>b+5`）兜底。
- **军需处兑换（多数项目没做）**：交易行搜卡 → 详情 → 判断"兑换"按钮是否置灰（亮度）→ 解析"折扣 %" ≥ `min_discount_percent` 才兑换 → 处理成功/失败/余额不足弹窗 → 每日兑换历史去重。
- **多账号/启动链**：WeGame 进程 `qbblinktrial\browser.exe`、游戏 `DeltaForceClient-Win64-Shipping.exe`，自动登录→模式选择→活动页→大厅→特勤处，各阶段独立超时；`prevent_sleep`、`lock_retry`、结束后关游戏/关 WeGame。
- **输入**：纯 `ctypes` 手写 `INPUT` 结构走 `SendInput`（键盘用扫描码 `KEYEVENTF_SCANCODE`，中文搜索框用 `KEYEVENTF_UNICODE` 逐字打，另配剪贴板）；`SetCursorPos` + 前台化（`SetForegroundWindow` 失败时按 ALT 解锁再试）；DPI 用 `SetProcessDpiAwarenessContext(-4)`（Per-Monitor V2）；截图用 `mss` 抓客户区。

**对照 delta_auto**：更原始的路线——easyocr + `mss` + `pyautogui`，界面用**截图模板匹配**（`cv2.matchTemplate`，阈值 0.95，自带 WeGame/战备/制造/领取等 10+ 张按钮图），通过 `.lnk` 自动启动 WeGame，2 小时跑一轮；README 明确"无边框全屏、默认特勤处满级、物品来自'三角洲工坊'最优推荐"。说明**模板匹配对赛季 UI 变化同样脆弱**，且需要维护大量截图素材。

---

## 5. 数据层：配方与价格（自研的"粮食"）

### 5.1 配方数据（我们已落地 232 条）

DeltaForceSS 的 `config.yaml` **不含配方**（只有 229 个物品名；与 moligod 232 条配方按名称精确交集 183 条，差异主要是 `×/x`、`+P` 空格、赛季改名）。因此配方另取了三处公开源交叉验证：

1. **moligod.com 加密快照**（首选，已解出并转存）
   - 端点：`https://moligod.com/api/market/special-ops-snapshot`（`accept: application/octet-stream`）
   - 线路格式 v1：`[0x01][12B IV][ciphertext][16B GCM tag]`；`key = sha256(响应头 x-special-ops-key)`；`AAD = "special-ops-snapshot-v1"`；密文 gunzip 后是 JSON；响应头含 `x-special-ops-generated-at`、`x-special-ops-ttl`（60s）。
   - 内容：`recipes` 232 条（tech 103 / workbench 74 / armory 42 / pharmacy 13；level 1/2/3 = 80/88/64），每条含 `materials[{display_name, required_count, current_price}]`、`duration_seconds`、`durations_by_level`、`per_count`、`fee_rate=0.13`、`estimated_material_cost/fee/revenue/profit`、`formula_id/upg_formula_id`、`output_*`、`place_levels`（设施升级材料）。物料价是分钟级交易行价。
   - 已转成 `data/recipes_oss.json`（字段：`facility/output/output_qty/materials[{name,qty}]/craft_seconds/level/notes/source` + 扩展字段），`facility_upgrades` 12 条设施升级需求；`stats` 里 34 条存在缺价物料。
2. **kkrb.net / 镜像 dfapi**（校验/兜底）
   - kkrb 会话：GET `https://www.kkrb.net/?viewpage=view%2Foverview` → POST `getMenu` → POST `checkUAStatus` → POST `getOVData`（需桌面 Chrome UA、`X-Requested-With`、CSRF 头）。**实测 2026-11-14：`checkUAStatus` 已 404，但 getOVData 仍返回 code=1**，说明该端点非必需，接入方不要因单端点失败而判死。
   - 内容：`spData`（单次总利润最高）与 `sphData`（每小时利润最高），各含 4 设施的 `itemName/profit/productionTime/totalMaterialLists`；**每个设施只给 1 条最优**，不含全量配方。
   - 免费镜像：`https://dfapi.eleven.icu/getOVData`（GET，无鉴权，返回同构 JSON）、`/getCPVData`（卡战备方案）、`/status`；实测数据时间戳 2026-11-14，可用。
3. **g.aitags.cn/manufacture**（人工对照）：实时"时利/总利"排行榜（页面 2026-11-14 04:21 更新），4 设施 × 前 10；未找到公开 JSON 接口，仅作对照。

### 5.2 price.json 现状（结论：已停更，不能作为主数据源）

- 仓库 `orzice/DeltaForcePrice`：README 写明"因业务调整，于 2026-01-11 停止数据更新"；最后数据 `2026-01-10 23:19`，最后 commit `2026-01-15`（fix）。
- 样本 `research/oss/price_sample.json`：**1246 条**，字段 `id / is_get_time(Unix 秒) / name(游戏内名) / price(哈夫币) / secondClassCN(分类)`；92 个不同时间戳覆盖 2026-01-09 10:00 ~ 01-10 23:19，**约 11 分钟一条**（与"每 10 分钟推送"一致）；分类以收集品 316、枪管 139、枪托/钥匙/头盔/弹匣/护甲/功能性配件/瞄具/枪口为主。
- 镜像/替代验证：3 个 fork（742248493-cyber / luosuo3 / caiweilv）均无新数据；jsDelivr 镜像 `cdn.jsdelivr.net/gh/orzice/DeltaForcePrice@master/price.json` 可访问但仍是旧文件；`orzice.com/work` 开放平台页面仍在线（付费 API 形态），未找到免费 json 直链。
- **替代价格源**：① moligod 快照的 `materials[].current_price / output_current_price`（1 分钟级，覆盖 232 配方涉及的全部物料与产物）；② kkrb/dfapi 的 `totalMaterialLists[].perPrice/totalPrice`（4 设施最优配方相关物料）；③ g.aitags 排行榜（时利/总利）。自研应做"多源 + 缓存 + 手工覆盖"。

---

## 6. 反作弊/封号风险（必须写进产品边界）

- 腾讯游戏安全中心 2025-12 起明确"鼠标宏按外挂处理"，2026-07 再次公告：**所有形式鼠标宏（硬件/软件）均属外挂，最高封禁 10 年**，覆盖《三角洲行动》等；依据是"操作重复规律"的 AI 行为识别（[IT之家/网易转载](https://www.163.com/dy/article/KGGMMUFR0511B8LM.html)、[游侠网](https://3g.ali213.net/news/html/1023885.html)）。
- 官方周报明确打击"自动化脚本"：全自动跑图/撤离/**自动贩卖物资**，上周处理 2,999 次、永久封禁 1,550 个账号（[Steam 公告](https://steamcommunity.com/games/2507950/announcements/detail/508464193954907136?l=tchinese)）。
- 社区实证：DeltaForceSS issue #17 作者回复"ADB 太明显了……安卓可尝试基于无障碍服务的模拟输入"，提问者称改 ADB 形式**被封一天**（[issue #17](https://github.com/yi-zelin/DeltaForceSS/issues/17)）。
- 因此：DeltaForceSS README "不存在封号风险"的说法**不可采信**；自研若做"无人值守自动点击"，需按高风险设计（限频、人工确认、单账号、不做多账号切换、不碰对局/撤离、不做自动出售），并在产品文档明示风险；**不要用驱动级/内核级注入**，那会直接落入外挂定义。

---

## 7. 可复用设计清单（按优先级）

1. **坐标体系**：`anchors.json`（界面 → probe/keywords/points/rois，归一化 0..1）+ `calibrated` 门禁 + `revision` 热替换；赛季更新只改数据文件，不改代码。
2. **抗误读三件套**：a) 一次截帧多 ROI 识别，保证同一时刻；b) 多遍共识（2x/1x 交替、Unknown 不投票）；c) 倒计时单调递减校验 + 截帧时间补偿。
3. **三态按钮当状态机**：缺料/可开工/制造中由同一按钮文字判定，开工成功=变"中止"；"剩余时间"作为调度唯一依据。
4. **失败显式化**：`StepFailed` / `WarehouseFull` / `Blocked` 三类分开；有副作用的动作（购买/领取/开工）只点一次，失败保留现场（PNG+OCR 转储）并退避。
5. **购买安全阀**：一键补齐前 OCR 总价 → 可配金额上限 → 购买后必须复检按钮状态/仓库满 Toast；兑换类材料（钛合金、高级燃料）单独走军需处兑换或要求人工备料。
6. **调度器**：按游戏内倒计时算下次执行 + 缓冲；失败退避；到点前预启动；近距离衔接不关游戏；防睡眠。
7. **数据管道**：moligod 快照（全量配方+分钟价）为主，kkrb/dfapi 为校验，本地缓存 + 手动覆盖；价格源失败不清空计划（保留旧缓存并告警）。
8. **工程化细节**：单实例锁/执行锁、自动最小化自身窗口（避免遮挡屏幕拷贝）、PerMonitorV2 DPI、管理员清单、目标窗口匹配规则（标题+类名+16:9 客户区）、诊断截图目录。
9. **OCR 引擎选择**：优先系统 `Windows.Media.Ocr` 或 RapidOCR（中文、离箱即用、无 ASCII 路径限制）；Tesseract 仅作备选并固定版本/语言包。

---

## 8. 我们应规避的问题（踩坑清单）

| # | 坑 | 证据/来源 | 规避方案 |
|---|---|---|---|
| 1 | 固定像素坐标，赛季 UI 必坏 | DeltaForceSS 每个赛季都要发新 config（S9/S10/S11） | 归一化锚点 + probe 关键字 + 版本号热更新 |
| 2 | 单帧 OCR 直接定案，误读即误判 | DeltaForceSS 倒计时解析失败=已完成 | 多遍共识 + 单调性校验 + Unknown 显式 |
| 3 | 用 Hough 横线切列表行 | DeltaForceSS `item_size`/`minLineLength` 硬编码，issue #10 | 用 OCR 行框/固定行高 ROI，不画线 |
| 4 | 无金额上限自动购买 | DeltaForceSS 最多重试 11 次点价 | 总价 OCR + `max_purchase_total` + 只点一次 |
| 5 | 仓库满未检测，反复领取/购买 | DeltaCrafting 专门做 `warehouse-full` Toast 探针 | 把仓库满当一等异常，立即中止+通知 |
| 6 | 兑换物买不到却循环重试 | DeltaForceSS 打印"缺少无法购买的物品"；DeltaCrafting 返回 Blocked | 识别"兑换"字样/军需处入口，转人工或走兑换流程 |
| 7 | Tesseract 中文 + ASCII 路径 + 语言包依赖 | README 要求纯英文路径；720p 识别率不足 | 换 Windows OCR/RapidOCR；或固定 vendored 版本+校验 |
| 8 | PrintWindow 截 DX 游戏黑屏 | DeltaCrafting 注释、DeltaForceSS "win32 截图纯黑"修复记录 | DXGI(dxcam) 或前台屏幕 BitBlt；必须前台 |
| 9 | 窗口最小化/后台导致断网、截图黑 | DeltaForceSS background_mode 注释；README 已知问题 | 默认保持前台；最小化仅作可选且限制时长 |
| 10 | 抢前台失败（Windows 前台锁） | DeltaCrafting/DeltaForce-SS-Auto 均用"按 ALT 解锁后重试" | 同样兜底 + 明确失败提示 |
| 11 | 同名物品（.300 BLK 三种子弹） | DeltaForceSS README 要求手动置顶 | 选物后校验详情标题/图标，必要时要求用户置顶 |
| 12 | 多账号切换与凭据 | lhdd7536 fork 增加 WeGame 切换；作者称"涉及账号信息，合并需审查" | 不自研账号切换/不存凭据，单账号运行 |
| 13 | 反作弊误判/封号 | 腾讯公告、issue #17 | 明示风险、限频、人工确认、不做对局内自动化 |
| 14 | 依赖单一数据站被风控 | kkrb 需 UA/CSRF 会话；moligod 加密 wire 带版本 | 多源+缓存+可手工覆盖；把数据结构变化当显式错误而非静默降级 |
| 15 | 无诊断信息难排障 | DeltaForceSS 只有 `./log` 截图 | 每次失败保存整帧 PNG+OCR 全文+锚点/参数快照 |
| 16 | 管理员权限假设 | DeltaForceSS/DeltaCrafting/delta_auto 都要求管理员 | 启动即检测并提示；SendInput 失败要抛错，不静默 |

---

## 9. 建议的自研架构（基于以上）

```
delta-auto/
├─ data/                    # 数据与标定（可热更新，不进 exe）
│  ├─ recipes.json          # 232+ 配方（facility/output/output_qty/materials/craft_seconds/level）
│  ├─ layout.json           # 归一化锚点：界面 probe/keywords/points/rois + revision + calibrated
│  └─ prices_cache.json     # 多源价格缓存（moligod / kkrb / dfapi / 手工）
├─ core/
│  ├─ win/                  # 窗口枚举+客户区几何、前台化、DPI、防睡眠
│  ├─ capture/              # DXGI(dxcam) 优先，GDI BitBlt 兜底；区域帧
│  ├─ ocr/                  # 后端接口：winocr / rapidocr / tesseract；行框+中心坐标
│  ├─ input/                # SendInput 绝对坐标+悬停节奏；ESC/Tab/Space/滚轮；失败抛错
│  ├─ perceive.py           # 界面判定(probe)、设施状态(多遍共识)、倒计时解析、物品匹配
│  └─ flows/                # collect / craft_start / replenish / abort / navigate
├─ orchestrator/            # 执行锁、调度(倒计时+缓冲+退避)、预启动、失败现场、通知
└─ cli|gui/                 # 先 CLI/托盘，后 GUI
```

落地顺序建议：`win+capture+ocr+input` → `perceive+layout(1080p/1440p 标定)` → `collect+craft_start`（先只做人工已打开特勤处页面的"半自动"）→ `调度` → `replenish(带金额/仓库满保护)` → `利润推荐`。**每一阶段都保留"人工确认"开关**，不默认无人值守。

---

## 10. 参考 URL（全部为本次实际访问/抓取）

**主仓库 / 发行版**
- https://github.com/yi-zelin/DeltaForceSS
- https://github.com/yi-zelin/DeltaForceSS/releases （v3.3 S11，2026-10-15；zip 108MB，含 Tesseract）
- https://github.com/yi-zelin/DeltaForceSS/issues/10 （置顶物品/瞄准镜滚动坑）
- https://github.com/yi-zelin/DeltaForceSS/issues/14 （分辨率/页面检测坑）
- https://github.com/yi-zelin/DeltaForceSS/issues/17 （ADB 被检测，封一天）
- https://github.com/yi-zelin/DeltaForceSS/issues/20 （多账号增强 fork 与作者 GPL 表态）

**对比仓库**
- https://github.com/ixekico/DeltaCrafting （MIT，架构范本）
- https://github.com/hebingking/DeltaForce-SS-Auto
- https://github.com/133SingalJia/delta_auto
- https://github.com/lhdd7536/DeltaForceSS （增强 fork）
- https://github.com/liguangdangge-bit/DeltaForceSS （增强 fork 公开版）
- https://github.com/maofaw/shoucai （moligod 解密/利润建模）
- https://github.com/coofly/df_desktop_assistant （kkrb 抓取）
- https://github.com/ThelevenFD/zhenxun_plugin_DFMInfo （dfapi 镜像用法）

**数据源**
- https://moligod.com/crafting
- https://moligod.com/api/market/special-ops-snapshot （加密快照，TTL 60s）
- https://www.kkrb.net/ ｜ `/?viewpage=view%2Foverview` ｜ `/getOVData`
- https://dfapi.eleven.icu/getOVData ｜ https://dfapi.eleven.icu/getCPVData ｜ https://dfapi.eleven.icu/status
- https://g.aitags.cn/manufacture ｜ https://g.aitags.cn/price-rank ｜ https://g.aitags.cn/price2
- https://github.com/orzice/DeltaForcePrice ｜ https://cdn.jsdelivr.net/gh/orzice/DeltaForcePrice@master/price.json
- https://orzice.com/work/ （开放平台）

**反作弊/风险**
- https://www.163.com/dy/article/KGGMMUFR0511B8LM.html
- https://3g.ali213.net/news/html/1023885.html
- https://steamcommunity.com/games/2507950/announcements/detail/508464193954907136?l=tchinese

---

## 11. 本地复现脚本（本次研究用）

- `research/oss/_fetch_moligod.mjs`：拉取并解密 moligod 快照（Node 内置 crypto），产出 `research/oss/moligod_snapshot.json`
- `research/oss/_build_recipes.py`：快照 → `data/recipes_oss.json`
- `research/oss/_build_layout.py`：DeltaForceSS config + DeltaCrafting anchors → `data/layout_oss.json`
- `research/oss/_probe_kkrb.py` / `_probe_ovdata.py` / `_analyze_price.py`：数据源与 price.json 结构核验
- 原始样本：`research/oss/price_sample.json`、`research/oss/moligod_snapshot.json`、`research/oss/dfapi_getOVData_sample.json`、`research/oss/kkrb_getOVData_sample.json`
