"""界面样本录制器：只截图，不发任何键鼠输入.

用途：赛季更新/界面改版后，人工在游戏里把各个界面点一遍，本工具自动把"画面有变化"的帧
连同 OCR 文本、界面分类一起存下来，便于校准 anchors.py / ui_map.py 的关键词与坐标。

用法:
    python tools/record_screens.py               # 录制到 data/calibration，Ctrl+C 结束
    python tools/record_screens.py --seconds 120 # 录 120 秒
    python tools/record_screens.py --out data/calibration_s12

产出:
    <out>/NNN_<screen>.png      截图
    <out>/NNN_<screen>.txt      OCR 文本（含归一化坐标，可直接用于校准）
    <out>/index.json            索引（时间、界面、命中关键词、尺寸）
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import cv2  # noqa: E402

from dfauto import config as cfg_mod  # noqa: E402
from dfauto import vision, winio  # noqa: E402
from dfauto.ocr import Ocr  # noqa: E402
from dfauto.session import GameSession  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path(__file__).resolve().parents[1] / "data" / "calibration"))
    ap.add_argument("--seconds", type=float, default=0, help="0=一直录到 Ctrl+C")
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--min-diff", type=float, default=0.015, help="画面变化比例超过该值才记录")
    args = ap.parse_args()

    cfg = cfg_mod.load()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    s = GameSession(cfg, dry_run=True)
    if not s.ensure_window():
        print("未找到游戏窗口《三角洲行动》，请先打开游戏")
        return
    print(f"录制中：{out}  （Ctrl+C 结束）")
    ocr = Ocr()
    last = None
    idx = []
    t_end = time.time() + args.seconds if args.seconds else float("inf")
    i = 0
    try:
        while time.time() < t_end:
            if s.win is None or not s.win.is_alive():
                print("游戏窗口已关闭")
                break
            frame = winio.capture_window_np(s.win)
            if last is not None and vision.frame_diff(last, frame) < args.min_diff:
                time.sleep(args.interval)
                continue
            last = frame
            i += 1
            lines = ocr.read(frame)
            texts = [ln.text for ln in lines]
            screen, score = "unknown", 0.0
            try:
                from dfauto import ui_map
                screen, score = ui_map.classify(texts)
            except Exception:  # noqa: BLE001
                pass
            h, w = frame.shape[:2]
            stem = f"{i:03d}_{screen}"
            cv2.imwrite(str(out / f"{stem}.png"), frame)
            with open(out / f"{stem}.txt", "w", encoding="utf-8") as f:
                f.write(f"# screen={screen} score={score:.1f} size={w}x{h} ts={time.strftime('%H:%M:%S')}\n")
                for ln in lines:
                    f.write(f"{ln.box[0]:6.1f},{ln.box[1]:6.1f},{ln.box[2]:6.1f},{ln.box[3]:6.1f} "
                            f"{ln.score:.2f} {ln.text}\n")
            idx.append({"file": f"{stem}.png", "screen": screen, "score": score,
                        "ts": time.time(), "size": [w, h]})
            print(f"[{i:03d}] {screen:14s} score={score:4.1f} lines={len(lines):3d}  {stem}")
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\n已停止")
    with open(out / "index.json", "w", encoding="utf-8") as f:
        json.dump(idx, f, ensure_ascii=False, indent=1)
    print(f"共记录 {len(idx)} 个界面样本 -> {out}")


if __name__ == "__main__":
    main()
