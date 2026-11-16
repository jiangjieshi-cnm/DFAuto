# 《三角洲行动》菜单 UI 自动化 —— 技术选型与实测报告

> 目标：在**只读屏 + 只模拟键鼠、不读内存、不注入、不改包**的约束下，为"特勤处/部门/交易行"等**菜单界面**选一套可靠、低风险的 Windows 技术栈，并给出可复现的验证方案。
>
> 本文所有数字均为**本机 2026-11-14 实测**（脚本见 `research/bench/`，原始数据见 `research/out/*.json`）。
> 实测时游戏 `DeltaForceClient-Win64-Shipping.exe` 正在运行且位于前台（ACE 反作弊在线），
> 机器同时跑着其它任务，CPU 有 25~60% 负载，**绝对耗时偏悲观、相对排序可信**。

---

## 0. TL;DR（先看这张表）

| 环节 | 推荐方案 | 备选 | 淘汰 | 实测关键数据 |
|---|---|---|---|---|
| **截屏** | **Windows.Graphics.Capture（窗口级流）** `windows-capture==2.0.1` | `mss==10.2.0`（全屏 GDI）+ 裁剪客户区 | PrintWindow / 窗口 DC BitBlt（**全黑**） | WGC 帧间隔 **16.5ms(60fps)**、首帧 49ms、抗遮挡、窗口移出屏幕也能整幅抓到；mss 典型 **33–36ms**；PrintWindow 黑屏率 **100%** |
| **OCR** | **RapidOCR** `rapidocr_onnxruntime==1.4.4` + `onnxruntime==1.19.2`(CPU) | 无（TTL 方案：模板匹配兜底） | Tesseract chi_sim（**关键行召回 0–4%**）、Windows.Media.Ocr（**0%**） | 960×540 整帧：关键行召回 **96%**、平均行 CER **1.3%**、价格/数字 **全对**；按 ROI：单行 **31.6ms**、网格 201ms、导航条 212ms；整帧 0.87–1.27s |
| **输入** | **SendInput**（ctypes 自写 / `pydirectinput` 薄封装）+ 人类化轨迹，**以管理员运行** | Interception 驱动（不推荐）、硬件 HID（KMBox/Arduino，不想提权时唯一解） | pyautogui（同后端且慢）、keybd_event（旧接口） | 游戏进程 **High 完整性**、普通用户 **Medium**：SendInput 调用"成功"但**全部被 UIPI 静默丢弃**（连光标都不动）；SetCursorPos 失败；切前台全部失败 |
| **打包** | **PyInstaller onedir**（6.22.3），模型外置/随包 `collect_data_files` | onefile（启动慢 5–15s） | — | onedir 实测可运行、资源收集方案已验证（见 §5） |
| **合规** | **只做"半自动辅助"**：OCR 读价/读库存，**由人点击** | — | 全自动连点/挂机 | 自动化违反游戏用户协议，**有封号风险**，详见 §8 |

**一句话结论**：截屏用 WGC（窗口流），OCR 用 RapidOCR 且**只 OCR ROI、不 OCR 整帧**，输入必须**管理员权限**跑 SendInput，整体做成"读屏→建议→人工确认点击"的半自动工具，风险最低。

---

## 1. 本机环境基线（`env_check.py` 实测）

| 项 | 实测值 | 对选型的影响 |
|---|---|---|
| OS | Windows 11 家庭中文版 10.0.26200 (24H2 线) | WGC 可用（Win10 1903+ 即可） |
| CPU | i9-13900HX，24 核 / 32 线程 | CPU OCR 完全够用 |
| 内存 | 16 GB | 同时跑游戏 + OCR 需控制模型体积，PaddleOCR 不划算 |
| GPU | RTX 4060 Laptop（另有 Intel UHD、MuMu/GameViewer 虚拟显示器） | 多适配器会让 DXGI 复制**选错输出**，WGC 无此问题 |
| Python | 3.12.4（miniconda，`C:\Users\DELL\miniconda3`）；另有 3.14 | 用 3.12；**onnxruntime 1.32 在本 env 导入即 0xC0000005 崩溃，锁 1.19.2** |
| 权限 | 非管理员（在 Administrators 组，UAC 未提权），进程完整性 **Medium** | **决定了输入必须提权**，见 §4 |
| 显示器 | **单屏 \\.\DISPLAY5 1920×1080 @96DPI = 100% 缩放**，工作区 1032 高 | 与需求描述的"150% / 2560×1600"不同，本机实际无缩放问题 |
| 系统 OCR | `AvailableRecognizerLanguages = ['en-US','zh-Hans-CN']` | 系统中文 OCR 已装（但精度不行，见 §3） |
| Tesseract | 已存在便携版 `research/oss/DeltaForceSS/dist/Tesseract-OCR`，v5.5.0，含 `chi_sim` | 可直接对比测试，无需安装 |

**游戏窗口实测**（`capture_test.py`，游戏在前台）：

| 属性 | 值 |
|---|---|
| 进程 | `DeltaForceClient-Win64-Shipping.exe` pid **35152**，完整性 **High** |
| 窗口 | hwnd **1181624**，class `UnrealWindow`，标题 `"三角洲行动  "`，**非置顶、非分层、不可拖拽缩放**（style `0x14CA0000`：`WS_CAPTION|WS_MINIMIZEBOX|WS_VISIBLE|WS_CLIPSIBLINGS`，**无 `WS_THICKFRAME`/`WS_MAXIMIZEBOX`**） |
| 窗口矩形 | `(987, 26) – (1963, 605)`，**976×579**（DWM 可见边框 `(994,26)-(1956,598)` 962×572） |
| 客户区 | **960×540 @ 屏幕 (995,57)**（标题栏 31px、边框 8px） |
| ⚠️ 越界 | 客户区右边缘 1955 > 屏幕 1920 → **右侧 35px 在屏幕外，全屏截取只能拿到 96.4% 画面** |

