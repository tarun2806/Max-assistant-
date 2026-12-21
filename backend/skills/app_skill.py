import logging
import subprocess
from typing import Dict, Any
from core.agent_bus import AgentBus

logger = logging.getLogger("APP_SKILL")

class AppSkill:
    """
    MAX OS v3.0 App Control Skill
    Responsibility: Specific App logic (Focus, Metadata).
    """
    def __init__(self, bus: AgentBus):
        self.bus = bus
        self.bus.subscribe("APP_FOCUS_REQUEST", self.handle_focus)

    def handle_focus(self, payload: Dict[str, Any]):
        app_name = payload.get("app")
        logger.info(f"🎯 Skill: Focusing {app_name}")
        # Logic to bring app to front
