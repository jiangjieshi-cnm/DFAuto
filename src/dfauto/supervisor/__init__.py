"""DFAuto L5 Supervisor（阶段 5A–5D 离线实现 + 5E 离线准备）。

当前已实现（离线、fake backend/dry-run）：
* 5A：models/events/journal/queue/converter/adapter/executor/runtime；
* 5B：checkpoint（JSONL WAL + 快照 + 恢复）、提交 hooks、operation 幂等/UNKNOWN 恢复；
* 5C：modes/watchdog/stop/dump；
* 5D：reconciler（EvidenceSource/Fake/离线对账）；
* 5E：legacy_guard（提交令牌/注册表代码与离线测试准备；**未接入**真实入口/GUI）。

未实现/未授权：真实 Agent/游戏执行、GUI 接管、旧链路封锁（5E 实机验收门槛）。
"""

from .adapter import AdapterError, AdapterOutcome, ServiceAdapter, SUPPORTED_KINDS
from .converter import conversion_summary, plan_fingerprint, plan_to_tasks
from .events import Event, EventType, EventValidationError, SCHEMA_VERSION
from .executor import (
    DrainResult, ExecutionRecord, ExecutorBusyError, ExecutorError, TaskExecutor,
)
from .journal import EventJournal, JournalError, NullJournal
from .models import (
    InvalidTransition,
    ModelValidationError,
    Operation,
    OperationState,
    RiskLevel,
    Run,
    RunState,
    SupervisorScopeError,
    Task,
    TaskKind,
    TaskState,
    transition_operation,
    transition_task,
)
from .queue import (
    DependencyError, DuplicateTaskError, QueueBusyError, QueueError,
    QueueFullError, QueueInvariantError, TaskQueue,
)
from .runtime import RunSummary, RuntimeStatus, SupervisorRun, SupervisorRuntime
from .checkpoint import (
    CheckpointError, CheckpointStore, CorruptionError, IdempotencyError,
    JournalLockedError, JournalWAL, RepairInfo, RecoveryDecision, RecoveryReport,
)
from .hooks import CheckpointSubmitHooks, SubmitHookError
from .modes import ModeController, ModeError, ModeState, SupervisorMode
from .watchdog import (
    CallableHealthProbe, EvidenceDumper, HealthProbe, HealthSnapshot,
    StopController, Watchdog, WatchdogAction, WatchdogMonitor,
    WatchdogThresholds, WatchdogVerdict,
)
from .reconciler import (
    DailyReconciler, EvidenceSnapshot, EvidenceSource, ExpectedValue,
    FakeEvidenceSource, Observation, ReconStatus, ReconTarget, ReconResult,
    Reconciler, UnavailableEvidenceSource, expected_from_operations,
)
from .safety_ledger import SafetyLedger, SafetyLedgerError, SafetyLimits
from .legacy_guard import (
    BypassBlocked, SUBMIT_SITES, SubmitAuthority, SubmitSite, SubmitSiteRegistry,
    SubmitToken, current_token, in_supervisor_operation, require_submit_token,
    supervisor_operation,
)
from ..submit_guard import (
    configure_authority, get_authority, reset_authority,
)

__version__ = "5.0.0-offline"
__all__ = [
    "__version__",
    "AdapterError", "AdapterOutcome", "ServiceAdapter", "SUPPORTED_KINDS",
    "plan_fingerprint", "plan_to_tasks", "conversion_summary",
    "Event", "EventType", "EventValidationError", "SCHEMA_VERSION",
    "EventJournal", "JournalError", "NullJournal",
    "InvalidTransition", "ModelValidationError", "Operation", "OperationState",
    "RiskLevel", "Run", "RunState", "SupervisorScopeError", "Task", "TaskKind",
    "TaskState", "transition_operation", "transition_task",
    "QueueError", "DuplicateTaskError", "QueueFullError", "DependencyError",
    "QueueBusyError", "QueueInvariantError", "TaskQueue",
    "ExecutorError", "ExecutorBusyError", "ExecutionRecord", "DrainResult",
    "TaskExecutor", "RunSummary", "SupervisorRun", "SupervisorRuntime", "RuntimeStatus",
    "CheckpointError", "CheckpointStore", "CorruptionError", "IdempotencyError",
    "JournalLockedError", "JournalWAL", "RepairInfo", "RecoveryDecision",
    "RecoveryReport", "CheckpointSubmitHooks", "SubmitHookError",
    "ModeController", "ModeError", "ModeState", "SupervisorMode",
    "CallableHealthProbe", "EvidenceDumper", "HealthProbe", "HealthSnapshot",
    "StopController", "Watchdog", "WatchdogAction", "WatchdogMonitor",
    "WatchdogThresholds", "WatchdogVerdict", "DailyReconciler", "EvidenceSnapshot",
    "EvidenceSource", "ExpectedValue", "FakeEvidenceSource", "Observation",
    "ReconStatus", "ReconTarget", "ReconResult", "Reconciler",
    "UnavailableEvidenceSource", "expected_from_operations", "BypassBlocked",
    "SubmitAuthority", "SubmitSite", "SubmitSiteRegistry", "SubmitToken",
    "current_token", "require_submit_token", "SafetyLedger", "SafetyLedgerError",
    "SafetyLimits", "SUBMIT_SITES", "configure_authority", "get_authority",
    "reset_authority", "in_supervisor_operation", "supervisor_operation",
]