> **建议的游戏显示设置**（重要）：
> 1. 优先 **窗口化 1600×900**（1920×1080 屏 + 任务栏下能完整放下），或 **无边框窗口 1920×1080**；
> 2. 现在这个 976×579 的窗口位置把右边 35px 顶到屏幕外，**全屏截屏会缺角、OCR 可能漏掉右侧面板**——要么把窗口拖回屏内（标题栏可拖），要么改分辨率；
> 3. 不要最小化（最小化后 WGC/窗口截取都拿不到帧）；被别的窗口遮挡**没关系**（WGC 抗遮挡）；
> 4. 关闭 HDR/自动 HDR（颜色偏移会影响颜色分离脚本），保持 100% 缩放（本机已是）。

---

## 2. 截屏：选型与实测

### 2.1 原理速览

| 方法 | 原理 | DX12 flip-model 窗口 | 被遮挡 | 最小化 | 窗口部分移出屏幕 | 备注 |
|---|---|---|---|---|---|---|
| **PrintWindow(`PW_RENDERFULLCONTENT`)** | 让窗口自己往调用者的 DC 重绘 | ❌ **黑屏**（实测 100%） | 视实现 | ❌ | 可取到部分 | 对 GDI/UWP 有效，对 UE5/DX12 无效 |
| **GetWindowDC + BitBlt** | 从窗口 DC 拷像素 | ❌ **黑屏**（实测 100%） | — | ❌ | — | 同上 |
| **mss / PIL ImageGrab** | GDI BitBlt **屏幕 DC**（全桌面） | ✅ | ❌ 抓到的是遮挡窗口 | ❌ 黑/旧帧 | ❌ 缺角 | 最简单，依赖窗口完整可见 |
| **DXGI Desktop Duplication**（dxcam） | 显卡输出复制 | ✅ | ❌ 同屏抓取 | ❌ | ❌ | 多 GPU/远程串流/虚拟显示器下易选错输出或初始化失败 |
| **Windows.Graphics.Capture (WGC)** | DWM 合成层**按窗口**取帧 | ✅ | ✅ **抗遮挡** | ❌ | ✅ **完整窗口** | Win10 1803+/Win11；官方推荐 |
| OBS/虚拟摄像头 | 采集软件二次转发 | ✅ | 取决于 OBS | ❌ | — | 延迟 + 额外进程 + 安装体积，不划算 |

### 2.2 实测结果（`capture_test.py --frames 4~6`，游戏前台）

| 方法 | 输出尺寸 | 有效? | 中位耗时 | 最小耗时 | 黑屏率 | 备注 |
|---|---|---|---|---|---|---|
| **WGC**（windows-capture 2.0.1） | **962×572**（整窗 BGRA） | ✅ | 226ms/次* | — | 0.2% | 帧间隔实测 **16.5 / 16.67 / 16.3 / 16.9 / 16.6 / 17.2 16.0 16.6 ms**（≈60fps），首帧 49ms |
| **mss 10.2.0** 全虚拟桌面 | 1920×1080 | ✅ | **33.3 / 33.6 / 35.9ms** | 30.2ms | 0.1% | 最快，但需窗口完整可见 |
| **PIL ImageGrab** 全桌面 | 1920×1080 | ✅ | 42.8 / 42.3 / 47.5ms | 38.7ms | 0.1% | 与 mss 同源，稍慢 |
| **DXGI(dxcam 0.3.0)** | 1920×1080 | ✅ | 39.3 / 39.9 / 42.4ms | 38.8ms | 0.1% | 可用，但多适配器环境脆弱 |
| **PrintWindow(flag=2)** | 962×572 | ❌ | 4.4ms | 4.3ms | **100%** | 纯黑，无信息 |
| **GetWindowDC+BitBlt** | 962×572 | ❌ | 5.7ms | 5.2ms | **100%** | 纯黑 |

\* WGC 的"226ms/次"是基准脚本内部**等 10 帧后再返回**造成的；真实连续流是 **16.5ms/帧**，首帧 49ms。用作"单次截图"时应改为常驻采集、随取随用。

**像素一致性**（与 PIL 全屏结果比）：mss MAD≈1.3–1.8、dxgi MAD≈3.6–4.2（都是压缩/时序差异，内容正确）。

**关键实验：遮挡对抗**（脚本自建 220×120 洋红浮窗盖住游戏客户区，无任何键鼠输入）

| 采集方式 | 遮挡区域平均 RGB | 看到的是 |
|---|---|---|
| 屏幕抓取（ImageGrab/mss） | **(255, 0, 255)** | ❌ 遮挡窗口，**游戏被盖住就抓错内容** |
| **WGC 窗口级** | **(42.4, 49.4, 51.7)** | ✅ **仍是游戏画面，完全抗遮挡** |

**坐标映射**（WGC 图像 → 客户区）：WGC 给的是**整窗**图（含标题栏/边框）。实测滑动搜索得到客户区在 WGC 图中的偏移 = **(1, 31)**（MAD 3.9–4.9，仅时序噪声），即：

```
client_img = wgc_img[31 : 31+540, 1 : 1+960]        # 本机 960x540
# 通用公式：
#   off = ClientToScreen(hwnd) - DWM_EXTENDED_FRAME_BOUNDS.topLeft
```

**ACE 拦截截屏？** 未发现。上面 4 种有效方式在游戏运行时全部成功（含 WGC、GDI 屏幕抓取、DXGI 复制），没有出现黑屏/花屏/驱动拒绝。注意这只能说明"本机当前版本没拦"，ACE 更新后可能变化——脚本每天跑一次自检即可发现。

