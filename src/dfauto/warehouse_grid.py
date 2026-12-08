# -*- coding: utf-8 -*-
"""仓库组网坐标模型（2026-11-22 实机测量定稿）.

把出售页右侧仓库抽象成一棵可编址的坐标树，供"想卖哪里卖哪里"定位使用：

    容器进入键容器条 (CAT_STRIP)
      ├─ 主仓库   (node 0)  47x9 当前 / 51x9 最终  —— 需滚动
      ├─ 拓展箱1  (node 1)  9x8  (72格)
      ├─ ...
      ├─ 拓展箱7  (node 7)
      ├─ 拓展箱8  (node 8)  高级钓鱼箱 —— 当前存在
      └─ 拓展箱9  (node 9)  外推预留 —— 当前界面无图标，按间距外推

全部坐标为**客户区 1600x900 归一化 (0~1)**；窗口在屏幕上的偏移由
winio.WindowInfo.client_rect() 提供（实测屏幕偏移约 (256,90)，会随窗口移动变化，
所以对外一律用归一化坐标，由调用方换算到屏幕）。

实测证据见 docs/audit/WAREHOUSE_NETWORK_20261122.md 与同目录截图。
"""
from __future__ import annotations

from dataclasses import dataclass, field

# ---------------------------------------------------------------- 基准
CLIENT_W = 1600
CLIENT_H = 900
CELL_PX = 54                      # 格子边长(正方形)，实测行距/列距均 54px
SCROLL_PX_PER_NOTCH = CELL_PX     # 滚轮 1 notch = 1 行 = 54px（single_01/02 实测 53/107px）
SCROLL_ROWS_PER_NOTCH = 1

# 网格：第 1 格中心（客户区像素）实测 (1059,179)；外框左上 (1032,152)
GRID_FIRST_CX = 1059.0
GRID_FIRST_CY = 179.0
GRID_COLS = 9
GRID_VISIBLE_ROWS = 8             # 一屏可见 8 行

# 归一化网格步进
CELL_NX = CELL_PX / CLIENT_W      # 0.03375
CELL_NY = CELL_PX / CLIENT_H      # 0.06000
GRID_X0_N = GRID_FIRST_CX / CLIENT_W   # 0.6619 第1列中心
GRID_Y0_N = GRID_FIRST_CY / CLIENT_H   # 0.1989 第1行中心(视口顶行)

# ---------------------------------------------------------------- 容器进入键容器条
# 实测图标中心 x≈993px → 归一化 0.621；纵向间距 42px。
CAT_X_PX = 993.0
CAT_X_N = CAT_X_PX / CLIENT_W          # 0.6206
CAT_MAIN_HOUSE_PX = 135.0              # 顶层"房子"图标(主仓库快捷入口)
CAT_MAIN_PX = 168.0                    # "主仓库 364/423"文字项
CAT_FIRST_EXT_PX = 208.0               # 第1拓展箱(中级材料箱)
CAT_STEP_PX = 42.0                     # 相邻容器键间距(第1~7实测)
# 实测各拓展箱 y：208/250/292/334/376/418/460/504；第7→8 间距 44px（略大）。
# 用显式表覆盖 node8 的偏移，node9 按 42px 外推到 546。
CAT_EXT_Y_OVERRIDE = {8: 504.0}
CAT_EXT_COUNT_EXISTING = 8             # 当前实际存在 8 个拓展箱(第8=高级钓鱼箱 y=504)
CAT_EXT_COUNT_PLANNED = 9              # 按用户要求预留到第9个

# 实测容器名(点击 tooltip 读取)，仅作参考；名字会随库存变化，定位以 node 序号为准
CAT_NAMES: dict[int, str] = {
    0: "主仓库", 1: "中级材料箱", 2: "高级医药箱", 3: "高级医药箱(2)",
    4: "高级弹药箱", 5: "高级弹药箱(2)", 6: "初级医药箱", 7: "中级装备箱",
    8: "高级钓鱼箱", 9: "(第9拓展箱-预留)",
}


def cat_y_px(node: int) -> float:
    """容器 node 的进入键 y（客户区像素）。node 0=主仓库, 1..9=拓展箱。"""
    if node == 0:
        return CAT_MAIN_PX
    if node in CAT_EXT_Y_OVERRIDE:
        return CAT_EXT_Y_OVERRIDE[node]
    if node > CAT_EXT_COUNT_EXISTING:   # 外推预留位
        return CAT_EXT_Y_OVERRIDE.get(8, 504.0) + (node - 8) * CAT_STEP_PX
    return CAT_FIRST_EXT_PX + (node - 1) * CAT_STEP_PX


def cat_y_n(node: int) -> float:
    return cat_y_px(node) / CLIENT_H


def cat_key(node: int) -> tuple[float, float]:
    """容器进入键的归一化点击坐标 (nx,ny)。"""
    return (CAT_X_N, cat_y_n(node))


# ---------------------------------------------------------------- 格子坐标
@dataclass(frozen=True)
class Cell:
    node: int          # 容器编号 0=主仓库
    row: int           # 逻辑行(0起)，拓展箱 0..7 或 0..15；主仓库 0..46/50
    col: int           # 逻辑列(0..8)
    nx: float          # 归一化中心 x
    ny: float          # 归一化中心 y（视口内；需先把 row 滚入视口）
    screen_row: int    # 当前视口内的屏幕行 0..7


