import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from core.capabilities import capability_manager

logger = logging.getLogger("INTENT_CLASSIFIER")

ACTION_CONFIDENCE_THRESHOLD = 0.75


class IntentCategory(str, Enum):
    GREETING = "greeting"
    GENERAL_KNOWLEDGE = "general_knowledge"
    CODING_EXPLANATION = "coding_explanation"
    INFORMATION_RETRIEVAL = "information_retrieval"
    COMPUTER_CONTROL = "computer_control"
    MULTI_STEP_TASK = "multi_step_task"
    CLARIFICATION_REQUIRED = "clarification_required"
    UNSUPPORTED = "unsupported"
    FOLLOW_UP = "follow_up"
    CANCELLATION = "cancellation"


@dataclass(frozen=True)
class StructuredIntent:
    name: str
    category: IntentCategory
    confidence: float
    entities: Dict[str, Any] = field(default_factory=dict)
    parameters: Dict[str, Any] = field(default_factory=dict)
    needs_clarification: bool = False
    is_action: bool = False
    requires_planning: bool = False
    supported_capability: Optional[str] = None
    clarification_prompt: Optional[str] = None
    source: str = "heuristic"

    def can_trigger_action(self) -> bool:
        """Low-confidence or ambiguous intents must never trigger actions."""
        return (
            self.is_action
            and not self.needs_clarification
            and self.confidence >= ACTION_CONFIDENCE_THRESHOLD
        )


_CANCEL_RE = re.compile(r"\b(stop|cancel|abort|never mind|nevermind|shut up|be quiet|silence)\b", re.I)
_GREETING_RE = re.compile(r"^\s*(hi|hello|hey|greetings|good morning|good afternoon|good evening|yo)(\s+max)?[!.?]*\s*$", re.I)
_FOLLOW_UP_RE = re.compile(r"^\s*(and\s+|what about\s+|tell me more|more details|why|how so|can you explain that|that one|it\b|those\b)", re.I)
_CODING_RE = re.compile(r"\b(python|javascript|typescript|react|code|function|bug|debug|algorithm|sql|regex|api|class|error|exception|compile|syntax)\b", re.I)
_INFO_RETRIEVAL_RE = re.compile(r"\b(search|look up|lookup|find info|latest|news|weather|price|who won|stock)\b", re.I)
_UNSUPPORTED_RE = re.compile(r"\b(hack|exploit|bypass password|run bash|run shell|execute arbitrary|format disk|delete system32|sudo )\b", re.I)
_MULTI_STEP_RE = re.compile(r"\b(then|after that|and then|step by step|first .+ then)\b", re.I)
_AMBIGUOUS_RE = re.compile(r"^\s*(do it|open it|close it|fix it|send it|delete it|run it|that|help)\s*[.?!]*\s*$", re.I)
_OPEN_APP_RE = re.compile(r"^\s*(?:can you\s+|please\s+)?(?:open|launch|start)\s+([a-zA-Z0-9 ._-]{1,40})\s*[.?!]*$", re.I)
_CLOSE_APP_RE = re.compile(r"^\s*(?:can you\s+|please\s+)?(?:close|quit|exit)\s+([a-zA-Z0-9 ._-]{1,40})\s*[.?!]*$", re.I)
_BROWSER_ALIAS_RE = re.compile(r"^(?:my\s+)?(?:web\s+)?browser$", re.I)
_VAGUE_SEARCH_RE = re.compile(r"^\s*(?:i need to\s+|can you\s+)?search(?:\s+for)?\s+something\s*[.?!]*$", re.I)
_RECALL_CONTEXT_RE = re.compile(r"^\s*(?:what were we discussing(?: earlier)?|continue(?: where we stopped| what you were doing)?)\s*[.?!]*$", re.I)


