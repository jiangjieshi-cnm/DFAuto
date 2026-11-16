"""Independent, read-only Tk Debug Console for DFAuto.

Run:
    python -m dfauto.debug_console
    python -m dfauto.debug_console --once          # no GUI; print JSON

Safety: this window only observes. It has no manufacturing/buy/sell/claim/upgrade
buttons and never calls GameSession.click/key/wheel. The optional "template scan"
is a read-only matchTemplate call. Manual ROI edits are in-memory and can be saved
to data/debug_rois.json; data/rois.json is never rewritten.
"""
from __future__ import annotations

import argparse
import json
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any

from dfauto import config as config_mod
from dfauto.debug_console.capture import DebugCapture
from dfauto.debug_console.model import DebugSnapshot

# Palette deliberately independent from the main GUI.
BG = "#15181d"
PANEL = "#1e232b"
PANEL2 = "#262d37"
FG = "#d9dee7"
MUTED = "#8b95a4"
ACCENT = "#3f9cff"
OK = "#58d68d"
WARN = "#f5c542"
ERR = "#ff6b6b"
ROI_CAL = "#f5c542"
ROI_UNCAL = "#ff6b6b"
OCR_BOX = "#58d68d"
TPL_BOX = "#c77dff"


class DebugConsole(tk.Tk):
    def __init__(self, cfg: dict[str, Any] | None = None,
                 capture: DebugCapture | None = None) -> None:
        super().__init__()
        self.cfg = cfg or config_mod.load()
        self.capture = capture or DebugCapture(self.cfg)
        self.snapshot: DebugSnapshot | None = None
        self._q: queue.Queue[tuple[Any, ...]] = queue.Queue()
        self._busy = False
        self._live = False
        self._paused = False
        self._after_id: str | None = None
        self._selected_roi = ""
        self._draft_rois: dict[str, tuple[float, float, float, float]] = {}
        self._image_ref: Any = None
        self._disp_scale = 1.0
        self._resize_job: str | None = None
        self._closing = False

        self.title("DFAuto Debug Console · 只读")
        self.geometry("1360x860")
        self.minsize(1080, 700)
        self.configure(bg=BG)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self._build()
        self.canvas.bind("<Configure>", self._on_canvas_resize)
        self.after(80, self._drain)
        self._log("Debug Console 就绪：只读截图/OCR/ROI/状态；无业务按钮。")
        self._log("点击「截图 + 识别」开始；实时模式默认关闭。")

    # ================================================================ UI
    def _build(self) -> None:
        top = tk.Frame(self, bg=PANEL, padx=8, pady=6)
        top.pack(fill="x", side="top")
        self.btn_capture = self._button(top, "截图 + 识别", self.on_capture)
        self.btn_live = self._button(top, "实时：关", self.on_live)
        self.btn_pause = self._button(top, "暂停", self.on_pause)
        self.btn_template = self._button(top, "模板扫描", self.on_template_scan)
        self.btn_save = self._button(top, "保存证据", self.on_save)
        self.btn_clear = self._button(top, "清空日志", self.on_clear_log)
        self.show_rois = tk.BooleanVar(value=False)
        self.show_ocr = tk.BooleanVar(value=True)
        tk.Checkbutton(top, text="显示全部 ROI", variable=self.show_rois,
                       command=self._redraw_overlays, bg=PANEL, fg=FG,
                       selectcolor=PANEL2, activebackground=PANEL).pack(side="left", padx=8)
        tk.Checkbutton(top, text="显示 OCR 框", variable=self.show_ocr,
                       command=self._redraw_overlays, bg=PANEL, fg=FG,
                       selectcolor=PANEL2, activebackground=PANEL).pack(side="left", padx=4)
        tk.Label(top, text="间隔(s)", bg=PANEL, fg=MUTED).pack(side="right", padx=(4, 0))
        self.interval_var = tk.StringVar(value="1.0")
        tk.Spinbox(top, from_=0.5, to=10.0, increment=0.5, width=5,
                   textvariable=self.interval_var, bg=PANEL2, fg=FG,
                   insertbackground=FG).pack(side="right")

        main = ttk.Panedwindow(self, orient="horizontal")
        main.pack(fill="both", expand=True, padx=8, pady=(0, 6))

        left = tk.Frame(main, bg=BG)
        self.canvas = tk.Canvas(left, bg="#0d0f12", highlightthickness=1,
                                highlightbackground=PANEL2)
        self.canvas.pack(fill="both", expand=True)
        main.add(left, weight=3)

        right = ttk.Notebook(main)
        main.add(right, weight=2)

        # state
        st = tk.Frame(right, bg=PANEL)
        self.state_text = self._text(st, height=16)
        self.state_text.pack(fill="both", expand=True, padx=4, pady=4)
        right.add(st, text="状态")

        # OCR
        oc = tk.Frame(right, bg=PANEL)
        self.ocr_tree = ttk.Treeview(oc, columns=("text", "score", "x", "y"),
                                     show="headings", height=18)
        for col, label, w in (("text", "文本", 300), ("score", "置信", 60),
                              ("x", "x", 60), ("y", "y", 60)):
            self.ocr_tree.heading(col, text=label)
            self.ocr_tree.column(col, width=w, anchor="w")
        self.ocr_tree.pack(fill="both", expand=True, padx=4, pady=4)
        right.add(oc, text="OCR")

        # UNKNOWN
        un = tk.Frame(right, bg=PANEL)
        self.unknown_text = self._text(un, height=16)
        self.unknown_text.pack(fill="both", expand=True, padx=4, pady=4)
        right.add(un, text="UNKNOWN")

        # ROI
        ro = tk.Frame(right, bg=PANEL)
        self.roi_tree = ttk.Treeview(ro, columns=("name", "cal", "box"),
                                     show="headings", height=12)
        for col, label, w in (("name", "ROI", 260), ("cal", "校准", 55),
                              ("box", "归一化框", 220)):
            self.roi_tree.heading(col, text=label)
            self.roi_tree.column(col, width=w, anchor="w")
        self.roi_tree.pack(fill="both", expand=True, padx=4, pady=(4, 0))
        self.roi_tree.bind("<<TreeviewSelect>>", self._on_select_roi)

        edit = tk.Frame(ro, bg=PANEL, pady=4)
        edit.pack(fill="x", padx=4)
        self.roi_vars = [tk.StringVar() for _ in range(4)]
        for i, label in enumerate(("x0", "y0", "x1", "y1")):
            tk.Label(edit, text=label, bg=PANEL, fg=MUTED).pack(side="left")
            tk.Entry(edit, textvariable=self.roi_vars[i], width=7, bg=PANEL2, fg=FG,
                     insertbackground=FG).pack(side="left", padx=(2, 8))
        self._small_button(edit, "应用(内存)", self.on_apply_roi)
        self._small_button(edit, "恢复注册表", self.on_reset_roi)
        self._small_button(edit, "保存调试ROI", self.on_save_debug_roi)
        right.add(ro, text="ROI")

        # templates
        tp = tk.Frame(right, bg=PANEL)
        bar = tk.Frame(tp, bg=PANEL, pady=4)
        bar.pack(fill="x", padx=4)
        tk.Label(bar, text="语义", bg=PANEL, fg=MUTED).pack(side="left")
        self.template_var = tk.StringVar(value="craft")
        ttk.Combobox(bar, textvariable=self.template_var, width=14,
                     values=("craft", "replenish", "abort", "continue",
                             "mode_fenghuo", "specops_tab")).pack(side="left", padx=4)
        self._small_button(bar, "匹配当前帧", self.on_template_scan)
        self.template_tree = ttk.Treeview(tp, columns=("sem", "template", "score", "center"),
                                          show="headings", height=18)
        for col, label, w in (("sem", "语义", 100), ("template", "模板", 180),
                              ("score", "分数", 70), ("center", "中心", 140)):
            self.template_tree.heading(col, text=label)
            self.template_tree.column(col, width=w, anchor="w")
        self.template_tree.pack(fill="both", expand=True, padx=4, pady=4)
        right.add(tp, text="模板")

        # log
        logf = tk.Frame(self, bg=PANEL)
        logf.pack(fill="x", side="bottom", padx=8, pady=(0, 8))
        self.log_text = self._text(logf, height=7)
        self.log_text.pack(fill="both", expand=True)

        self.status = tk.Label(self, text="只读 · 等待截图", anchor="w", bg=BG,
                               fg=MUTED, padx=8)
        self.status.pack(fill="x", side="bottom")

    def _button(self, parent: tk.Widget, text: str, cmd) -> tk.Button:
        b = tk.Button(parent, text=text, command=cmd, bg=PANEL2, fg=FG,
                      activebackground=ACCENT, relief="flat", bd=0,
                      padx=10, pady=3)
        b.pack(side="left", padx=4)
        return b

    def _small_button(self, parent: tk.Widget, text: str, cmd) -> tk.Button:
        b = tk.Button(parent, text=text, command=cmd, bg=PANEL2, fg=FG,
                      activebackground=ACCENT, relief="flat", bd=0, padx=6, pady=2)
        b.pack(side="left", padx=4)
        return b

    def _text(self, parent: tk.Widget, height: int = 8) -> tk.Text:
        t = tk.Text(parent, height=height, bg="#0f1216", fg=FG, insertbackground=FG,
                    relief="flat", wrap="word", padx=6, pady=4)
        t.configure(state="disabled")
        return t

    # ================================================================ capture
    def on_capture(self) -> None:
        self._request_capture(manual=True)

    def _request_capture(self, *, manual: bool = False) -> None:
        if self._busy:
            return
        self._busy = True
        self.btn_capture.configure(state="disabled", text="识别中…")
        self.status.configure(text="正在截图/OCR/识别…", fg=WARN)
        if manual:
            self._log("开始单次截图 + OCR + 状态识别（只读）。")

        def work() -> None:
            try:
                snap = self.capture.capture_once()
                self._q.put(("snap", snap))
            except Exception as exc:  # noqa: BLE001
                self._q.put(("err", f"{type(exc).__name__}: {exc}"))

        threading.Thread(target=work, name="dfauto-debug-capture", daemon=True).start()

    def _drain(self) -> None:
        if self._closing:
            return
        try:
            while True:
                item = self._q.get_nowait()
                if item[0] == "snap":
                    self._on_snapshot(item[1])
                elif item[0] == "err":
                    self._busy = False
                    self.btn_capture.configure(state="normal", text="截图 + 识别")
                    self.status.configure(text="失败", fg=ERR)
                    self._log(f"截图/识别失败：{item[1]}")
                    if self._live and not self._paused:
                        self._schedule_live()
                elif item[0] == "tpl":
                    self._on_templates(item[1])
        except queue.Empty:
            pass
        self.after(80, self._drain)

    def _on_snapshot(self, snap: DebugSnapshot) -> None:
        self._busy = False
        self.snapshot = snap
        self.btn_capture.configure(state="normal", text="截图 + 识别")
        self.status.configure(
            text=f"state={snap.state_name} confidence={snap.confidence:.2f} · "
                 f"OCR {len(snap.lines)} 行 · {snap.shape[0]}x{snap.shape[1]}",
            fg=OK)
        self._render_snapshot()
        self._log(f"[{snap.frame_id}] state={snap.state_name} "
                  f"conf={snap.confidence:.2f} OCR={len(snap.lines)} "
                  f"capture={snap.capture_ms:.0f}ms ocr={snap.ocr_ms:.0f}ms "
                  f"state={snap.state_ms:.0f}ms source={getattr(snap.state, 'recognition_source', '')}")
        if snap.unknown_reasons:
            self._log("  UNKNOWN: " + "; ".join(snap.unknown_reasons))
        if self._live and not self._paused:
            self._schedule_live()

    # ================================================================ render
    def _on_canvas_resize(self, _event=None) -> None:
        if self._resize_job is not None:
            try:
                self.after_cancel(self._resize_job)
            except Exception:  # noqa: BLE001
                pass
        self._resize_job = self.after(120, self._redraw_canvas)

    def _redraw_canvas(self) -> None:
        self._resize_job = None
        self._draw_canvas()

    def _render_snapshot(self) -> None:
        snap = self.snapshot
        if snap is None:
            return
        self.state_text.configure(state="normal")
        self.state_text.delete("1.0", "end")
        text = {
            "state": snap.state_name,
            "confidence": snap.confidence,
            "evidence": list(getattr(snap.state, "evidence", ()) or ()),
            "recognition_source": list(getattr(snap.state, "recognition_source", ()) or ()),
            "warnings": snap.warnings,
            "unknown_reasons": snap.unknown_reasons,
            "facility": snap.facility.as_dict() if snap.facility is not None else None,
            "metrics": {"capture_ms": round(snap.capture_ms, 1),
                        "ocr_ms": round(snap.ocr_ms, 1),
                        "state_ms": round(snap.state_ms, 1)},
        }
        self.state_text.insert("1.0", json.dumps(text, ensure_ascii=False, indent=2))
        self.state_text.configure(state="disabled")

        self.ocr_tree.delete(*self.ocr_tree.get_children())
        for i, row in enumerate(snap.ocr_rows()):
            self.ocr_tree.insert("", "end", values=(row["text"], f"{row['score']:.2f}",
                                                    f"{row['center_norm'][0]:.3f}",
                                                    f"{row['center_norm'][1]:.3f}"))

        self.unknown_text.configure(state="normal")
        self.unknown_text.delete("1.0", "end")
        lines = []
        if snap.unknown_reasons:
            lines += ["UNKNOWN:", *[f"  - {x}" for x in snap.unknown_reasons]]
        if snap.warnings:
            lines += ["WARNINGS:", *[f"  - {x}" for x in snap.warnings]]
        if snap.facility is not None:
            lines.append("FACILITY UNKNOWN FIELDS:")
            lines += [f"  - {x}" for x in (snap.facility.unknown_fields or [])]
            lines.append("产品名：UNKNOWN（图标名称识别 NOT_IMPLEMENTED，不猜测）")
        if not lines:
            lines = ["无 UNKNOWN / Warnings。"]
        self.unknown_text.insert("1.0", "\n".join(lines))
        self.unknown_text.configure(state="disabled")

        self.roi_tree.delete(*self.roi_tree.get_children())
        for r in snap.rois:
            self.roi_tree.insert("", "end", iid=r.name,
                                 values=(r.name, "是" if r.calibrated else "否",
                                         "[" + ", ".join(f"{x:.3f}" for x in r.box) + "]"))
        if snap.rois and not self._selected_roi:
            self._selected_roi = next((r.name for r in snap.rois if r.calibrated),
                                      snap.rois[0].name)
            self._load_roi_entries()

        self._render_templates(snap)
        self._draw_canvas()

    def _render_templates(self, snap: DebugSnapshot) -> None:
        self.template_tree.delete(*self.template_tree.get_children())
        for t in snap.template_hits:
            self.template_tree.insert("", "end", values=(
                t.semantic, t.template, f"{t.score:.3f}",
                f"{t.center[0]:.1f},{t.center[1]:.1f}"))

    def _draw_canvas(self) -> None:
        self.canvas.delete("all")
        snap = self.snapshot
        if snap is None or snap.image is None:
            return
        h, w = snap.image.shape[:2]
        maxw = max(320, self.canvas.winfo_width() - 4)
        maxh = max(240, self.canvas.winfo_height() - 4)
        self._disp_scale = min(maxw / w, maxh / h, 1.0)
        dw, dh = max(1, int(w * self._disp_scale)), max(1, int(h * self._disp_scale))
        try:
            from PIL import Image, ImageTk
            import cv2

            rgb = cv2.cvtColor(snap.image, cv2.COLOR_BGR2RGB)
            pil = Image.fromarray(rgb).resize((dw, dh), Image.Resampling.LANCZOS)
            self._image_ref = ImageTk.PhotoImage(pil)
            self.canvas.create_image(0, 0, anchor="nw", image=self._image_ref)
        except Exception as exc:  # noqa: BLE001
            self.canvas.create_text(10, 10, anchor="nw", fill=ERR,
                                    text=f"图像显示失败：{exc}")
            return
        self._redraw_overlays()

    def _redraw_overlays(self) -> None:
        self.canvas.delete("overlay")
        snap = self.snapshot
        if snap is None:
            return
        s = self._disp_scale
        if self.show_ocr.get():
            for ln in snap.lines:
                x0, y0, x1, y1 = (float(v) for v in ln.box)
                self.canvas.create_rectangle(x0 * s, y0 * s, x1 * s, y1 * s,
                                             outline=OCR_BOX, width=1, tags="overlay")
        if self.show_rois.get():
            for r in snap.rois:
                self._draw_roi(r.name, r.box, ROI_CAL if r.calibrated else ROI_UNCAL,
                               width=1)
        if self._selected_roi:
            box = self._current_roi_box(self._selected_roi)
            if box is not None:
                self._draw_roi(self._selected_roi, box, ACCENT, width=2)
        for t in snap.template_hits:
            x0, y0, x1, y1 = t.box
            self.canvas.create_rectangle(x0 * s, y0 * s, x1 * s, y1 * s,
                                         outline=TPL_BOX, width=2, tags="overlay")
            self.canvas.create_text(x0 * s + 2, y0 * s + 2, anchor="nw", fill=TPL_BOX,
                                    text=f"{t.semantic} {t.score:.2f}", tags="overlay")

    def _draw_roi(self, name: str, box, color: str, width: int = 1) -> None:
        snap = self.snapshot
        if snap is None:
            return
        h, w = snap.image.shape[:2]
        s = self._disp_scale
        x0, y0, x1, y1 = box
        self.canvas.create_rectangle(x0 * w * s, y0 * h * s, x1 * w * s, y1 * h * s,
                                     outline=color, width=width, tags="overlay")
        self.canvas.create_text(x0 * w * s + 2, y0 * h * s + 2, anchor="nw",
                                fill=color, text=name, tags="overlay")

    # ================================================================ live
    def on_live(self) -> None:
        self._live = not self._live
        self._paused = False
        self.btn_live.configure(text="实时：开" if self._live else "实时：关")
        self.btn_pause.configure(text="暂停")
        if self._live:
            self._log("实时刷新开启。")
            self._request_capture()
        else:
            self._cancel_after()
            self._log("实时刷新关闭。")

    def _schedule_live(self) -> None:
        self._cancel_after()
        if not self._live or self._paused or self._closing:
            return
        try:
            interval = max(0.5, float(self.interval_var.get()))
        except ValueError:
            interval = 1.0
        self._after_id = self.after(int(interval * 1000), self._live_tick)

    def _live_tick(self) -> None:
        self._after_id = None
        if not self._live or self._paused or self._closing:
            return
        if not self._busy:
            self._request_capture()

    def _cancel_after(self) -> None:
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except Exception:  # noqa: BLE001
                pass
            self._after_id = None

    def on_pause(self) -> None:
        if not self._live:
            self._log("当前不是实时模式；单次截图仍可用。")
            return
        self._paused = not self._paused
        self.btn_pause.configure(text="继续" if self._paused else "暂停")
        if self._paused:
            self._cancel_after()
            self._log("实时刷新已暂停（不影响截图/OCR 单次）。")
        else:
            self._log("实时刷新继续。")
            self._request_capture()

    # ================================================================ templates / save / logs
    def on_template_scan(self) -> None:
        snap = self.snapshot
        if snap is None or snap.image is None:
            self._log("请先截图/识别，再进行模板扫描。")
            return
        semantic = self.template_var.get().strip() or "craft"
        self._log(f"模板扫描（只读）：{semantic}")

        def work() -> None:
            self._q.put(("tpl", self.capture.scan_templates(snap.image, semantic)))

        threading.Thread(target=work, name="dfauto-debug-template", daemon=True).start()

    def _on_templates(self, hits) -> None:
        if self.snapshot is not None:
            self.snapshot.template_hits = list(hits)
            self._render_templates(self.snapshot)
            self._redraw_overlays()
        self._log(f"模板命中：{len(hits)} 个")

    def on_save(self) -> None:
        if self.snapshot is None:
            self._log("没有可保存的快照。")
            return
        try:
            out = config_mod.SHOTS / "debug_console"
            png, js = self.snapshot.save(out)
            self._log(f"证据已保存：{png}")
            self._log(f"快照 JSON：{js}")
        except Exception as exc:  # noqa: BLE001
            self._log(f"保存失败：{exc}")

    def on_clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _log(self, msg: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{time.strftime('%H:%M:%S')}] {msg}\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    # ================================================================ ROI editing
    def _load_roi_entries(self) -> None:
        box = self._current_roi_box(self._selected_roi)
        if box is None:
            return
        for var, value in zip(self.roi_vars, box):
            var.set(f"{value:.4f}")

    def _on_select_roi(self, _event=None) -> None:
        sel = self.roi_tree.selection()
        if sel:
            self._selected_roi = str(sel[0])
            self._load_roi_entries()
            self._redraw_overlays()

    def _current_roi_box(self, name: str):
        if not name:
            return None
        if name in self._draft_rois:
            return self._draft_rois[name]
        if self.snapshot is not None:
            for r in self.snapshot.rois:
                if r.name == name:
                    return r.box
        return None

    def on_apply_roi(self) -> None:
        if not self._selected_roi:
            self._log("请先在 ROI 列表选择一个 ROI。")
            return
        try:
            vals = tuple(float(v.get()) for v in self.roi_vars)
        except ValueError:
            self._log("ROI 坐标必须是数字；未修改。")
            return
        x0, y0, x1, y1 = vals
        if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
            self._log("ROI 非法：必须满足 0<=x0<x1<=1 且 0<=y0<y1<=1；未修改。")
            return
        self._draft_rois[self._selected_roi] = (x0, y0, x1, y1)
        self._log(f"ROI 内存已调整：{self._selected_roi} -> {vals}")
        self._redraw_overlays()

    def on_reset_roi(self) -> None:
        self._draft_rois.pop(self._selected_roi, None)
        self._load_roi_entries()
        self._redraw_overlays()
        self._log(f"ROI 已恢复注册表值（内存）：{self._selected_roi}")

    def on_save_debug_roi(self) -> None:
        if not self._draft_rois:
            self._log("没有手动调整的 ROI 可保存。")
            return
        path = config_mod.DATA / "debug_rois.json"
        if path.name == "rois.json":
            self._log("拒绝写入生产 rois.json。")
            return
        path.write_text(json.dumps(
            {"version": 1, "note": "Debug Console manual ROI (memory draft); production rois.json untouched",
             "rois": {k: list(v) for k, v in sorted(self._draft_rois.items())}},
            ensure_ascii=False, indent=2), encoding="utf-8")
        self._log(f"调试 ROI 已保存（独立文件）：{path}")

    # ================================================================ lifecycle
    def on_close(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._live = False
        self._cancel_after()
        try:
            self.destroy()
        except Exception:  # noqa: BLE001
            pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="DFAuto Debug Console (read-only)")
    ap.add_argument("--config", default=None, help="config.yaml path")
    ap.add_argument("--once", action="store_true", help="capture once and print JSON; no GUI")
    ap.add_argument("--interval", type=float, default=1.0, help="live interval seconds")
    ns = ap.parse_args(argv)
    cfg = config_mod.load(ns.config)
    try:
        capture = DebugCapture(cfg)
        if ns.once:
            snap = capture.capture_once()
            print(json.dumps(snap.to_dict(), ensure_ascii=False, indent=2))
            return 0
        app = DebugConsole(cfg, capture)
        app.interval_var.set(str(max(0.5, ns.interval)))
        app.mainloop()
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"[x] Debug Console 失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
