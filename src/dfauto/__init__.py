"""DFAuto - Delta Force (三角洲行动) 特勤处自动生产工具.

模块划分:
  winio     Windows 窗口发现 / 截屏 / 前台切换 / 键鼠注入
  vision    截图分析: 模板匹配 + OCR, 区域定位
  ocr       中文 OCR 引擎封装 (RapidOCR / PaddleOCR / Tesseract 可切换)
  game      游戏状态机: 大厅 -> 特勤处 -> 工作台/制药台/防具台 -> 部门 -> 交易行
  market    价格数据: zxfps 知识站 + 备用源, 本地历史库 (SQLite)
  planner   制造盈利计算与生产计划 / 潮汐判断
  ui        GUI (tkinter)
  config    配置读写
"""

__version__ = "0.1.5"
