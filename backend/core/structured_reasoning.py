from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

ALLOWED_INTENTS = frozenset({
    "chat",
    "open_app",
    "close_app",
    "open_url",
    "file_operation",
    "system_status",
    "memory_recall",
    "multi_step_task",
    "clarification",
    "reasoning",
    "unsupported",
})

ALLOWED_ACTIONS = frozenset({
    "none",
    "respond",
    "ask_clarification",
    "open_app",
    "close_app",
    "open_url",
    "find_file",
    "read_file",
    "move_file",
    "delete_file",
    "system_status",
    "memory_search",
    "run_task_plan",
})

SENSITIVE_ACTIONS = frozenset({
    "close_app",
    "move_file",
    "delete_file",
})

_FORBIDDEN_SHELL_PATTERNS = (
    re.compile(r"(?:^|\s)(?:sudo|rm\s+-rf|chmod|chown|mkfs|dd\s+if=|curl|wget)\b", re.IGNORECASE),
    re.compile(r"\b(?:bash|sh|zsh)\s+-c\b", re.IGNORECASE),
    re.compile(r"`[^`]+`|\$\([^)]+\)"),
    re.compile(r"(?:;|&&|\|\|)\s*\w+"),
)

_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)


class StructuredReasoningError(ValueError):
    """Raised when model output cannot be parsed or validated against the schema."""


@dataclass(frozen=True)
class StructuredReasoningResult:
    intent: str
    action: str
    target: Optional[str]
    parameters: Dict[str, Any]
    requires_confirmation: bool
    confidence: float
    explanation: str
    raw_meta: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "intent": self.intent,
            "action": self.action,
            "target": self.target,
            "parameters": dict(self.parameters),
            "requires_confirmation": self.requires_confirmation,
            "confidence": self.confidence,
            "explanation": self.explanation,
        }


def _contains_shell_injection(value: Any) -> bool:
    if isinstance(value, str):
        return any(pat.search(value) for pat in _FORBIDDEN_SHELL_PATTERNS)
    if isinstance(value, dict):
        return any(_contains_shell_injection(v) for v in value.values())
    if isinstance(value, list):
        return any(_contains_shell_injection(v) for v in value)
    return False


def extract_json_object(raw_text: str) -> Dict[str, Any]:
    """
    Safely extracts a single JSON object from raw model output.
    Handles raw JSON, markdown-fenced ```json ... ``` blocks, and JSON embedded
    in brief prose. Never evaluates arbitrary code.
    """
    if not raw_text or not isinstance(raw_text, str):
        raise StructuredReasoningError("Empty model output; expected a JSON object.")

    text = raw_text.strip()
    candidates = [text]

    fenced = _FENCE_RE.search(text)
    if fenced:
        candidates.insert(0, fenced.group(1).strip())

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1].strip())

    for cand in candidates:
        try:
            parsed = json.loads(cand)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue

    raise StructuredReasoningError("Model output did not contain a valid JSON object.")


def validate_structured_reasoning(data: Dict[str, Any]) -> StructuredReasoningResult:
    """
    Validates parsed model output against MAX's strict action contract.
    - Rejects unknown intents and actions.
    - Rejects shell-injection patterns in target or parameters.
    - Forces requires_confirmation=True for sensitive/destructive actions regardless
      of what the model claims.
    - Clamps confidence to [0.0, 1.0] (never trusted as proof of safety).
    """
    if not isinstance(data, dict):
        raise StructuredReasoningError("Structured output must be a JSON object.")

    intent = str(data.get("intent", "")).strip().lower()
    if intent not in ALLOWED_INTENTS:
        raise StructuredReasoningError(f"Unknown intent '{intent}'.")

    action = str(data.get("action", "none")).strip().lower()
    if action not in ALLOWED_ACTIONS:
        raise StructuredReasoningError(f"Unknown or disallowed action '{action}'.")

    raw_target = data.get("target")
    if raw_target is None:
        target = None
    elif isinstance(raw_target, str):
        target = raw_target.strip()[:300] or None
    else:
        raise StructuredReasoningError("Field 'target' must be a string or null.")

    raw_params = data.get("parameters", {})
    if raw_params is None:
        params: Dict[str, Any] = {}
    elif isinstance(raw_params, dict):
        params = dict(raw_params)
    else:
        raise StructuredReasoningError("Field 'parameters' must be an object.")

    if action in ("open_app", "close_app", "open_url", "read_file", "delete_file") and not target:
        raise StructuredReasoningError(f"Action '{action}' requires a non-empty 'target'.")

    if _contains_shell_injection(target) or _contains_shell_injection(params):
        raise StructuredReasoningError("Rejected unsafe shell-like instruction in reasoning output.")

    raw_conf = data.get("confidence", 0.0)
    try:
        confidence = max(0.0, min(1.0, float(raw_conf)))
    except (TypeError, ValueError):
        raise StructuredReasoningError("Field 'confidence' must be numeric.")

    explanation = str(data.get("explanation", "")).strip()[:500]
    model_confirm = bool(data.get("requires_confirmation", False))
    # Security invariant: model can never waive confirmation for sensitive actions.
    requires_confirmation = model_confirm or (action in SENSITIVE_ACTIONS)

    return StructuredReasoningResult(
        intent=intent,
        action=action,
        target=target,
        parameters=params,
        requires_confirmation=requires_confirmation,
        confidence=confidence,
        explanation=explanation,
    )


