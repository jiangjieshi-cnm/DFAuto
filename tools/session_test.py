"""流程自检: 真实游戏窗口上跑 截图 -> OCR -> 界面识别 -> 文本定位（干跑，不点击）.

用法: python tools/session_test.py
"""
import sys

sys.path.insert(0, r"D:\DELL\Documents\DFAuto\src")

from dfauto import config as cfg_mod  # noqa: E402
from dfauto.session import GameSession  # noqa: E402


def main() -> None:
    cfg = cfg_mod.load()
    cfg["automation"]["dry_run"] = True
    s = GameSession(cfg, dry_run=True, log_cb=lambda m, lv="info": print(f"[{lv}] {m}"))
    print("window:", s.win)
    print("admin:", s.is_admin())
    lines = s.read(force=True)
    fr = s._frame
    print("frame:", fr.size, "lines:", len(lines), "screen:", fr.screen, "score:", fr.screen_score)
    print("--- 全部文本 ---")
    for ln in lines:
        print(f"  {ln.box[0]:6.1f},{ln.box[1]:6.1f}  {ln.score:.2f}  {ln.text}")
    print("--- 界面 ---", s.screen_name())
    for name in ["高级燃料", "燃油", "中级子弹生产零件", "一键补齐"]:
        hit = s.ocr.one(lines, name)
        print(f"find {name}: {hit.text if hit else None} @ {hit.box if hit else None}")
    print("price_near(高级燃料):", s.price_near("高级燃料"))
    print("timer_near(高级燃料):", s.timer_near("高级燃料"))
    s.screenshot("session_test")


if __name__ == "__main__":
    main()