### 2.3 结论与落地建议

1. **首选 WGC 常驻流**（`windows-capture==2.0.1`）：抗遮挡、窗口移出屏幕也能整幅、按窗口坐标（无 DPI/多屏换算问题）、60fps 零成本。适合"菜单自动化"这种 1–5fps 就够的场景。
2. **备选 mss**：`mss.mss().grab(monitors[0])` 取全屏 + 用 `ClientToScreen` 裁客户区；33ms，代码 10 行。**必须保证窗口完全在屏内且未被遮挡**（本机现在右越界 35px，要先修）。
3. **不要再用** PrintWindow/BitBlt 窗口 DC（本机 100% 黑屏，白费时间）。
4. **DXGI/dxcam** 只在你确定只有一块输出适配器、无远程串流时考虑；它比 mss 快不了多少（39 vs 33ms）。
5. **OBS 虚拟摄像头**：延迟百毫秒级、依赖 OBS 常驻、打包体积大——只在"需要同时给直播/录制"时才用，本场景排除。
6. **窗口化 vs 无边框**：对本方案**都能做**（WGC 不看 z-order）；区别在：
   - 无边框 1920×1080 = 客户区 1920×1080，模板坐标最稳定、无标题栏干扰 → **推荐**；
   - 窗口化 1600×900 留出任务栏/其它窗口，坐标按客户区归一化即可；
   - **不要用独占全屏**（会让 WGC/桌面抓取黑屏，且切回桌面易崩）。

### 2.4 最小代码骨架（WGC 取一帧 + 裁客户区）

```python
import ctypes, time
from ctypes import wintypes as wt
from windows_capture import WindowsCapture

u = ctypes.WinDLL("user32"); u.SetProcessDPIAware()

def find_game(title="三角洲行动"):
    hits = []
    CB = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(h, _):
        if u.IsWindowVisible(h):
            n = u.GetWindowTextLengthW(h); b = ctypes.create_unicode_buffer(n+1)
            u.GetWindowTextW(h, b, n+1)
            if title in b.value: hits.append(h)
        return True
    u.EnumWindows(CB(cb), 0)
    return hits[0]

cap_frame = {"img": None}
cap = WindowsCapture(cursor_capture=False, window_name="三角洲行动")
@cap.event
def on_frame_arrived(frame, *a):
    cap_frame["img"] = frame.frame_buffer.copy()      # BGRA, 整窗
@cap.event
def on_closed(): pass
import threading; threading.Thread(target=cap.start, daemon=True).start()
time.sleep(0.3)
bgra = cap_frame["img"]                               # 形如 (572, 962, 4)
client = bgra[31:31+540, 1:1+960, :3][..., ::-1]      # -> RGB 客户区（偏移由 §2.2 公式算）
```

---

## 3. OCR：选型与实测

### 3.1 选型矩阵

| 引擎 | 中文小字（本 UI） | 数字/价格 | 单帧耗时（CPU） | 安装体积 | 离线 | PyInstaller | 语言包/依赖 |
|---|---|---|---|---|---|---|---|
| **RapidOCR** `rapidocr_onnxruntime` | ✅ **关键行召回 92–96%** | ✅ **全对**（16,369 / 22,975 / 36,603） | **ROI 31–212ms**；整帧 0.87–1.27s | 代码+模型 ≈ **20MB**（+onnxruntime 15MB + opencv 45MB） | ✅ | ✅ 好（`collect_data_files` 一把过） | 自带 PP-OCRv4 中文模型，**无需语言包** |
| Tesseract 5.5 `chi_sim` | ❌ **0–4%** | ❌ 逗号认成句点（16.369） | 0.97–1.47s | exe+chi_sim ≈ 25MB（另需 VC 运行库） | ✅ | 一般（要带 tessdata，路径坑多） | 需 `chi_sim.traineddata` |
| Windows.Media.Ocr（系统） | ❌ **0%**（放大 3× 仍乱码） | ❌ | **70–140ms**（最快） | 0 | ✅ | 一般（需 winrt-* 6 个包 / 或 C#） | 需系统中文 OCR 语言包（本机有） |
| PaddleOCR（未装，评估） | 理论上与 RapidOCR 同源（都 PP-OCR），可能略高 | ✅ | CPU 更慢（3–5×） | **≈1GB**（paddlepaddle 极重） | ✅ | ❌ 很难打 | paddle 模型 + 依赖 |
| 云端 OCR（百度/腾讯/阿里） | ✅ 高 | ✅ | **100–500ms + 网络** | 0 | ❌ | ✅ | 需 key、费用、**截图外传**、协议风险 |

### 3.2 实测数据（画面：医疗部门-收集品页，960×540，25 条人工 GT）

GT 见 `research/bench/ocr_gt.json`（导航、筛选页签、物品名、价格、按钮等 25 行，**只收任务真正关心的文本**）。

| 引擎 / 预处理 | 识别行数 | **关键行召回** | **平均行 CER** | 首次(含加载) | 稳态中位 |
|---|---|---|---|---|---|
| **RapidOCR 默认配置 / 原图** | 47 | **96.0%** | **1.3%** | 3.36s | **1268ms** |
| RapidOCR 调优配置 `data/rapidocr_menu.yaml` / 原图 | 45 | 92.0% | 4.8% | 1.59s | **871ms** |
| RapidOCR / 2× 放大 | 47 | 88.0% | 5.5% | 3.74s | 1616ms |
| Tesseract（自动反色）/ 原图 | 17 | 0.0% | 98.6% | 1.06s | 1024ms |
| Tesseract / 2× 放大 | 17 | 4.0% | 102.9% | 1.61s | 1465ms |
| Windows OCR / 原图 | 6 | 0.0% | 96.5% | 94ms | **70ms** |
| Windows OCR / 2× 放大 | 24 | 0.0% | 83.7% | 160ms | 139ms |

