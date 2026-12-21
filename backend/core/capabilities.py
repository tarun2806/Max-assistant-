import logging
from typing import Any, Dict, List, Optional

from core.permissions import RiskLevel

logger = logging.getLogger("CAPABILITIES")


class CapabilityManager:
    """
    Authoritative tool/capability registry for MAX.

    Provides:
    - Discovery manifest for model tool selection (prevents hallucination).
    - Event resolution for ExecutionEngine dispatch.
    - Risk and confirmation metadata for PermissionManager enforcement.
    """

    def __init__(self):
        self.registry: Dict[str, Dict[str, Any]] = {}

    def register(
        self,
        skill_id: str,
        description: str,
        parameters: Dict[str, str],
        internal_event: str,
        risk_level: RiskLevel = RiskLevel.LOW,
        requires_confirmation: bool = False,
        category: str = "general",
        platform: str = "all",
    ):
        self.registry[skill_id] = {
            "id": skill_id,
            "description": description,
            "params": parameters,
            "event": internal_event,
            "risk_level": risk_level.value if isinstance(risk_level, RiskLevel) else str(risk_level),
            "requires_confirmation": bool(requires_confirmation),
            "category": category,
            "platform": platform,
        }
        logger.info("Registered Capability: %s (event=%s, risk=%s)", skill_id, internal_event, self.registry[skill_id]["risk_level"])

    def get(self, skill_id: str) -> Optional[Dict[str, Any]]:
        """Returns the registry entry for skill_id, or None."""
        return self.registry.get(skill_id)

    def resolve_event(self, skill_id: str) -> Optional[str]:
        """Returns the internal AgentBus event name mapped to skill_id."""
        entry = self.registry.get(skill_id)
        return entry["event"] if entry else None

    def list_capabilities(self) -> List[Dict[str, Any]]:
        """Returns a snapshot list of all registered capabilities."""
        return [dict(entry) for entry in self.registry.values()]

    def get_manifest_prompt(self) -> str:
        """Generates a system prompt snippet describing all available skills."""
        if not self.registry:
            return "No active hardware skills detected."

        lines = ["AUTHORITATIVE CAPABILITIES:"]
        for sid, info in self.registry.items():
            confirm_tag = " [REQUIRES_CONFIRMATION]" if info.get("requires_confirmation") else ""
            lines.append(
                f"- {sid}: {info['description']} "
                f"(Requires: {', '.join(info['params'].keys())}){confirm_tag}"
            )
        return "\n".join(lines)


capability_manager = CapabilityManager()
