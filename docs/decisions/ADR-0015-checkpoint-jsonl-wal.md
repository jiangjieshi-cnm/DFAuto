# ADR-0015：Checkpoint 持久化——JSONL WAL + 周期快照

- 状态：**提议（阶段 5 规划，待人工审查；未实施）**
- 日期：2026-11-15
- 相关：审计 §9 阶段 5（Checkpoint jsonl）、`PHASE_5_PLAN` §4/§5.2、RISK R-38/R-39/R-48

## 背景

路线图要求 JSONL 持久化“任务/已完成/待验证”；阶段 5 同时需要 operation 意图、预算、
UNKNOWN 结案等审计证据。内存变量/普通任务状态不能满足幂等与崩溃恢复；现有仓库无任何
任务持久化（`data/edge_stats.jsonl` 0 字节且无写入者）。

## 决策

1. **唯一事实源**：append-only JSONL WAL（write-ahead journal），每行一个事件；
   关键事件（INTENT/SUBMITTING/提交结果/验证/状态迁移/预算预留与提交/停止/模式）写后
   `flush + os.fsync` 才继续。
2. **物化状态**：`TaskStore/OperationStore/SafetyLedger` 由 journal 回放得到；
   周期/关键点写 `snapshot-<seq>.json`（temp + `os.replace` 原子替换）加速恢复；
   snapshot 仅含 `last_seq` 及物化状态，不替代 journal。
3. **行完整性**：`{seq,event_id,ts,...,crc32,prev_hash}`；CRC 覆盖内容；`prev_hash` 形成
   hash chain（审计/篡改检测）。末尾半行/CRC 错 → 备份 `.corrupt-<ts>` 后截断到最后有效行；
   **中段损坏 → 拒绝自动恢复（RECOVERY_HOLD）**，用快照/人工备份处理，不猜测修复。
4. **幂等应用**：`event_id` 唯一 + `seq` 单调 + operation_id UNIQUE + task dedupe_key；
   从快照 `last_seq` 回放，重复/已应用事件忽略。
5. **单写者**：`data/supervisor/runs/<run_id>/lock` 独占（PID/机器/时间；Windows 文件锁或
   O_EXCL）；陈旧锁需人工确认；第二实例只允许 OBSERVE 只读或拒绝，防双写。
6. **版本化**：`schema_version` + 显式迁移；读到更高版本 → 禁止 ENFORCE（降级 OBSERVE/hold），
   不静默降级；迁移前后均留备份。
7. **布局**：`data/supervisor/runs/<run_id>/{run.json,journal.jsonl,snapshot-*.json,lock}`；
   全局 `index.jsonl`/`archive/`；证据只存路径+sha256 引用。
8. **写入失败即安全事件**：journal 写失败/磁盘不足 → 立即禁止真实提交、降级 OBSERVE、
   记录 SAFETY_CRITICAL；**绝不在无持久化证据时提交**。

## 备选方案

- SQLite 单库（WAL 模式）：事务/查询强，但审计事件与外部证据引用需另建表；且路线图要求 JSONL；
  可作为**只读投影/索引**候选（非权威），不在首版引入。
- 纯 JSON 快照覆盖写：崩溃会丢历史/半写；拒绝。
- 内存 + 退出时落盘：kill 场景必丢；拒绝。

## 影响

- 正：崩溃恢复有确定语义；审计可回放；损坏处理有明确边界；离线可注入测试。
- 负：需处理 fsync 性能、Windows 文件锁语义（实施后实测/标 UNKNOWN）、日志增长与归档。
- 回滚：关闭 supervisor 即不写；删除 journal 目录；阶段 4 不受影响。