> 说明：`全文CER` 指标因为引擎把描述性小字也识别出来（预测行远多于 GT）会 >100%，没有参考价值，故不列；**关键行召回 + 平均行 CER** 才是任务指标。

**RapidOCR 实际识别文本**（节选，原图、默认配置）：

```
战斗部门 / 医疗部门 / 后勤部门 / 战术部门 / 研发部门        ← 全对
药品 / 收集品 / 材料箱 / 特殊道具                          ← 基本对（"特殊道具"偶发成"同外属"）
高分子布料 / 燃油 / 工具箱 / 防弹陶瓷 / 中级子弹生产零件 / 钛合金 / 高级燃料 / 机械工蜂模型
16,369 / 22,975 / 36,603                                   ← 价格全对（逗号保留）
限购2 / 限购4 / 来源 / 用途 / 一键补齐                      ← 对
```
**错误模式**：`高分子布料 → 高分子布科`（末字，置信度 0.90）、`后勤部门 → 后继部门`（置信度 0.81）——**小字末笔混淆**；数字反而很稳。
**结论**：中文名用"OCR + 已知物品目录模糊匹配"兜底即可（`difflib.get_close_matches(name, catalog, cutoff=0.6)`，或对价格做 `^\d{1,3}(,\d{3})*$` 校验 + 数值范围校验）。

### 3.3 速度：不要 OCR 整帧，要 OCR ROI（关键优化）

`RapidOCR` 的检测器默认 `Det.limit_type=min, limit_side_len=736`，**输入会被放大小边到 736**；对 960×60 的横条会放大 12 倍（≈11776×736），实测 **2124ms**；改成 `limit_type=max, limit_side_len=960` 后同一横条 **137ms**——**快 15×**。这就是 `data/rapidocr_menu.yaml` 的作用（另关掉方向分类 cls）。

同一张 960×540 图，按 ROI 实测（调优配置，单进程内 warm 后 5 次中位）：

| ROI | 尺寸 | 耗时中位 | 识别内容 |
|---|---|---|---|
| 右侧详情标题 | 260×40 | **31.6ms** | `高级燃料` |
| 物品网格（2 行 6 格） | 640×250 | **201ms** | 物品名 + 价格 + 限购 |
| 顶部导航 + 页签条 | 960×60 | **212ms** | 5 个部门 + 6 个页签 |
| 整帧 | 960×540 | 871–1268ms | 全部（含大量无用小字） |

**生产用法**：用**模板匹配/固定锚点**（`cv2.matchTemplate`，OpenCV 已装）先定位页面与格子位置，再对每个格子/文本条做 ROI OCR。典型一步（读 6 个价格）≈ **一次网格 ROI 200ms** 或 6 次单行 6×40ms——**菜单自动化 1–3fps 完全够**。

### 3.4 预处理建议（实测排序）

1. **对 RapidOCR：什么都不做最好**（2× 放大反而召回 96%→88%、耗时 +27%）。它自带 DB 检测器对暗底亮字很稳。
2. **对 Tesseract：必须反色 + 2× 放大**，即使这样也只有 4% 召回 → **放弃**。
3. **颜色分离**（可选增强）：这个 UI 的价格是白色、物品名是浅灰蓝、稀有度有紫/金底色。用 HSV 阈值把"高亮近白像素"单独抠出来送 OCR，可进一步压掉背景噪声。
4. **二值化(Otsu)不要用于 RapidOCR**（会丢细笔画）。
5. **放大只对"极端小字"（<10px 高）有意义**，且放大后要用 `limit_type=max` 控制输入尺寸。

### 3.5 安装命令与最小可用代码

```bat
:: 已实测可用（Python 3.12.4, Windows 11）
pip install --user onnxruntime==1.19.2 rapidocr_onnxruntime==1.4.4 mss==10.2.0 ^
            windows-capture==2.0.1 opencv-python-headless==5.0.0.93 pillow==12.3.0 ^
            pywin32==312 pydirectinput==1.0.4 pyinstaller==6.22.3
:: 注意：opencv-python 与 opencv-python-headless 只能留一个（headless 更适合打包）
:: 注意：onnxruntime 1.32.0 在本机 miniconda 环境 import 即 0xC0000005 崩溃，务必锁 1.19.2
```

```python
# 最小可用：读一张图 / 一个 ROI
from rapidocr_onnxruntime import RapidOCR
engine = RapidOCR(config_path=r"D:\DELL\Documents\DFAuto\data\rapidocr_menu.yaml")
result, elapse = engine(r"D:\path\client.png")     # 也可传 numpy BGR 数组
for box, text, score in (result or []):
    print(text, round(score, 3), [int(v) for v in box[0]])
```

**GPU**：有 4060 可以用 `pip install onnxruntime-directml`（替换 onnxruntime）并把 `Det/Rec.use_dml=true`，理论上再快 2–5×；但本方案 ROI 已经 30–200ms，**没必要**，且 DirectML 与 PyInstaller 打包更麻烦。CPU 方案更稳。

---

## 4. 输入模拟：选型、实测与风险（最重要的一节）

### 4.1 实测发现：普通权限下输入**根本发不出去**

| 探测项 | 结果 |
|---|---|
| 游戏进程完整性 | **High**（`0x3000`） |
| 本进程完整性 | **Medium**（`0x2000`），管理员=否 |
| `SendInput` 返回值 | 正常（20 连点 40 个事件全部"插入成功"，API 开销 **0.019ms/click**） |
| **实际投递** | **0 / 3 点击、0 字符文字、0 / 5 轨迹点击**——全部丢失 |
| `SetCursorPos` | **返回 0（失败）**，光标纹丝不动 |
| `SetForegroundWindow` / `BringWindowToTop` / `SetActiveWindow` / `SwitchToThisWindow` / `AttachThreadInput+SFW` | **全部失败**，前台仍是游戏 |
| pydirectinput / pyautogui / keybd_event | API 调用都"成功"，**实际投递都为 0** |

