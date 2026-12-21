import logging
from typing import Dict, List, Any

logger = logging.getLogger("CAPABILITIES")

class CapabilityManager:
    """
    MAX OS v4.5 Capability Discovery
    Prevents hallucination by providing an authoritative manifest of what MAX can do.
    """
    def __init__(self):
        self.registry: Dict[str, Dict[str, Any]] = {}

    def register(self, skill_id: str, description: str, parameters: Dict[str, str], internal_event: str):
        self.registry[skill_id] = {
            "description": description,
            "params": parameters,
            "event": internal_event
        }
        logger.info(f"🧩 Registered Capability: {skill_id}")

    def get_manifest_prompt(self) -> str:
        """Generates a system prompt snippet describing all available skills."""
        if not self.registry:
            return "No active hardware skills detected."
            
        lines = ["AUTHORITATIVE CAPABILITIES:"]
        for sid, info in self.registry.items():
            lines.append(f"- {sid}: {info['description']} (Requires: {', '.join(info['params'].keys())})")
        return "\n".join(lines)

capability_manager = CapabilityManager()
