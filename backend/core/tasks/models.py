from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from core.permissions import RiskLevel


class TaskStatus(str, Enum):
    PENDING = "pending"
    AWAITING_APPROVAL = "awaiting_approval"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    NEEDS_CLARIFICATION = "needs_clarification"


class StepStatus(str, Enum):
    PENDING = "pending"
    AWAITING_APPROVAL = "awaiting_approval"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class ToolSpec:
    tool_id: str
    description: str
    input_schema: Dict[str, type]
    output_schema: Dict[str, str]
    risk_level: RiskLevel
    handler: Callable[[Dict[str, Any]], Dict[str, Any]]
    optional_fields: Dict[str, type] = field(default_factory=dict)
    timeout_s: float = 15.0
    requires_approval: bool = False
    reversible: bool = True
    idempotent: bool = True


@dataclass
class TaskStep:
    step_id: str
    tool_id: str
    params: Dict[str, Any] = field(default_factory=dict)
    description: str = ""
    depends_on: List[str] = field(default_factory=list)
    condition: Optional[Dict[str, Any]] = None  # e.g. {"step_id": "s1", "equals_ok": True}
    expected_keys: List[str] = field(default_factory=list)
    max_retries: int = 1
    status: StepStatus = StepStatus.PENDING
    attempts: int = 0
    result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    approval_token: Optional[str] = None
    audit_id: Optional[str] = None

    def to_dict(self, include_token: bool = False) -> Dict[str, Any]:
        data = {
            "step_id": self.step_id,
            "tool_id": self.tool_id,
            "params": self.params,
            "description": self.description,
            "depends_on": list(self.depends_on),
            "condition": self.condition,
            "expected_keys": list(self.expected_keys),
            "max_retries": self.max_retries,
            "status": self.status.value,
            "attempts": self.attempts,
            "result": self.result,
            "error": self.error,
            "audit_id": self.audit_id,
        }
        if include_token and self.approval_token:
            data["approval_token"] = self.approval_token
        return data

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> "TaskStep":
        return TaskStep(
            step_id=data["step_id"],
            tool_id=data["tool_id"],
            params=dict(data.get("params") or {}),
            description=data.get("description", ""),
            depends_on=list(data.get("depends_on") or []),
            condition=data.get("condition"),
            expected_keys=list(data.get("expected_keys") or []),
            max_retries=int(data.get("max_retries", 1)),
            status=StepStatus(data.get("status", StepStatus.PENDING.value)),
            attempts=int(data.get("attempts", 0)),
            result=data.get("result"),
            error=data.get("error"),
            approval_token=data.get("approval_token"),
            audit_id=data.get("audit_id"),
        )


@dataclass
class TaskRecord:
    task_id: str
    request: str
    goal: str
    steps: List[TaskStep]
    status: TaskStatus = TaskStatus.PENDING
    current_step_id: Optional[str] = None
    session_id: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0
    error: Optional[str] = None
    final_summary: str = ""

    def to_dict(self, include_tokens: bool = False) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "request": self.request,
            "goal": self.goal,
            "status": self.status.value,
            "current_step_id": self.current_step_id,
            "session_id": self.session_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "error": self.error,
            "final_summary": self.final_summary,
            "steps": [s.to_dict(include_token=include_tokens) for s in self.steps],
        }

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> "TaskRecord":
        return TaskRecord(
            task_id=data["task_id"],
            request=data["request"],
            goal=data.get("goal", ""),
            steps=[TaskStep.from_dict(s) for s in data.get("steps") or []],
            status=TaskStatus(data.get("status", TaskStatus.PENDING.value)),
            current_step_id=data.get("current_step_id"),
            session_id=data.get("session_id", ""),
            created_at=float(data.get("created_at", 0.0)),
            updated_at=float(data.get("updated_at", 0.0)),
            error=data.get("error"),
            final_summary=data.get("final_summary", ""),
        )
