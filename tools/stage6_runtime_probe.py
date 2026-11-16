#!/usr/bin/env python
"""阶段 6A/6B 只读运行验证探针（不点击、不发送游戏/总线动作命令）。

默认检查：环境/配置/日志/Controller/Perception/UI Network/Supervisor 初始化，
以及真实游戏窗口、截图、OCR、页面状态、ROI 与证据写入。

注意：
* 本工具不启动游戏，不发送任何键鼠/Agent 动作，不改变游戏状态；
* 游戏未运行时，6B 相关项明确记录 BLOCKED，而不是伪造 PASS；
* 截图只写入 docs/audit/stage6_logs/ 作为证据，不上传。
"""
from __future__ import annotations

import argparse
import json
import platform
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT / "src", ROOT / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

OUT = ROOT / "docs" / "audit" / "stage6_logs"
CHECKS: list[dict] = []


def check(level: str, name: str, ok: bool | None, detail: str = "") -> None:
    """level: PASS/FAIL/BLOCKED/NOT TESTED；ok=None 表示 BLOCKED。"""
    if level == "PASS" and not ok:
        level = "FAIL"
    CHECKS.append({"level": level, "name": name, "ok": bool(ok),
                   "detail": str(detail)[:1000]})
    print(f"[{level}] {name}" + (f" :: {detail}" if detail else ""))


def dep_versions() -> dict:
    import importlib
    out = {}
    for mod in ("yaml", "numpy", "cv2", "PIL", "requests", "mss", "pyautogui",
                "pydirectinput", "onnxruntime", "rapidocr_onnxruntime"):
        try:
            m = importlib.import_module(mod)
            out[mod] = getattr(m, "__version__", "") or "loaded"
        except Exception as exc:  # noqa: BLE001
            out[mod] = f"ERROR: {type(exc).__name__}: {exc}"
    return out


