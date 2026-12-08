# -*- coding: utf-8 -*-
"""9-10 点专用：盘点仓库里 5.45x39 子弹的格子位置，并排进售卖清单.

    python _task_545.py --scan                      # 扫 拓展箱1..3（默认），只读
    python _task_545.py --scan --nodes 0,1,2 --pages 2
    python _task_545.py --apply                     # 把扫到的 5.45x39* 写进售卖清单

为什么要有它（2026-11-30 用户口径）：
「9-10 点找一个不影响新一轮制造的时间，停止程序并且关游戏（做完再关），看一眼仓库
里 5.45x39 的子弹的位置，排上去（卖）」。卖单要靠 (容器, 竖排, 横排) 定位，
手工数格子容易错一格卖错东西，所以这里用「点开格子 → 读表单完整名 → ESC」
的方式逐格盘点：表单名对得上才算命中，认错不会上架（本脚本也不上架）。

安全边界：
* 只读游戏界面（点开表单后立刻 ESC 关掉），不点「出售」「一键补齐」等任何成交键；
* 只在 ``--apply`` 时写 ``data/custom_sell_list.json``（先备份 .bak_<时间>）；
* 常驻循环还在跑（status.json 有心跳且进程活着）时直接拒绝，避免两个进程抢同一个
  游戏窗口（2026-11-30 02:31 的静默崩溃就是并发操作诱因）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from dfauto import anchors as A          # noqa: E402
from dfauto import config as C           # noqa: E402

from dfauto import warehouse_grid as WG  # noqa: E402
from dfauto.flows import GameFlows       # noqa: E402
from dfauto.session import GameSession   # noqa: E402

OUT = ROOT / "data" / "_scan_545.json"
WANT = "5.45x39"


def log(msg: str, level: str = "info") -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def loop_running() -> tuple[bool, str]:
    """常驻循环是否还在跑（有心跳 + 进程活着）。"""
    p = ROOT / "data" / "loop" / "status.json"
    if not p.exists():
        return False, "无 status.json"
    try:
        st = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return False, f"status.json 读不了：{exc!r}"
    pid = int(st.get("pid") or 0)
    beat = float(st.get("updated_at") or 0)
    silent = time.time() - beat if beat else 1e9
    alive = False
    if pid:
        try:
            os.kill(pid, 0)
            alive = True
        except Exception:  # noqa: BLE001
            alive = False
    if alive and silent < 120:
        return True, f"pid={pid} phase={st.get('phase')} 心跳 {silent:.0f}s 前"
    return False, f"pid={pid} alive={alive} 心跳 {silent / 60:.1f} 分钟前"


def _on_sell(sess) -> bool:
    """还在出售页吗（顶部「上架数量 n/m」还在就算在）."""
    try:
        return any("上架数量" in ln.text for ln in sess.read(force=True))
    except Exception:  # noqa: BLE001
        return False


def _reenter(flows, sess, node: int) -> None:
    """ESC 把交易行退掉后，重新进出售页并选回容器."""
    try:
        flows._market_ensure("sell")
        time.sleep(0.8)
        nx, ny = WG.cat_key(node)
        sess.click_norm(nx, ny, tag=f"scan_reenter_{node}")
        time.sleep(1.2)
        for _ in range(6):
            sess.scroll(3, at=(0.75, 0.55))
            time.sleep(0.08)
    except Exception:  # noqa: BLE001
        pass


def scan(sess: GameSession, flows: GameFlows, nodes: list[int], pages: int,
         rows_per_page: int, start_row: int = 0,
         want: str = "") -> tuple[list[dict], list[dict]]:
    grid = A.ANCHORS["market"].get("sell_cell_grid") or {}
    x0, y0 = float(grid["x0"]), float(grid["y0"])
    cw, ch = float(grid["cw"]), float(grid["ch"])
    cols = int(grid.get("cols", 8))
    rows = min(rows_per_page, int(grid.get("rows", 8)))
    at = (0.80, 0.50)
    found: list[dict] = []
    seen: list[dict] = []

    for node in nodes:
        nx, ny = WG.cat_key(node)
        sess.click_norm(nx, ny, tag=f"scan_cat_node_{node}")
        time.sleep(1.2)
        # 回到顶部：上一次可能停在下面
        for _ in range(8):
            sess.scroll(4, at=at)
            time.sleep(0.08)
        time.sleep(0.5)
        top = 0
        for page in range(pages):
            miss = 0
            for r in range(rows):
                for c in range(cols):
                    if top + r < start_row:
                        continue
                    ax, ay = x0 + cw * c, y0 + ch * r
                    sess.click_norm(ax, ay, tag=f"scan_{node}_{top + r}_{c}")
                    time.sleep(0.55)
                    if not flows._market_sell_form_quick():
                        miss += 1
                        if miss == 2 and not _on_sell(sess):
                            log("点空且已离开出售页，重新进入", "warn")
                            _reenter(flows, sess, node)
                            miss = 0
                            continue
                        if miss >= cols:
                            log(f"容器{node} 第{page + 1}屏连续点空，判定离开出售页，停止该容器",
                                "warn")
                            break
                        continue
                    miss = 0
                    title = flows._market_sell_form_title() or ""
                    if title:
                        rec = {"name": title, "container": "主仓库" if node == 0 else f"拓展箱{node}",
                               "node": node, "row": top + r, "col": c,
                               "横排": c + 1, "竖排": top + r + 1}
                        seen.append(rec)
                        if (want or WANT) in title.replace(" ", ""):
                            found.append(rec)
                            log(f"命中 {title} → 容器{node} 竖排{rec['竖排']}/横排{rec['横排']}")
                            _save_partial(found, seen)
                    flows.esc(times=1, wait=0.5)
                    if flows._market_sell_form_quick():
                        # 表单没关掉：再按一次，按完确认没把交易行一起退掉
                        flows.esc(times=1, wait=0.5)
                        if flows._market_sell_form_quick():
                            log("表单关不掉，停止扫描（避免 ESC 把交易行退掉）", "warn")
                            return found, seen
                        if not _on_sell(sess):
                            log("ESC 连按把交易行退掉了，重新进入出售页", "warn")
                            _reenter(flows, sess, node)
            if page + 1 < pages:
                sess.scroll(-rows, at=at)     # 1 notch = 1 行
                time.sleep(0.8)
                top += rows
    return found, seen


def _save_partial(found: list[dict], seen: list[dict]) -> None:
    """边扫边落盘：中途超时/被杀也不丢已盘到的位置。"""
    try:
        OUT.write_text(json.dumps({"at": time.time(), "want": WANT, "found": found,
                                   "seen": seen}, ensure_ascii=False, indent=1),
                       encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def apply_to_list(found: list[dict]) -> dict:
    """把命中项合并进售卖清单（同名去重，位置以本次盘点为准）。"""
    path = ROOT / "data" / "custom_sell_list.json"
    doc = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"entries": []}
    if path.exists():
        bak = path.with_suffix(path.suffix + f".bak_{time.strftime('%Y%m%d_%H%M')}")
        bak.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
        log(f"清单已备份：{bak.name}")
    entries = doc.setdefault("entries", [])
    by_name = {str(e.get("name") or "").strip(): e for e in entries}
    added, updated = [], []
    for f in found:
        e = by_name.get(f["name"])
        patch = {"container": f["container"], "node": f["node"], "row": f["row"],
                 "col": f["col"], "横排": f["横排"], "竖排": f["竖排"],
                 "category": "子弹"}
        if e is None:
            entries.append({"name": f["name"], "qty": 0, "unit_price": 0, "note": "",
                            **patch})
            added.append(f["name"])
        else:
            e.update(patch)
            updated.append(f["name"])
    doc["generated_at"] = time.time()
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"added": added, "updated": updated,
            "entries": [e.get("name") for e in entries]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scan", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--nodes", default="1,2,3", help="要盘的容器节点：0=主仓库，1..9=拓展箱")
    ap.add_argument("--pages", type=int, default=1, help="每个容器往下翻几屏（每屏 8 行）")
    ap.add_argument("--rows", type=int, default=8)
    ap.add_argument("--start-row", type=int, default=0, help="从第几行开始（续扫用）")
    ap.add_argument("--want", default="", help="要找的品名关键词（默认 5.45x39）")
    ap.add_argument("--force", action="store_true", help="循环还在跑也强行扫（不建议）")
    args = ap.parse_args(argv or sys.argv[1:])

    if not args.scan and not args.apply:
        ap.print_help()
        return 1

    # apply 单独用时读上次扫描结果
    if args.apply and not args.scan:
        if not OUT.exists():
            log(f"没有扫描结果：{OUT}（先跑 --scan）", "error")
            return 2
        found = json.loads(OUT.read_text(encoding="utf-8")).get("found") or []
        if not found:
            log("上次扫描没有 5.45x39 命中，清单不动", "warn")
            return 3
        res = apply_to_list(found)
        log(f"清单已更新：新增 {res['added']}｜更新位置 {res['updated']}")
        print(json.dumps(res, ensure_ascii=False))
        return 0

    running, why = loop_running()
    if running and not args.force:
        log(f"常驻循环还在跑（{why}），先停循环再来（_gui_loop_stop.py --go）", "error")
        return 4

    cfg = C.load()
    sess = GameSession(cfg, dry_run=False, log_cb=lambda m, lv="info": log(m, lv))
    if not sess.ensure_window():
        log("游戏窗口不在（先开游戏到大厅）", "error")
        return 5
    flows = GameFlows(sess)
    if not flows._market_ensure("sell"):
        log("没进到交易行「出售」页，导航失败", "error")
        return 6

    nodes = [int(x) for x in str(args.nodes).replace("，", ",").split(",") if x.strip() != ""]
    found, seen = scan(sess, flows, nodes, max(1, args.pages), max(1, args.rows),
                       start_row=max(0, args.start_row), want=args.want)
    OUT.write_text(json.dumps({"at": time.time(), "want": args.want or WANT, "found": found,
                               "seen": seen}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    log(f"扫描完成：命中 {len(found)}，共读到 {len(seen)} 个格子 → {OUT.name}")
    for f in found:
        print(json.dumps(f, ensure_ascii=False))
    if not found:
        log(f"没找到 {WANT}*，可试 --nodes 0,1,2,3,4 或多加 --pages 2 再扫", "warn")
        return 3
    if args.apply:
        res = apply_to_list(found)
        log(f"清单已更新：新增 {res['added']}｜更新位置 {res['updated']}")
        print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
