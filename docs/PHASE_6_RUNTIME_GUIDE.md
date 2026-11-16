# 阶段 6 运行时指南（6A–6I）

## 1. 当前状态

- 6A 启动能力：**PASS**
- 6B 真实游戏感知：**PASS（用户手动启动游戏后只读实测）**
- 6C：真实点击/弹窗/ESC/TAB 已审计并恢复；管理员输入生效
- 6D：**PASS**（1 次低风险点击 `特勤处`，lobby→部门页；0 资产/0 对局）
- 6E：**PASS（受控范围）**（连续 10 帧只读稳定；超时/重试/异常恢复 NOT TESTED）
- 6F：**PASS**（2 次点击进入 3D 特勤处；进入后 10/10 帧只读稳定；0 资产/0 对局）
- 6G：**技术中心首次只读导航 PASS**（2 点击/2 ESC；标题 ROI=技术中心；3 帧稳定；最终 lobby；0 资产/0 对局/0 home/0 重试）；制药台/防具台未进入
- 6I：**制药台/防具台 REAL_GAME_PASS**（标题 ROI + 3 帧稳定；各 1 次 ESC；0 资产/0 对局/0 home/0 重试）；网络 26/51；6I 测试 44/44
- 当前：制药台/防具台名称/等级可读，槽位/状态/材料/时间/产品名 UNKNOWN；不自动开始 6J

## 2. 前置条件

### 6A（只读，无需游戏）

- Windows 11 x64
- 项目路径 `D:\DELL\Documents\DFAuto`
- `.venv\Scripts\python.exe` 存在且依赖已安装
- 建议普通权限即可运行只读检查；真实键鼠注入需要管理员

### 6B（需要游戏）

- 《三角洲行动》国服已启动
- 游戏窗口可访问，窗口化，尽量位于屏幕内
- 不需要也不允许执行买卖/制造/兑换/领取/上架
- 若游戏以管理员运行，真实键鼠注入需要 DFAuto 以同级管理员运行；6B 只读截图不要求输入

## 3. 一键只读探针

```bat
cd /d D:\DELL\Documents\DFAuto
.venv\Scripts\python.exe tools\stage6_runtime_probe.py
```

输出：
- 控制台逐项 `PASS/FAIL/BLOCKED/NOT TESTED`
- 证据 `docs/audit/stage6_logs/runtime_probe_result.json`
- 如有游戏窗口，截图/OCR 证据写 `docs/audit/stage6_logs/6b_game_*.png/.txt`

安全说明：探针只构造 Controller、读窗口、截指定窗口、OCR、识别页面；不点击、不发送键鼠/Agent 动作、不改变游戏状态。

## 4. 启动 DFAuto GUI

```bat
cd /d D:\DELL\Documents\DFAuto
启动.bat
```

- 会请求管理员权限（UAC）；拒绝 UAC 则以普通权限启动，顶部会提示。
- 本阶段**不要按 F9**，不要进入真实任务。
- F9 在阶段 5E 后只允许 Supervisor dry-run；仍禁止真实交易。
- F12 急停。

等价 Python 启动：

```bat
cd /d D:\DELL\Documents\DFAuto
set PYTHONPATH=%CD%\src
set PYTHONUTF8=1
.venv\Scripts\python.exe -m dfauto.app
```

## 5. 启动自检

```bat
cd /d D:\DELL\Documents\DFAuto
.venv\Scripts\python.exe -m dfauto.app --version
.venv\Scripts\python.exe -m dfauto.app --selftest
```

`--selftest` 的“游戏窗口未检测到”是信息项，不导致 FAIL；若存在其他 `[FAIL]` 才视为环境问题。

## 6. 日志与证据

- 运行日志：`logs/dfauto_runtime.log`（UTF-8，2MB × 3 轮转）
- 阶段 6 证据：`docs/audit/stage6_logs/`
  - `6a_version_after_logging.log`
  - `6a_selftest_after_fix.log`
  - `6a_gui_smoke_after_logging.log`
  - `6a_gui_main.log`
  - `6a_6b_probe.log`
  - `runtime_probe_result.json`
  - `6b_game_window_check.log`

## 7. 结果解释

| 标记 | 含义 |
|---|---|
| PASS | 实际执行并通过 |
| FAIL | 实际执行但失败 |
| BLOCKED | 环境/游戏/权限条件不满足，未执行 |
| NOT TESTED | 本轮未执行 |

## 8. 6B 操作顺序（人工）

> 2026-11-15 23:22 已用用户手动启动的游戏完成只读验证。以下是复现步骤。

1. 启动游戏，进入大厅/模式选择或特勤处任意可访问页面。
2. 保持窗口化、窗口在屏幕内；不要遮挡。
3. 运行 `tools/stage6_runtime_probe.py`。
4. 检查 `runtime_probe_result.json`：正常应为 6B 各项 PASS；无窗口时才是 BLOCKED。
5. 如 FAIL，保留截图/OCR 证据，不继续点击；先修最小问题。
6. 6B 已通过；6C 已审计；6D/6E/6F 已在用户单独授权下执行；6G 技术中心已完成首次只读导航；6H 完成离线页面/网络/设施信息收敛；后续扩大操作仍需逐次授权。

## 9. 禁止事项

- 不运行真实买卖/制造/兑换/领取/上架。
- 不运行未经授权的点击测试。
- 不把 Mock/Fake/Replay 结果当真实运行结果。
- 不扩大连续运行时间；6E 超时/重试/异常恢复与 `home()` ESC×6 全链路仍需单独授权。