def parse_structured_reasoning(raw_text: str) -> StructuredReasoningResult:
    return validate_structured_reasoning(extract_json_object(raw_text))


async def parse_reasoning_with_retry(
    raw_text: str,
    retry_fn: Optional[Callable[[str], Awaitable[str]]] = None,
    max_retries: int = 1,
) -> Tuple[Optional[StructuredReasoningResult], Optional[str]]:
    """
    Validates model output with bounded retries (never auto-upgrades model size).
    Returns (StructuredReasoningResult, None) on success, else (None, error_message).
    """
    attempt_text = raw_text
    last_err = "Invalid structured output."
    retries = max(0, min(2, int(max_retries)))

    for attempt in range(retries + 1):
        try:
            return parse_structured_reasoning(attempt_text), None
        except StructuredReasoningError as exc:
            last_err = str(exc)
            if attempt >= retries or retry_fn is None:
                break
            attempt_text = await retry_fn(last_err)

    return None, last_err


_ACTION_PROPOSAL_RE = re.compile(
    r"\b(?:open|launch|close|quit|kill|delete|remove|erase|move|rename|read|inspect|fetch|list)\b",
    re.IGNORECASE,
)
_AMBIGUOUS_FOLLOWUP_RE = re.compile(
    r"^\s*(?:do it|do that|go ahead|run it|execute it|try it|delete it|close it|move it|open it)\s*[.!?]*\s*$",
    re.IGNORECASE,
)


def is_ambiguous_followup(text: Optional[str]) -> bool:
    if not text or not isinstance(text, str):
        return False
    return bool(_AMBIGUOUS_FOLLOWUP_RE.match(text))


def is_action_proposal_candidate(text: Optional[str]) -> bool:
    """
    Lightweight deterministic gate so ordinary conversational questions
    (e.g. 'explain recursion') never incur structured-JSON generation overhead.
    """
    if not text or not isinstance(text, str):
        return False
    low = text.strip().lower()
    if low.startswith(("what is ", "what are ", "why ", "how ", "explain ", "describe ", "tell me about ")):
        return False
    return bool(_ACTION_PROPOSAL_RE.search(text))