def cell_norm(node: int, row: int, col: int, view_top_row: int = 0) -> tuple[float, float]:
    """格子中心的归一化坐标。

    view_top_row: 当前视口顶部的逻辑行号。主仓库滚动时用它把逻辑行映射到屏幕行。
    若 row 不在 [view_top_row, view_top_row+8) 内，说明该行未显示在屏幕上，
    需先调用 scroll_notches() 把它滚入视口。
    """
    sr = row - view_top_row
    if not (0 <= sr < GRID_VISIBLE_ROWS):
        raise ValueError(f"row {row} 不在视口 [{view_top_row},{view_top_row+GRID_VISIBLE_ROWS})，"
                         f"请先滚动 (差 {sr} 行)")
    if not (0 <= col < GRID_COLS):
        raise ValueError(f"col {col} 超出 0..{GRID_COLS-1}")
    nx = GRID_X0_N + col * CELL_NX
    ny = GRID_Y0_N + sr * CELL_NY
    return (round(nx, 5), round(ny, 5))


def scroll_notches(target_row: int, view_top_row: int) -> int:
    """把 target_row 滚入视口所需的滚轮格数。

    正值=向上滚(看更小的行)，负值=向下滚(看更大的行)。
    策略：让目标行落在视口中部(第4行)，减少后续微调。
    """
    desired_top = max(0, target_row - GRID_VISIBLE_ROWS // 2)
    delta_rows = view_top_row - desired_top      # 需向上滚的行数
    return delta_rows * SCROLL_ROWS_PER_NOTCH


def rows_to_top_row(notches: int, start_top: int = 0) -> int:
    """从 start_top 出发滚动 notches 后的视口顶行（正值向上，负向下）。"""
    return max(0, start_top - notches * SCROLL_ROWS_PER_NOTCH)


# ---------------------------------------------------------------- 容量 / 极限推导
MAIN_WAREHOUSE_ROWS_NOW = 47       # 当前 47x9=423 (与 tooltip 364/423 吻合)
MAIN_WAREHOUSE_ROWS_MAX = 51       # 最终 51x9=459
EXT_ROWS_BASE = 8                  # 基础拓展箱 9x8=72 (与高级弹药箱 0/72 吻合)
EXT_ROWS_MAX = 16                  # 极限拓展箱 9x16=144


def ext16_cells(node: int, view_top_row: int = 0) -> list[Cell]:
    """9x16 极限拓展箱的全部 144 格坐标（分批：每 8 行一屏，需滚动两次）。

    返回的是"逻辑坐标 + 归一化列坐标"；ny 只对落在当前视口的 8 行有效，
    其余行的 Cell 仍给出 row/col，调用方按 view_top_row 分批滚动后取 cell_norm。
    """
    out: list[Cell] = []
    for r in range(EXT_ROWS_MAX):
        for c in range(GRID_COLS):
            sr = r - view_top_row
            nx = round(GRID_X0_N + c * CELL_NX, 5)
            ny = round(GRID_Y0_N + sr * CELL_NY, 5) if 0 <= sr < GRID_VISIBLE_ROWS else None
            out.append(Cell(node, r, c, nx, ny, sr))
    return out


def address_table() -> list[dict]:
    """全部容器节点 + 容量 + 进入键的清单，供 GUI/文档展示。"""
    rows = []
    for node in range(0, CAT_EXT_COUNT_PLANNED + 1):
        if node == 0:
            cap_now, cap_max = MAIN_WAREHOUSE_ROWS_NOW * GRID_COLS, MAIN_WAREHOUSE_ROWS_MAX * GRID_COLS
            dims = f"{MAIN_WAREHOUSE_ROWS_NOW}x{GRID_COLS}→{MAIN_WAREHOUSE_ROWS_MAX}x{GRID_COLS}"
            exists = True
        else:
            cap_now, cap_max = EXT_ROWS_BASE * GRID_COLS, EXT_ROWS_MAX * GRID_COLS
            dims = f"{GRID_COLS}x{EXT_ROWS_BASE}→{GRID_COLS}x{EXT_ROWS_MAX}"
            exists = node <= CAT_EXT_COUNT_EXISTING
        nx, ny = cat_key(node)
        rows.append({
            "node": node,
            "name": CAT_NAMES.get(node, ""),
            "exists": exists,
            "dims": dims,
            "capacity_now": cap_now,
            "capacity_max": cap_max,
            "key_nx": nx, "key_ny": ny,
            "key_px": (CAT_X_PX, cat_y_px(node)),
        })
    return rows


if __name__ == "__main__":
    import json
    print("== 容器组网 ==")
    for r in address_table():
        print(f" node{r['node']} {r['name']:<14} {r['dims']:<18} "
              f"key=({r['key_nx']},{r['key_ny']}) px={r['key_px']} exists={r['exists']}")
    print("\n== 网格 ==", f"cols={GRID_COLS} visible_rows={GRID_VISIBLE_ROWS} "
          f"cell={CELL_PX}px x0={GRID_X0_N} y0={GRID_Y0_N} step=({CELL_NX},{CELL_NY})")
    print("cell(0,0,0)=", cell_norm(0, 0, 0, 0), " cell(0,7,8)=", cell_norm(0, 7, 8, 0))
    print("9x16 cells:", len(ext16_cells(1)))
    print("scroll target row20 from top0 ->", scroll_notches(20, 0), "notches, new top",
          rows_to_top_row(scroll_notches(20, 0), 0))
