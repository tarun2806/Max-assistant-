import logging
from typing import Dict, Any
from core.agent_bus import AgentBus
from core.config import DATA_DIR

logger = logging.getLogger("CODE_LAB_SKILL")


class CodeLabSkill:
    """
    MAX OS Code Lab (UNAVAILABLE — disabled pending real process isolation).

    Environment flags and confirmation tokens are NOT substitutes for OS/container
    sandboxing. Arbitrary Python execution is therefore unconditionally disabled
    and neither registered as a capability nor subscribed on the event bus.
    """

    def __init__(self, bus: AgentBus, enabled: bool | None = None):
        self.bus = bus
        self.enabled = False
        self.workspace = str((DATA_DIR / "code_lab").resolve(strict=False))
        if enabled:
            logger.warning(
                "CODE_LAB_SKILL: Requested enablement ignored — arbitrary Python execution "
                "requires process isolation which is not implemented."
            )
        else:
            logger.info("CODE_LAB_SKILL: Disabled (no sandbox/isolation available).")

    def handle_execution(self, payload: Dict[str, Any]):
        request_id = payload.get("request_id")
        logger.warning("CODE_LAB_SKILL: Rejected execution attempt (disabled pending isolation).")
        self.bus.emit("AGENT_RESPONSE_COMPLETE", {
            "text": "Arbitrary Python execution is disabled because sandboxed isolation is not yet available.",
            "error": "code_lab_disabled",
            "request_id": request_id,
        })