class IntentClassifier:
    """
    Structured intent classifier combining deterministic high-precision rules
    with optional model-assisted classification when available.
    """

    def __init__(self, model_orchestrator=None):
        self.model_orchestrator = model_orchestrator

    def classify_sync(
        self,
        text: str,
        context: Optional[List[Dict[str, str]]] = None,
    ) -> StructuredIntent:
        cleaned = (text or "").strip()
        if not cleaned:
            return StructuredIntent(
                name="EMPTY",
                category=IntentCategory.CLARIFICATION_REQUIRED,
                confidence=1.0,
                needs_clarification=True,
                clarification_prompt="Could you please repeat what you'd like help with?",
            )

        # 1. Cancellation (highest priority)
        if _CANCEL_RE.search(cleaned) and len(cleaned.split()) <= 6:
            return StructuredIntent(
                name="CANCEL",
                category=IntentCategory.CANCELLATION,
                confidence=0.95,
                is_action=True,
            )

        # 2. Unsupported / prohibited requests
        if _UNSUPPORTED_RE.search(cleaned):
            return StructuredIntent(
                name="UNSUPPORTED",
                category=IntentCategory.UNSUPPORTED,
                confidence=0.92,
                is_action=False,
            )

        # 3. Greeting
        if _GREETING_RE.match(cleaned):
            return StructuredIntent(
                name="GREETING",
                category=IntentCategory.GREETING,
                confidence=0.98,
                is_action=False,
            )

        # 4. Ambiguous single-pronoun requests or vague search intents
        if _AMBIGUOUS_RE.match(cleaned):
            return StructuredIntent(
                name="AMBIGUOUS",
                category=IntentCategory.CLARIFICATION_REQUIRED,
                confidence=0.9,
                needs_clarification=True,
                clarification_prompt="Could you clarify which app, file, or item you mean?",
            )

        if _VAGUE_SEARCH_RE.match(cleaned):
            return StructuredIntent(
                name="AMBIGUOUS_SEARCH",
                category=IntentCategory.CLARIFICATION_REQUIRED,
                confidence=0.88,
                needs_clarification=True,
                clarification_prompt="What topic would you like me to search for?",
            )

        if _RECALL_CONTEXT_RE.match(cleaned):
            return StructuredIntent(
                name="FOLLOW_UP",
                category=IntentCategory.FOLLOW_UP,
                confidence=0.86,
                is_action=False,
            )

        # 5. Multi-step task detection
        if _MULTI_STEP_RE.search(cleaned):
            return StructuredIntent(
                name="MULTI_STEP",
                category=IntentCategory.MULTI_STEP_TASK,
                confidence=0.82,
                is_action=True,
                requires_planning=True,
            )

        # 6. Direct computer-control commands (strict anchor patterns)
        open_match = _OPEN_APP_RE.match(cleaned)
        if open_match:
            app_name = open_match.group(1).strip()
            if _BROWSER_ALIAS_RE.match(app_name):
                app_name = "Safari"
            cap = "open_app" if capability_manager.get("open_app") else None
            return StructuredIntent(
                name="OPEN_APP",
                category=IntentCategory.COMPUTER_CONTROL,
                confidence=0.9,
                entities={"app_name": app_name},
                parameters={"app_name": app_name},
                is_action=True,
                supported_capability=cap,
            )

        close_match = _CLOSE_APP_RE.match(cleaned)
        if close_match:
            app_name = close_match.group(1).strip()
            cap = "close_app" if capability_manager.get("close_app") else None
            return StructuredIntent(
                name="CLOSE_APP",
                category=IntentCategory.COMPUTER_CONTROL,
                confidence=0.9,
                entities={"app_name": app_name},
                parameters={"app_name": app_name},
                is_action=True,
                supported_capability=cap,
            )

        # 7. Follow-up referencing prior session context
        if _FOLLOW_UP_RE.match(cleaned) and context:
            return StructuredIntent(
                name="FOLLOW_UP",
                category=IntentCategory.FOLLOW_UP,
                confidence=0.85,
                is_action=False,
            )

        # 8. Coding / technical explanation
        if _CODING_RE.search(cleaned):
            return StructuredIntent(
                name="CODING_EXPLANATION",
                category=IntentCategory.CODING_EXPLANATION,
                confidence=0.85,
                is_action=False,
            )

        # 9. Information retrieval
        if _INFO_RETRIEVAL_RE.search(cleaned):
            return StructuredIntent(
                name="INFORMATION_RETRIEVAL",
                category=IntentCategory.INFORMATION_RETRIEVAL,
                confidence=0.8,
                is_action=False,
            )

        # 10. Default general knowledge conversation
        return StructuredIntent(
            name="GENERAL_KNOWLEDGE",
            category=IntentCategory.GENERAL_KNOWLEDGE,
            confidence=0.65,
            is_action=False,
        )

    async def classify(
        self,
        text: str,
        context: Optional[List[Dict[str, str]]] = None,
    ) -> StructuredIntent:
        """
        Runs deterministic classification first; falls back to the configured model
        only for low-confidence ambiguous inputs when a model orchestrator is present.
        """
        result = self.classify_sync(text, context=context)
        if result.confidence >= ACTION_CONFIDENCE_THRESHOLD or self.model_orchestrator is None:
            return result

        # Optional model-assisted refinement for low-confidence queries
        try:
            skills = capability_manager.list_capabilities()
            raw = await self.model_orchestrator.classify(text, skills)
            if isinstance(raw, dict):
                conf = float(raw.get("confidence", 0.0) or 0.0)
                skill_name = raw.get("skill_name") or raw.get("skill")
                if skill_name and skill_name not in ("none", "GENERAL_REASONING") and conf >= ACTION_CONFIDENCE_THRESHOLD:
                    cap = skill_name if capability_manager.get(skill_name) else None
                    if cap:
                        return StructuredIntent(
                            name=skill_name.upper(),
                            category=IntentCategory.COMPUTER_CONTROL,
                            confidence=min(max(conf, 0.0), 1.0),
                            parameters=raw.get("parameters") or raw.get("entities") or {},
                            is_action=True,
                            supported_capability=cap,
                            source="model",
                        )
        except Exception as exc:
            logger.debug("Model-assisted intent classification unavailable: %s", type(exc).__name__)

        return result