**根因**：Windows UIPI（用户界面特权隔离）。微软文档明确：*"This function is subject to UIPI. Applications are permitted to inject input only into applications that are at an equal or lesser integrity level."* 且 *"neither GetLastError nor the return value will indicate the failure was caused by UIPI blocking."* —— 这就是"调用成功但啥也没发生"的原因。同样，Medium 进程也**不能**把前台从 High 完整性窗口抢走。

> **结论（硬要求）**：想用 SendInput 操作这个游戏，**自动化进程必须以管理员身份运行**（完整性 High）。
> 不想提权 → 只剩**硬件 HID**（KMBox / Arduino Leonardo / 树莓派 USB gadget）一条路，见 4.3。

### 4.2 选型矩阵

| 方案 | 原理 | 能否穿过 UIPI（Medium→High） | ACE 视角 | 上手 | 风险 | 结论 |
|---|---|---|---|---|---|---|
| **SendInput**（ctypes / `pydirectinput` / `pyautogui` 底层） | 系统输入队列注入 | ❌ 需要同/更高完整性 | 标准 API，**用户态可见、易被行为分析**；部分反作弊会 hook/丢弃注入事件 | ★☆☆ | 中（提权后可用，但有封号风险） | **推荐（管理员运行）** |
| `keybd_event` / `mouse_event` | 旧接口，内部也走 SendInput 队列 | ❌ 同上 | 同上 | ★☆☆ | 中 | 不推荐（已废弃，无优势） |
| **Interception 驱动** | 内核过滤驱动，伪造 HID 层输入 | ✅（可绕过 UIPI/部分检测） | **内核驱动 = 高风险**：驱动签名/测试签名模式、ACE 可能直接检测异常驱动；蓝屏风险 | ★★★ | **高** | **不推荐** |
| **KMBox / Arduino / 硬件 HID** | 外部 MCU 模拟真实 USB 键鼠 | ✅（真实硬件） | 对 OS 完全真实；但**端点/时序/设备指纹**仍可能被识别；需要额外硬件 | ★★☆ | 中高（成本+仍可能被服务端行为识别） | 不想提权时的唯一方案 |
| 云手机/云游戏串流 | 在远端点 | 不适用 | 不适用 | ★★★ | 高（协议风险） | 排除 |

> 关于"哪种最不容易被判宏"：**没有安全选项**。ACE 的判定是**服务端行为模型 + 客户端特征**双向的：固定间隔、固定坐标、长时间零失误、7×24 在线都会异常；SendInput 事件本身在原始输入层可被区分"注入 vs 真实设备"（部分反作弊会检查 `dwExtraInfo`、时序分布、raw input 标记）。人类化能降低"行为模型"命中率，**不能降低"注入"技术特征**，也不能规避人工审核/举报。

### 4.3 人类化参数（基于实测的规划分布）

`input_test.py` 里的 `plan_human_move()` 实测（20 次随机目标，屏幕内 90–550px 距离）：

- 步数：**中位 28.5 步**（6–60 步）
- 单次移动+点击总时长：**中位 322ms，p95 520ms**
- 每步延迟 U(4, 11)ms，步长 U(6, 14)px，三次贝塞尔控制点抖动 ±60px，末段落点抖动 ±1.2px

建议参数（保守版，宁可慢）：

| 参数 | 建议值 | 说明 |
|---|---|---|
| 移动 | 三次贝塞尔 + 控制点随机 ±(0.3~0.7 距离) | 不要直线、不要匀速 |
| 步数 | `max(6, min(60, dist/10))` | 近处也要 6 步，避免"瞬移" |
| 每步延迟 | U(4, 12)ms | 抖动 ±30% |
| 落点抖动 | ±1~3px（目标内部随机，同一按钮不要每次同一点） | 但也别抖出可点击区域 |
| 点击前停顿 | U(40, 160)ms | 模拟反应时间 |
| 按下-抬起 | U(30, 90)ms | 真实点击 50–100ms |
| **两次点击间隔** | **对数正态，中位 600ms，范围 250–2500ms** | 不要固定 100ms 连点 |
| 两个操作间 | U(1.0, 3.0)s；每 5–10 步插入 U(3, 15)s 长停顿 | 模拟看界面/思考 |
| 频率上限 | 菜单内 ≤ 1 动作 / 400ms 持续、≤ 20 动作/分钟 | 超了就是在"刷" |
| 坐标重复 | 同一坐标连续 ≤ 2 次；用相对窗口的随机偏移 | 固定坐标是行为模型最明显的特征 |
| 运行时长 | 不要 7×24，不要无人值守过夜 | 服务端在线时长异常 |

> 但请清醒：以上只能降低"人类行为检测"命中率，**不能保证不被封**。

### 4.4 结论 + 代码骨架

- **推荐**：`SendInput`（ctypes 自写，或 `pydirectinput` 薄封装）+ 人类化参数 + **管理员运行**；频率限死；只操作菜单。
- **风险等级：高**（违反用户协议；ACE 有行为检测与服务端风控；封号可能是永久的）。
- **更安全的替代**：做成"**半自动**"——只读屏、OCR 算价、把"该点哪里"高亮给用户，**点击由人完成**。这样风险从"脚本自动化"降到"辅助工具"，同时保留 90% 的效率收益。

