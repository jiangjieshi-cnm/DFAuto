# DFAuto 架构与接口约定 (v1)

> 目标：在《三角洲行动》**窗口化**运行状态下，用「屏幕截图 + OCR + 拟人化键鼠」完成
> 「价格情报 → 生产计划 → 特勤处制造 → 部门兑换 → 交易行买卖」的全链路自动化。
> 不注入 DLL、不读游戏内存、不修改游戏文件。

## 0. 环境事实（本机实测）

| 项 | 值 |
|---|---|
| 显示 | 单屏 1920×1080；游戏窗口客户区 960×540（16:9），可任意缩放 |
| 截图 | `PIL.ImageGrab` 全屏截取 + 按 client rect 裁剪 **可用**（约 20-25ms/帧）；`PrintWindow`/`BitBlt` 对游戏窗口 **全黑，禁用** |
| 输入 | 标准 `SendInput`；**当游戏窗口在前台时会被 UIPI 拦截**（游戏进程为 High 完整性，本工具 Medium）→ 必须提权运行，或让游戏以 Medium 运行 |
| OCR | RapidOCR(onnxruntime) 在 960×540 原生帧上：44 个文本框，中文/价格/时间识别率高；全帧约 1.3~1.5s，局部 ROI 0.7~1.8s |
| 依赖 | 独立 venv：`numpy 1.26.4 / opencv 4.10 / onnxruntime 1.19.2 / rapidocr-onnxruntime 1.4.4`（miniconda 全局环境里 onnxruntime 会 access violation，必须用 venv） |

## 1. 目录

```
DFAuto/
  src/dfauto/
    winio.py      窗口/截图/输入（已成）
    ocr.py        RapidOCR 封装：整帧/ROI、文字行、关键词/正则检索
    vision.py     模板匹配、颜色掩码、坐标/裁剪工具
    ui_map.py     界面定义：screen(关键词集, ROI) + button(文本→点击)
    session.py    游戏会话：截图、分类当前界面、点击文本、等待、动作日志
    flows.py      高层流程：进特勤处/选物品/制造/领取/兑换/交易行
    planner.py    制造经济模型：成本/收益/小时利润/潮汐保值分 → 生产计划
    market/
      sources.py  行情源适配器（zxfps / moligod / kkrb / 备用）
      store.py    SQLite 历史价格库 + 趋势指标
    config.py     配置加载（config/config.yaml）
    safety.py     风控：频率限制、最大花费、急停、干跑
    gui.py        tkinter 图形界面
    app.py        入口（GUI / CLI）
  data/           配方库、兑换表、UI 锚点、价格库
  config/config.yaml
  tools/          探测/基准/打包脚本
  tests/          mock 界面与集成测试
  docs/           设计、研究、使用说明
```

## 2. 坐标约定（重要）

- **所有业务逻辑使用归一化坐标 `(nx, ny) ∈ [0,1]²`**，相对游戏 **客户区** 左上角。
- 点击 = `session.click_norm(nx, ny)` → `winio` 换算为屏幕物理像素。
- 任何固定像素坐标视为“锚点提示”，使用前必须经 OCR/模板校验。

## 3. 关键接口

### ocr.py
```python
@dataclass
class TextLine:
    text: str; score: float
    box: tuple[float,float,float,float]      # 像素 x0,y0,x1,y1（相对传入图）
    @property center -> (x,y)

class Ocr:
    def read(self, img: np.ndarray, roi: tuple[float,float,float,float] | None = None,
             scale: float = 1.0) -> list[TextLine]
    def find(self, lines, pattern: str | re.Pattern, min_score=0.5) -> list[TextLine]
    def one(self, lines, pattern) -> TextLine | None
    @staticmethod digits(text) -> int | None       # "16,369" -> 16369, "1.2万" -> 12000
```

### session.py
```python
class GameSession:
    win: winio.WindowInfo
    ocr: Ocr
    def shot(self, *, fresh=True) -> Frame            # 截图 + 缓存
    def lines(self, *, force=False) -> list[TextLine] # 当前帧 OCR（含坐标归一化）
    def classify(self) -> str                         # 界面名，未知返回 "unknown"
    def click_text(self, pattern, *, timeout=..., button="left") -> bool
    def click_norm(self, nx, ny, *, human=True) -> None
    def wait_for(self, pattern, timeout=8.0) -> tuple[bool, TextLine|None]
    def press(self, key)
    def log_action(self, name, detail, ok)
```

### planner.py
```python
@dataclass
class CraftOption:
    facility: str; output: str; output_qty: int
    materials: list[Material]; craft_seconds: int
    sell_price: int; material_cost: int; fee_rate: float
    profit: int; profit_per_hour: float
    trend_score: float; score: float; confidence: float
    notes: list[str]

@dataclass
class Plan:
    generated_at: float; quotes_snapshot: dict[str, ItemQuote]
    options: list[CraftOption]                 # 已排序（score 降序）
    slots: dict[str, list[CraftOption]]        # 每个设施分配的任务
    buy_list: list[MaterialNeed]               # 需要买入/兑换的材料及最高可接受价
    report_md: str
```

### market/sources.py
```python
@dataclass
class ItemQuote:
    name: str; price: int; source: str; ts: float
    change_1d: float|None; change_7d: float|None; change_30d: float|None
def fetch_all() -> dict[str, ItemQuote]     # 按 config.market.source_order 依次尝试
```

## 4. 数据 schema

- `data/recipes.json`：`{"recipes":[{"facility":"workbench","output":".300BLK TTV","output_qty":120,"materials":[{"name":"高级燃料","qty":1}],"craft_seconds":28800,"required_level":3,"confidence":"high","source":[...]}]}`
- `data/exchanges.json`：`{"exchanges":[{"output":"高级燃料","output_qty":2,"materials":[{"name":"盒装挂耳咖啡","qty":1},{"name":"海盗弯刀","qty":1}],"location":"部门/军需官","limits":"…"}]}`
- `data/prices.db`（SQLite）：`quotes(name TEXT, price INT, ts REAL, source TEXT)`

## 5. 安全 / 合规（写进产品与文档）

- 仅模拟正常玩家操作；**不读内存、不注入、不改包**。
- 动作频率、轨迹、时序人类化；单次会话动作上限、每小时花费上限。
- 默认**干跑（dry-run）**：只识别与计划、不点击；首次运行由用户确认后切换实跑。
- 急停：`F12` 或鼠标移到屏幕左上角立即停止。
- 明确提示：自动化脚本违反游戏用户协议，有封号风险，用户自负。

## 6. 运行环境

- `启动.bat` → 需要管理员时用 `ShellExecuteW("runas")` 自提权（用户点一次“是”）。
- 打包：PyInstaller onedir；OCR 模型需随包。