def phase_a() -> dict:
    print("== 阶段 6A：启动能力 ==")
    from dfauto import config as config_mod
    from dfauto import winio
    from dfauto.controller.fast import FastAgentController
    from dfauto.logging_setup import setup_logging, get_log_file
    from dfauto.perception import StateGraph, default as perception_default
    from dfauto.supervisor.modes import ModeController
    from dfauto.supervisor.checkpoint import CheckpointStore
    from dfauto.supervisor.models import Run, Task, TaskKind
    from dfauto.supervisor.safety_ledger import SafetyLedger, SafetyLimits
    from dfauto.supervisor.runtime import SupervisorRuntime
    from dfauto.supervisor.adapter import ServiceAdapter  # noqa: F401  (Supervisor 初始化需要)

    env = {
        "python": platform.python_version(),
        "executable": sys.executable,
        "platform": platform.platform(),
        "deps": dep_versions(),
    }
    check("PASS", "Python 运行环境", env["python"] == "3.12.4",
          f"{env['python']} / {env['executable']}")
    check("PASS", "依赖导入", all("ERROR" not in v for v in env["deps"].values()),
          json.dumps(env["deps"], ensure_ascii=False))
    cfg = config_mod.load()
    check("PASS", "配置文件加载", bool(cfg.get("automation")), str(config_mod.CONFIG_FILE))
    check("PASS", "dry_run 安全配置", cfg.get("automation", {}).get("dry_run") is True,
          str(cfg.get("automation", {}).get("dry_run")))
    try:
        log1 = setup_logging()
        log2 = setup_logging()
        check("PASS", "日志初始化（文件，幂等）", log1 == log2 and log1.exists(), str(log1))
        check("PASS", "日志文件可写", get_log_file().exists(), str(get_log_file()))
        import logging
        logging.getLogger("dfauto.stage6").info("stage6 6A probe log check")
    except Exception as exc:  # noqa: BLE001
        check("FAIL", "日志初始化", False, f"{type(exc).__name__}: {exc}")

    # Controller：只构造 + 只读 health（不发送 status/capture 动作）
    try:
        ctrl = FastAgentController()
        health = ctrl.health()
        check("PASS", "Controller 初始化", health.get("backend") == "fast_agent",
              json.dumps(health, ensure_ascii=False, default=str))
        check("PASS" if health.get("agent_alive") else "BLOCKED",
              "Controller Agent 进程健康（只读文件/pid）", bool(health.get("agent_alive")),
              f"agent_alive={health.get('agent_alive')} pid={health.get('agent_pid')} "
              f"state_age_s={health.get('state_age_s')}")
        check("NOT TESTED", "Controller Agent 响应能力", None,
              "阶段 6A 未发送真实总线命令；需 6C/6D 授权后验证")
        check("PASS" if health.get("window_ok") else "BLOCKED",
              "Controller 游戏窗口健康（只读）", bool(health.get("window_ok")),
              f"window={health.get('window')}")
    except Exception as exc:  # noqa: BLE001
        check("FAIL", "Controller 初始化", False, f"{type(exc).__name__}: {exc}")
        health = {}

    # Perception：注册表 + OCR 引擎 + 空白图推理（不截图）
    try:
        t0 = time.time()
        perc = perception_default()
        rois = perc.rois.names()
        templates = perc.templates.names()
        graph = StateGraph()
        import numpy as np
        blank = np.full((96, 384, 3), 255, dtype=np.uint8)
        line_list = perc.ocr(blank, roi="full", use_cache=False)
        elapsed = time.time() - t0
        check("PASS", "Perception 初始化", bool(rois and templates),
              f"rois={len(rois)} templates={len(templates)} nodes={len(graph.nodes)} "
              f"{elapsed:.2f}s")
        check("PASS", "Perception OCR 初始化", isinstance(line_list, list),
              f"blank_ocr_lines={len(line_list)}")
        check("PASS", "UI Network 加载", len(graph.nodes) == 25,
              f"nodes={len(graph.nodes)}")
        raw = json.loads((ROOT / "data" / "ui_network.json").read_text(encoding="utf-8"))
        check("PASS", "UI Network 边数据可读", len(raw.get("edges", {})) > 0,
              f"edges={len(raw.get('edges', {}))}")
        check("PASS" if health.get("window_ok") else "BLOCKED",
              "Perception 真实页面状态识别", bool(health.get("window_ok")),
              "真实状态识别在 6B 执行；当前窗口可用" if health.get("window_ok")
              else "无游戏窗口，无法采集真实帧")
        from dfauto.session import GameSession
        sess = GameSession(cfg, dry_run=True)
        ensured = sess.ensure_window()
        expected = bool(health.get("window_ok"))
        check("PASS" if ensured == expected else "FAIL", "GameSession 初始化",
              sess.dry_run is True and ensured == expected,
              f"dry_run={sess.dry_run} ensure_window={ensured} expected={expected}")
    except Exception as exc:  # noqa: BLE001
        check("FAIL", "Perception 初始化", False, f"{type(exc).__name__}: {exc}")
        traceback.print_exc()

    # Supervisor：只初始化组件，不启动、不执行任何任务
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp = Path(tmp)
            mc = ModeController(tmp / "mode.json")
            store = CheckpointStore(Run(run_id="stage6_probe", dry_run=True),
                                    tmp / "run", fsync=True, lock=False)
            ledger = SafetyLedger(store, SafetyLimits())
            backend = __import__("services_fakes").FakeBuyBackend()
            adapter = ServiceAdapter({"buy": backend}, dry_run=True,
                                     business_allow={"buy": True})
            task = Task(task_id="probe_t1", run_id="stage6_probe", kind=TaskKind.BUY,
                        payload={"name": "x", "qty": 1, "max_unit_price": 1,
                                 "max_total": 1})
            rt = SupervisorRuntime.create(
                adapter=adapter, plan_or_tasks=[task], cfg=cfg,
                store_dir=tmp / "runtime", mode_controller=mc, run_id="stage6_probe")
            status = rt.status()
            check("PASS", "Supervisor 初始化（未启动）",
                  status.dry_run is True and status.mode in ("off", "observe"),
                  json.dumps(status.to_dict(), ensure_ascii=False, default=str))
            check("PASS", "Supervisor 账本初始化",
                  ledger.status()["spent_total"] == 0,
                  json.dumps(ledger.status()["limits"], ensure_ascii=False))
            rt.close()
            store.close()
    except Exception as exc:  # noqa: BLE001
        check("FAIL", "Supervisor 初始化", False, f"{type(exc).__name__}: {exc}")
        traceback.print_exc()

    # 窗口枚举（只读）
    try:
        wins = list(winio.iter_windows())
        titles = [w.title for w in wins]
        check("PASS", "Windows 窗口枚举", isinstance(titles, list),
              f"count={len(titles)}")
        env["window_titles"] = titles
        # 证据目录写入能力（合成图，不是游戏截图）
        try:
            import cv2
            import numpy as np
            OUT.mkdir(parents=True, exist_ok=True)
            probe_img = np.zeros((32, 32, 3), dtype=np.uint8)
            probe_path = OUT / "6a_evidence_write_probe.png"
            cv2.imwrite(str(probe_path), probe_img)
            check("PASS", "证据目录写入", probe_path.exists(), str(probe_path))
        except Exception as exc:  # noqa: BLE001
            check("FAIL", "证据目录写入", False, f"{type(exc).__name__}: {exc}")
    except Exception as exc:  # noqa: BLE001
        check("FAIL", "Windows 窗口枚举", False, f"{type(exc).__name__}: {exc}")
    return env