def map_proposal_to_task_step(
    proposal: StructuredReasoningResult,
    step_id: str = "step_1",
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """
    Maps a validated StructuredReasoningResult strictly onto existing registered
    ToolRegistry tool IDs and schemas. Never invents new tool names.
    """
    action = proposal.action
    target = proposal.target
    params = proposal.parameters

    if action == "open_app" and target:
        return {"step_id": step_id, "tool_id": "app.launch", "params": {"app_name": target}, "description": f"Launch {target}"}, None
    if action == "close_app" and target:
        return {"step_id": step_id, "tool_id": "app.close", "params": {"app_name": target}, "description": f"Close {target}"}, None
    if action == "find_file" and target:
        return {"step_id": step_id, "tool_id": "fs.list_dir", "params": {"path": target}, "description": f"List {target}"}, None
    if action == "read_file" and target:
        return {"step_id": step_id, "tool_id": "fs.read_file", "params": {"path": target}, "description": f"Read {target}"}, None
    if action == "move_file" and target:
        dst = params.get("dst") or params.get("destination")
        if not dst or not isinstance(dst, str):
            return None, "Please specify the destination path to move this file."
        return {"step_id": step_id, "tool_id": "fs.move_file", "params": {"src": target, "dst": dst.strip()}, "description": f"Move {target}"}, None
    if action == "delete_file" and target:
        return {"step_id": step_id, "tool_id": "fs.delete_file", "params": {"path": target}, "description": f"Delete {target}"}, None
    if action == "open_url" and target:
        return {"step_id": step_id, "tool_id": "browser.scrape_pinned", "params": {"url": target}, "description": f"Fetch {target}"}, None
    if action == "system_status":
        return {"step_id": step_id, "tool_id": "system.overview", "params": {}, "description": "Inspect system status"}, None
    if action == "memory_search" and target:
        return {"step_id": step_id, "tool_id": "memory.search", "params": {"query": target}, "description": f"Search memory for {target}"}, None

    return None, (proposal.explanation or "Please clarify which action and target you would like me to perform.")


@dataclass(frozen=True)
class PlannedStep:
    step_id: str
    description: str
    tool_id: Optional[str] = None
    parameters: Dict[str, Any] = field(default_factory=dict)
    depends_on: List[str] = field(default_factory=list)
    requires_approval: bool = False


@dataclass(frozen=True)
class TaskPlan:
    goal: str
    steps: List[PlannedStep]


def validate_task_plan(data: Dict[str, Any], registry: Any) -> TaskPlan:
    """
    Validates a structured multi-step TaskPlan strictly against ToolRegistry:
    - Rejects unknown tools and schema-invalid parameters.
    - Rejects shell-injection patterns in parameters.
    - Forces requires_approval=True for tools marked requires_approval or HIGH/CRITICAL risk.
    """
    if not isinstance(data, dict):
        raise StructuredReasoningError("Task plan must be a JSON object.")
    goal = str(data.get("goal") or "").strip()[:300]
    if not goal:
        raise StructuredReasoningError("Task plan requires a non-empty 'goal'.")
    raw_steps = data.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps:
        raise StructuredReasoningError("Task plan requires a non-empty 'steps' list.")
    if len(raw_steps) > 12:
        raise StructuredReasoningError("Task plan exceeds maximum of 12 steps.")

    from core.permissions import RiskLevel

    validated: List[PlannedStep] = []
    seen_ids = set()
    for idx, item in enumerate(raw_steps, start=1):
        if not isinstance(item, dict):
            raise StructuredReasoningError(f"Step {idx} must be an object.")
        step_id = str(item.get("step_id") or f"s{idx}").strip()
        if not step_id or step_id in seen_ids:
            raise StructuredReasoningError(f"Duplicate or empty step_id '{step_id}'.")
        seen_ids.add(step_id)

        desc = str(item.get("description") or "").strip()[:240]
        tool_id = item.get("tool_id") or item.get("tool_name")
        params = item.get("parameters") or item.get("params") or {}
        if not isinstance(params, dict):
            raise StructuredReasoningError(f"Step '{step_id}' parameters must be an object.")
        if _contains_shell_injection(params):
            raise StructuredReasoningError(f"Rejected unsafe shell-like parameter in step '{step_id}'.")

        deps = [str(d).strip() for d in (item.get("depends_on") or []) if str(d).strip()]
        model_approval = bool(item.get("requires_approval", False))
        requires_approval = model_approval

        if tool_id is not None:
            tool_id = str(tool_id).strip()
            spec = registry.get(tool_id)
            if spec is None:
                raise StructuredReasoningError(f"Unknown tool '{tool_id}' in step '{step_id}'.")
            ok, err = registry.validate_params(tool_id, params)
            if not ok:
                raise StructuredReasoningError(f"Invalid parameters for '{tool_id}': {err}")
            if spec.requires_approval or spec.risk_level in (RiskLevel.HIGH, RiskLevel.CRITICAL):
                requires_approval = True

        validated.append(
            PlannedStep(
                step_id=step_id,
                description=desc or (tool_id or "step"),
                tool_id=tool_id,
                parameters=dict(params),
                depends_on=deps,
                requires_approval=requires_approval,
            )
        )

    return TaskPlan(goal=goal, steps=validated)