```python
# SendInput 绝对坐标点击（管理员运行时有效）
import ctypes
from ctypes import wintypes as wt
u = ctypes.WinDLL("user32"); u.SetProcessDPIAware()

class MOUSEINPUT(ctypes.Structure):
    _fields_=[("dx",wt.LONG),("dy",wt.LONG),("mouseData",wt.DWORD),
              ("dwFlags",wt.DWORD),("time",wt.DWORD),("dwExtraInfo",ctypes.c_ulonglong)]
class _U(ctypes.Union):
    _fields_=[("mi",MOUSEINPUT)]
class INPUT(ctypes.Structure):
    _anonymous_=("u",); _fields_=[("type",wt.DWORD),("u",_U)]

def to_abs(x,y):
    vx,vy=u.GetSystemMetrics(76),u.GetSystemMetrics(77)
    vw,vh=u.GetSystemMetrics(78),u.GetSystemMetrics(79)
    return int(round((x-vx)*65535/(vw-1))), int(round((y-vy)*65535/(vh-1)))

def click(x,y):
    nx,ny=to_abs(x,y)
    for flags in (0x0001|0x8000|0x4000, 0x0002, 0x0004):   # MOVE_ABS_VIRTUALDESK / LEFTDOWN / LEFTUP
        ev=[INPUT(type=0, u=_U(mi=MOUSEINPUT(nx,ny,0,flags,0,0)))]
        n=u.SendInput(1,(INPUT*1)(*ev),ctypes.sizeof(INPUT))
        # 注意：n==1 不代表送达！必须用"截图/OCR 状态变化"验证
```

**验证输入是否真的生效（唯一可靠方法）**：点完后**截图 + 模板/OCR 判断界面是否变化**；连续 N 次无变化 → 报警退出（不要盲目连点）。`input_test.py` 里用"面板收到的点击次数"来验证，生产里用"界面状态"验证。

---

## 5. 打包（PyInstaller）

### 5.1 实测

- PyInstaller **6.22.3**（`pip install --user pyinstaller`），Python 3.12.4。
- 参考 spec：`research/bench/pkg_example.spec`（**onedir**，自动 `collect_data_files("rapidocr_onnxruntime")` 收模型 + `data/rapidocr_menu.yaml` + `ocr_gt.json`）。
- 最小 OCR demo：`research/bench/pkg_demo_app.py`，构建产物 `research/out/dist/pkg_demo_app/`。
- **实测结果**：构建成功（1 分钟内）；产物 **224.4 MB**（onedir，含 opencv/onnxruntime/模型）；
  `pkg_demo_app.exe` 直接双击可运行，**加载模型 2.34s + OCR 3.88s，输出 47 行**（与源码运行一致）；
  从启动到退出总耗时 7.1s。**无 VC 运行库/无 Python 环境依赖**。
- **打包后中文乱码坑**：exe 控制台输出中文变 `ҽ�Ʋ���`——Windows 控制台默认 GBK。
  解决：程序入口 `sys.stdout.reconfigure(encoding="utf-8")`，或运行时设 `PYTHONUTF8=1`；
  写日志文件时统一 `encoding="utf-8"`。

### 5.2 建议