def phase_b(env: dict) -> None:
    print("== 阶段 6B：真实游戏感知（只读） ==")
    import copy
    import json as _json
    import time as _time

    import cv2
    import numpy as np

    from dfauto import config as config_mod
    from dfauto import winio
    from dfauto.controller.legacy import LegacySessionController
    from dfauto.perception import default as perception_default
    from dfauto.session import GameSession

    OUT.mkdir(parents=True, exist_ok=True)
    # 1) 进程/窗口发现（只读枚举）
    try:
        win = winio.find_game_window()
        candidates = [w for w in winio.iter_windows()
                      if "deltaforceclient" in (w.exe or "").lower()]
    except Exception as exc:  # noqa: BLE001
        check("BLOCKED", "6B 游戏进程/窗口发现", None,
              f"检测异常: {type(exc).__name__}: {exc}")
        return
    info = {
        "candidates": [{"hwnd": hex(w.hwnd), "pid": w.pid, "exe": w.exe,
                        "title": w.title} for w in candidates],
        "window": None,
    }
    if win is None:
        (OUT / "6b_window_info.json").write_text(
            _json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
        for name in ("进程发现", "窗口发现", "截图", "截图完整性", "OCR", "页面状态识别",
                     "ROI", "页面状态稳定性", "证据写入"):
            check("BLOCKED", f"6B {name}", None,
                  "未检测到《三角洲行动》窗口；未启动游戏、未绕过启动机制")
        return
    try:
        rect = win.rect()
        client = win.client_rect()
        size = win.client_size()
        import ctypes as _ctypes
        iconic = bool(_ctypes.windll.user32.IsIconic(win.hwnd))
        info["window"] = {"hwnd": hex(win.hwnd), "pid": win.pid, "exe": win.exe,
                          "title": win.title, "alive": win.is_alive(),
                          "foreground": win.is_foreground(), "minimized": iconic,
                          "rect": rect, "client": client, "client_size": size}
        check("PASS", "6B 进程发现", win.is_alive(),
              f"pid={win.pid} exe={win.exe}")
        check("PASS", "6B 窗口发现", win.is_alive() and size[0] > 0 and size[1] > 0,
              f"hwnd={hex(win.hwnd)} title={win.title!r} client={size}")
        check("PASS", "6B 窗口句柄/客户区", bool(win.hwnd) and size[0] >= 320
              and size[1] >= 180, f"hwnd={hex(win.hwnd)} client_rect={client}")
        check("PASS" if not iconic else "BLOCKED", "6B 窗口未最小化",
              not iconic, f"minimized={iconic} foreground={win.is_foreground()}")
    except Exception as exc:  # noqa: BLE001
        check("FAIL", "6B 窗口信息读取", False, f"{type(exc).__name__}: {exc}")
        (OUT / "6b_window_info.json").write_text(
            _json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
        return

    # 2) 通过现有 Controller（LegacySessionController）截图，禁止置前/输入
    cfg = copy.deepcopy(config_mod.load())
    cfg.setdefault("game", {})["force_foreground"] = False  # 只读：不切换前台
    capture_info = {"controller": "LegacySessionController", "error": ""}
    img = None
    try:
        sess = GameSession(cfg, win=win, dry_run=True)
        ctrl = LegacySessionController(session=sess)
        t0 = _time.time()
        img = ctrl.capture()
        capture_info.update({"elapsed_s": round(_time.time() - t0, 3),
                             "shape": list(img.shape),
                             "dtype": str(img.dtype),
                             "controller_health": ctrl.health()})
        if not isinstance(img, np.ndarray) or img.size == 0:
            raise RuntimeError("Controller.capture() 返回空图像")
        check("PASS", "6B 截图（现有 Controller）", True,
              f"shape={img.shape} elapsed={capture_info['elapsed_s']}s")
    except Exception as exc:  # noqa: BLE001
        capture_info["error"] = f"{type(exc).__name__}: {exc}"
        check("FAIL", "6B 截图（现有 Controller）", False, capture_info["error"])
        img = None

    # 3) 截图完整性/黑屏/空白/句柄校验
    if img is not None:
        try:
            h, w = img.shape[:2]
            gw, gh = size
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            metrics = {
                "shape": [int(h), int(w)], "client_size": [int(gw), int(gh)],
                "size_matches_client": (int(w), int(h)) == (int(gw), int(gh)),
                "mean": round(float(gray.mean()), 2),
                "std": round(float(gray.std()), 2),
                "min": int(gray.min()), "max": int(gray.max()),
                "black_ratio": round(float((gray < 10).mean()), 4),
                "white_ratio": round(float((gray > 245).mean()), 4),
                "unique_gray": int(len(np.unique(gray))),
                "all_black": bool(gray.max() < 10),
                "all_white": bool(gray.min() > 245),
                "foreground_at_capture": bool(win.is_foreground()),
                "window_alive_after_capture": bool(win.is_alive()),
            }
            capture_info["metrics"] = metrics
            check("PASS" if metrics["size_matches_client"] else "FAIL",
                  "6B 截图尺寸完整", metrics["size_matches_client"],
                  f"image={metrics['shape']} client={metrics['client_size']}")
            check("PASS" if not (metrics["all_black"] or metrics["all_white"])
                  else "FAIL", "6B 截图非黑屏/非空白",
                  not (metrics["all_black"] or metrics["all_white"]),
                  f"mean={metrics['mean']} std={metrics['std']} "
                  f"unique_gray={metrics['unique_gray']}")
            check("PASS" if metrics["std"] > 3 and metrics["unique_gray"] > 16
                  else "FAIL", "6B 截图内容有效", metrics["std"] > 3
                  and metrics["unique_gray"] > 16,
                  f"black_ratio={metrics['black_ratio']} "
                  f"unique_gray={metrics['unique_gray']}")
            stamp = _time.strftime("%Y%m%d_%H%M%S")
            shot = OUT / f"6b_game_{stamp}.png"
            cv2.imwrite(str(shot), img)
            import hashlib
            sha = hashlib.sha256(Path(shot).read_bytes()).hexdigest().upper()
            check("PASS" if shot.exists() and shot.stat().st_size > 1000 else "FAIL",
                  "6B 截图证据写入", shot.exists() and shot.stat().st_size > 1000,
                  f"{shot} sha256={sha} bytes={shot.stat().st_size if shot.exists() else 0}")
            capture_info["evidence"] = {"screenshot": str(shot), "sha256": sha}
        except Exception as exc:  # noqa: BLE001
            check("FAIL", "6B 截图完整性", False, f"{type(exc).__name__}: {exc}")
    else:
        metrics = {}

    # 4) OCR / ROI / 页面识别 / 稳定性
    if img is not None:
        try:
            p = perception_default()
            t0 = _time.time()
            lines = p.ocr(img, roi="full", use_cache=False)
            ocr_s = _time.time() - t0
            texts = [ln.text for ln in lines]
            state = p.state(lines=lines)
            state_dict = {"key": state.key, "score": state.score,
                          "confidence": state.confidence,
                          "evidence": list(state.evidence), "source": state.source}
            check("PASS" if texts else "FAIL", "6B OCR", bool(texts),
                  f"lines={len(lines)} elapsed={ocr_s:.2f}s texts={texts[:8]}")
            check("PASS" if state.key else "FAIL", "6B 页面状态识别", bool(state.key),
                  f"key={state.key} score={state.score} evidence={state.evidence}")
            # ROI：calibrated ROI 裁剪 + 对当前页顶部 header 做一次真实 ROI OCR
            calibrated = []
            uncalibrated = []
            crop_errors = []
            for name in p.rois.names():
                try:
                    p.rois.get(name)  # 未校准会抛错，符合安全设计
                    crop, _norm, _off = p.crop(img, name)
                    if crop.size == 0:
                        crop_errors.append(name)
                    calibrated.append(name)
                except Exception as exc:  # noqa: BLE001
                    if "未校准" in str(exc):
                        uncalibrated.append(name)
                    else:
                        crop_errors.append(f"{name}:{type(exc).__name__}:{exc}")
            roi_name = "sell.header" if "sell.header" in calibrated else (
                calibrated[0] if calibrated else None)
            roi_lines = p.ocr(img, roi=roi_name, use_cache=False) if roi_name else []
            roi_texts = [ln.text for ln in roi_lines]
            check("PASS" if calibrated and not crop_errors else "FAIL", "6B ROI",
                  bool(calibrated) and not crop_errors,
                  f"calibrated={len(calibrated)} uncalibrated={len(uncalibrated)} "
                  f"crop_errors={crop_errors}")
            check("PASS" if roi_name else "BLOCKED", "6B ROI OCR", bool(roi_name),
                  f"roi={roi_name} lines={len(roi_lines)} texts={roi_texts[:8]}")
            # 稳定性：重新截 3 帧（只读），分别 OCR/state
            keys = []
            for _ in range(3):
                frame = ctrl.capture()
                l2 = p.ocr(frame, roi="full", use_cache=False)
                keys.append(p.state(lines=l2).key)
                _time.sleep(0.4)
            check("PASS" if len(set(keys)) == 1 and keys[0] else "FAIL",
                  "6B 页面状态稳定性", len(set(keys)) == 1 and bool(keys[0]),
                  f"keys={keys}")
            stamp = capture_info.get("evidence", {}).get("screenshot", "")
            base = Path(stamp).with_suffix("") if stamp else OUT / "6b_game_evidence"
            txt_path = Path(str(base) + ".txt")
            json_path = OUT / "6b_ocr_result.json"
            txt_path.write_text("\n".join(texts), encoding="utf-8")
            result = {"window": info, "capture": capture_info,
                      "ocr": {"lines": len(lines), "elapsed_s": round(ocr_s, 2),
                              "texts": texts},
                      "state": state_dict,
                      "roi": {"calibrated": calibrated, "uncalibrated": uncalibrated,
                              "roi_used": roi_name, "roi_texts": roi_texts},
                      "stability_keys": keys,
                      "safety": {"clicks": 0, "keys": 0, "wheel": 0,
                                 "navigation": 0, "game_asset_actions": 0}}
            json_path.write_text(_json.dumps(result, ensure_ascii=False, indent=2),
                                 encoding="utf-8")
            (OUT / "6b_window_info.json").write_text(
                _json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
            check("PASS", "6B OCR/识别证据写入",
                  txt_path.exists() and json_path.exists(),
                  f"{txt_path} / {json_path}")
        except Exception as exc:  # noqa: BLE001
            check("FAIL", "6B OCR/ROI/页面识别", False,
                  f"{type(exc).__name__}: {exc}")
            traceback.print_exc()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--print-json", action="store_true")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    started = time.time()
    result = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "checks": CHECKS,
              "environment": {}, "safety": {"game_started": False,
                                            "input_sent": False,
                                            "bus_command_sent": False,
                                            "real_trade": False}}
    try:
        result["environment"] = phase_a()
        phase_b(result["environment"])
    except Exception as exc:  # noqa: BLE001
        check("FAIL", "探针未处理异常", False, f"{type(exc).__name__}: {exc}")
        traceback.print_exc()
    result["checks"] = CHECKS
    result["duration_s"] = round(time.time() - started, 2)
    result["summary"] = {lv: sum(1 for c in CHECKS if c["level"] == lv)
                         for lv in ("PASS", "FAIL", "BLOCKED", "NOT TESTED")}
    (OUT / "runtime_probe_result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n阶段6A/6B 只读探针:", json.dumps(result["summary"], ensure_ascii=False))
    print("证据:", OUT / "runtime_probe_result.json")
    if args.print_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["summary"]["FAIL"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