| 项 | 建议 | 原因 |
|---|---|---|
| onefile vs onedir | **onedir** | rapidocr+onnxruntime+opencv 合计 ~200MB；onefile 每次启动解压 5–15s，且杀软误报更高 |
| 模型/配置 | 必须显式 `collect_data_files("rapidocr_onnxruntime")` | 否则运行时 `FileNotFoundError: models/ch_PP-OCRv4_det_infer.onnx` |
| onnxruntime DLL | 官方 hook 已处理；若报缺 `onnxruntime_providers_shared.dll` 就 `collect_dynamic_libs("onnxruntime")` | 常见坑 |
| 中文路径 | exe/项目放 **ASCII 路径**（如 `D:\DFAuto\`，本机实际 `D:\DELL\Documents\DFAuto\` 也是 ASCII） | onefile 解压目录 `_MEIxxxx` + 中文路径会出奇怪问题；必要时 `--runtime-tmpdir %LOCALAPPDATA%\DFAuto\tmp` |
| 管理员权限 | spec 里 `uac_admin=True`（或命令行 `--uac-admin`） | 让双击 exe 自动弹 UAC，否则 §4 输入全废 |
| 免安装 | onedir 整个目录拷走即可（含 VC 运行库时无需另装） | 用户非管理员也能放 `%LOCALAPPDATA%\DFAuto` |
| 杀软 | 不要加壳/混淆/反调试；能签名就签名 | 加壳只会让 Defender/ACE 更可疑 |
| 资源热更新 | 模板图/锚点/物品目录放外部 `data/`，exe 只读 | 游戏更新后不用重新打包 |

### 5.3 非管理员的开机自启（需要管理员的事项另见 §9）

| 方式 | 步骤 | 限制 |
|---|---|---|
| **启动文件夹（最简单）** | `Win+R` → `shell:startup` → 放 exe 快捷方式 | **不以管理员启动**（UAC 未提权），因此**输入不可用**；只适合"半自动辅助"版本 |
| **任务计划程序 + 最高权限** | `taskschd.msc` → 创建任务 → 触发器"登录时" → 操作指向 exe → **勾选"使用最高权限运行"** | 保存带"最高权限"的任务**需要管理员权限**（非提权用户会提示凭据错误）→ 这一步必须用户手动、在管理员会话里做一次 |
| 计划任务（当前用户、无最高权限） | 同上但不勾最高权限 | 可以创建，但仍是 Medium → 输入不可用 |

---

## 6. 进程 / 窗口控制

1. **找窗口**：`EnumWindows` 过滤 `class == "UnrealWindow"` 且标题含"三角洲行动"（或 `GetWindowThreadProcessId` 得到 pid 再匹配进程名 `DeltaForceClient-Win64-Shipping`）。**只调用 `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)`** 查完整性级别；**绝不要用 `PROCESS_VM_READ` 打开游戏进程**（那是"读内存"，ACE 会管，本方案不需要）。
2. **置前**：正常流程**根本不需要**——用户进游戏菜单时游戏本来就在前台。实测从 Medium 进程 `SetForegroundWindow`/`BringWindowToTop`/`SwitchToThisWindow`/`AttachThreadInput` **全部失败**（High 完整性前台锁 + UIPI）。所以：
   - 不要写"抢前台"逻辑（失败率高，且频繁调用像坏行为）；
   - 启动时检测 `GetForegroundWindow()==game_hwnd`，不是前台就**提示用户切回游戏**，而不是自己抢。
3. **窗口尺寸变化**：本游戏窗口 **没有 `WS_THICKFRAME`/`WS_MAXIMIZEBOX`**，用户拖不了大小；只有改游戏内分辨率/画面模式才会变。但**仍应每次循环重新 `GetClientRect`**，把所有模板/锚点按 `client_w/基准宽`、`client_h/基准高` 归一化缩放（UI 锚点会跟着变）。
4. **最小化**：不要最小化。WGC 对最小化窗口**没有帧**（DWM 不再合成），PrintWindow/桌面抓取也拿不到。检测到 `IsIconic` 就暂停并提示。
5. **多实例**：`Get-Process DeltaForceClient-Win64-Shipping | Measure` 数进程；>1 时**直接拒绝运行**（防止把输入发到错误窗口/多开违规）。同时 `EnumWindows` 里若出现多个 `UnrealWindow` 也要报错。
6. **标题/类名随版本变**：把 `窗口标题、类名、进程名、客户区尺寸` 都做成配置项，启动自检失败就给清晰报错（而不是盲点）。

---

## 7. 最终推荐技术栈（可直接照抄）

| 层 | 选型 | 版本（实测过） | 作用 |
|---|---|---|---|
| 语言 | Python | **3.12.4**（miniconda） | 3.14 太新，onnxruntime/winrt 兼容性未知 |
| 截屏 | `windows-capture`（WGC 常驻流） | **2.0.1** | 主方案：抗遮挡、60fps、窗口坐标 |
| 截屏兜底 | `mss` | **10.2.0** | WGC 失败时全屏抓取 + 客户区裁剪 |
| 图像 | `opencv-python-headless` + `Pillow` + `numpy` | **5.0.0.93 / 12.3.0 / 2.5.3** | 模板匹配、颜色分离、缩放 |
| OCR | `rapidocr_onnxruntime` + `onnxruntime` | **1.4.4 / 1.19.2** | 中文/数字识别（**只跑 ROI**） |
| 配置 | `PyYAML` | 6.0.3 | `data/rapidocr_menu.yaml` |
| 输入 | `pywin32`(窗口/句柄) + ctypes `SendInput`（或 `pydirectinput`） | **312 / 1.0.4** | 键鼠模拟（**管理员运行**） |
| 打包 | `pyinstaller` | **6.22.3** | onedir + uac_admin |
| 可选 | `winrt-*`（Windows OCR）、`dxcam`、`pytesseract` | — | 仅作对比/兜底，生产不需要 |

> 注：`pytesseract`/`dxcam`/`winrt-*` 只在本报告里用于对比验证，**最终栈里可以全部删掉**，减小体积与打包难度。

---

## 8. 风险与合规提示（必须让使用者知情）

1. **自动化操作违反游戏用户协议**（腾讯《三角洲行动》用户协议禁止使用外挂/脚本/自动化工具），**有被封号的风险**，且可能是**永久封禁**、甚至连带实名信息。这是使用本方案必须接受的代价。
2. **ACE 是内核级反作弊**：它看得见进程、模块、句柄、输入注入、截图行为。本方案虽然不读内存不注入，但"程序持续截屏 + 模拟输入"在 ACE 眼里就是自动化特征。
3. **降低风险的现实做法**：
   - 只做**菜单/特勤处/交易行**，**绝不进入对局**（对局内自动化几乎必封，且影响他人）；
   - **半自动 > 全自动**：读屏给建议、人点确认；
   - 限频、限时、随机化、不要 7×24 挂机；
   - 单账号使用，不要多开；
   - 不要试图隐藏进程/驱动/加壳（反而更容易触发反作弊）。
4. **本报告没有、也不建议做的事**：读内存、注入 DLL、改包、驱动级注入、绕过 ACE、多开、账号池。
5. **数据合规**：截图只在本机处理，**不要上传云端 OCR**（否则游戏画面/账号信息外传，风险更高）。

---

## 9. 需要管理员权限的事项清单

| 事项 | 是否必须管理员 | 说明 |
|---|---|---|
| 安装 Python 包到用户目录（`pip --user`） | ❌ | 本报告全部依赖已用 `--user` 装好 |
| 截屏（WGC/mss） | ❌ | 普通用户即可（实测通过） |
| OCR（RapidOCR/CPU） | ❌ | 普通用户即可 |
| **向游戏窗口发送键鼠（SendInput）** | ✅ **必须** | 游戏进程 High 完整性，Medium 进程被 UIPI 静默丢弃（实测） |
| 把 Medium 工具窗口切到前台 | ✅ 实际做不到 | High 前台时被前台锁+UIPI 拒绝；不要依赖 |
| 关闭 Windows 缩放/改显示设置 | ✅ | 一般不需要（本机 100%） |
| 安装 Interception 驱动 / 测试签名模式 | ✅ | **不建议**（驱动风险 + 需要重启） |
| 创建"最高权限"计划任务 | ✅ | 保存任务时需要管理员会话 |
| PyInstaller 打包 | ❌ | 普通用户可打包；只是 exe 运行时要提权 |
| 修改游戏文件/配置 | ❌ | **本方案不需要，也不应做** |

**非管理员用户的操作步骤**（给最终用户）：
1. 右键 `DFAuto.exe` → **以管理员身份运行**（或属性→兼容性→勾选"以管理员身份运行此程序"）；
2. 若双击无反应，检查是否被 UAC 拦截/杀软拦截；
3. 若不想每次提权：让管理员在"任务计划程序"里创建"登录时 + 最高权限"的任务（一次即可）。

---

## 10. 失败回退阶梯

| 级别 | 触发条件 | 回退动作 |
|---|---|---|
| L0 | 正常 | WGC 流 + ROI OCR + SendInput（管理员） |
| L1 | WGC 无帧/黑屏（ACE 更新、驱动问题） | 切 `mss` 全屏抓取 + 裁剪客户区，并要求窗口完整可见 |
| L2 | mss 也黑（远程串流/虚拟显示器异常） | 切 `dxcam`（DXGI 复制）；仍失败则提示用户"当前显示环境不支持截屏" |
| L3 | OCR 关键行置信度低 / 物品名匹配失败 | 模板匹配兜底 + 重试 2 次 + 把该区域截图存 `logs/` 让人工看 |
| L4 | 输入无效果（点完界面没变） | **立即停止**（不要连点），提示"可能未以管理员运行 / 被反作弊拦截" |
| L5 | 游戏窗口尺寸/分辨率/标题变化 | 用归一化锚点自适应；自适应失败则要求重新校准 |
| L6 | 任何异常 | 全局 `Esc`/热键急停 + 鼠标移出游戏 + 停止发送输入 |

---

## 11. 剩余风险（诚实清单）

1. **ACE 行为检测不可控**：即使技术链路全通，服务端仍可能判"脚本行为"→ 封号。**这是无法用技术消除的风险**。
2. **ACE 版本更新**可能：拦截截图（WGC 拿黑帧）、拦截 SendInput、改变窗口类名/标题 → 需要版本自检与回退（§10）。
3. **游戏 UI 改版**会让模板/锚点/ROI 失效 → 需要校准工具 + 外部配置热更新。
4. **本机环境的特殊性**：单屏 1920×1080@100%；若换到 150% 缩放/多屏/远程串流，坐标换算与截屏可用性需重新验证（脚本已内置 DPI 感知与多显示器枚举，但**未在 150% 下实测**）。
5. **性能**：本报告耗时是"游戏运行 + 其它任务并发"下的偏悲观值；空载会更快，但也可能因笔记本降频变慢 → 以 `capture_test.py`/`ocr_test.py` 现场复测为准。
6. **未验证项**：最小化窗口行为（为避免打扰正在运行的游戏未做最小化实验）；PaddleOCR 精度（未安装）；GPU(DirectML) OCR；Interception/硬件 HID（无硬件）。
7. **法律/合规**：自动化本身违反用户协议，本文仅做技术评估，不构成"可以安全使用"的承诺。

---

## 12. 附录

### 12.1 可运行脚本（`research/bench/`）

| 脚本 | 作用 | 安全 |
|---|---|---|
| `env_check.py` | Python/权限/完整性级别/显示器 DPI/依赖版本/Tesseract/游戏窗口几何/WinOCR 语言/截屏前置条件 → `research/out/env_report.json` | 只读 |
| `capture_test.py` | 6 种截屏方式对比（尺寸/黑屏率/耗时/像素一致性）+ 遮挡实验 + WGC 客户区偏移验证 → `research/out/capture_report.json` | 只截屏 |
| `ocr_test.py` | RapidOCR / Tesseract / Windows OCR 三引擎 + 预处理 + ROI + CER 评估 → `research/out/ocr_report*.json` | 只截屏 |
| `input_test.py` | SendInput/人类化/第三方库对比 + UIPI 探测（靶子=自建面板）→ `research/out/input_report.json` | **绝不向游戏发输入** |
| `ocr_gt.json` | 25 条人工 GT（导航/物品/价格/按钮） | — |
| `pkg_demo_app.py` + `pkg_example.spec` | PyInstaller onedir 打包验证 | — |

```bat
cd D:\DELL\Documents\DFAuto
python research\bench\env_check.py
python research\bench\capture_test.py --frames 6 --occlusion-test
python research\bench\ocr_test.py --image research\out\ocr_input_client.png --prep none
python research\bench\ocr_test.py --image research\out\ocr_input_client.png --roi 700,85,260,40 --gt none
python research\bench\input_test.py
```

### 12.2 原始数据

`research/out/` 下：`env_report.json`、`capture_report.json`、`ocr_report_final_full.json`、
`ocr_report_final_nav.json`、`ocr_report_final_grid.json`、`ocr_report_final_panel.json`、`input_report.json`、
截图 `cap_*.png`、`ocr_input_client.png`；调优配置在 `data/rapidocr_menu.yaml`。

### 12.3 参考

- SendInput / UIPI：<https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-sendinput>
- PrintWindow：<https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-printwindow>
- Windows.Graphics.Capture：<https://learn.microsoft.com/en-us/windows/win32/graphics-capture/overview>
- DXGI Desktop Duplication：<https://learn.microsoft.com/en-us/windows/win32/direct3ddxgi/desktop-dup-api>
- 完整性级别/强制完整性控制：<https://learn.microsoft.com/en-us/windows/win32/secauthz/mandatory-integrity-control>
- RapidOCR：<https://github.com/RapidAI/RapidOCR>
- python-mss：<https://github.com/BoboTiG/python-mss>
- windows-capture（WGC 的 Python 封装）：<https://github.com/NiiightmareXD/windows-capture>
- DXcam：<https://github.com/ra1nty/DXcam>
- PyInstaller：<https://pyinstaller.org/en/stable/usage.html>
