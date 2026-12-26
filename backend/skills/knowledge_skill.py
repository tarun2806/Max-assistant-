import wikipedia
import logging
from typing import Dict, Any
from core.agent_bus import AgentBus
from core.config import LLMMode, load_settings
from core.permissions import PermissionAction, PermissionDecision, RiskLevel, permission_manager

logger = logging.getLogger("SKILL_KNOWLEDGE")

class KnowledgeSkill:
    """
    MAX OS v3.0 Knowledge Skill
    Provides external information via Wikipedia when outbound lookup is permitted.
    """
    def __init__(self, bus: AgentBus):
        self.bus = bus
        self.bus.subscribe("KNOWLEDGE_QUERY", self.handle)

    def handle(self, payload: Dict[str, Any]):
        query = payload.get("query")
        if not query:
            return

        settings = load_settings(load_dotenv_file=False)
        if settings.llm_mode == LLMMode.LOCAL_ONLY:
            logger.info("KnowledgeSkill: External Wikipedia lookup disabled in local-only mode.")
            self.bus.emit("SPEAK_REQUEST", {
                "text": "External Wikipedia lookup is disabled in local-only mode, Sir.",
                "error": "local_only_mode",
                "request_id": payload.get("request_id"),
            })
            return

        perm = permission_manager.check(
            PermissionAction(
                tool_id="knowledge_skill",
                action="wikipedia_lookup",
                risk_level=RiskLevel.READ_ONLY,
                target=str(query)[:120],
                session_id=str(payload.get("session_id") or ""),
            )
        )
        if perm.decision != PermissionDecision.ALLOW:
            self.bus.emit("SPEAK_REQUEST", {
                "text": "External knowledge lookup was denied by permission policy.",
                "error": "permission_denied",
                "request_id": payload.get("request_id"),
            })
            return

        logger.info("KnowledgeSkill: Looking up query (length=%d)", len(str(query)))
        
        try:
            summary = wikipedia.summary(query, sentences=2)
            response = f"According to my records: {summary}"
            self.bus.emit("SPEAK_REQUEST", {"text": response})
        except Exception as e:
            logger.error(f"KnowledgeSkill Error: {e}")
            self.bus.emit("SPEAK_REQUEST", {"text": f"I couldn't find information on {query}, Sir."})

    def heartbeat(self):
        self.bus.emit("AGENT_HEARTBEAT", {"agent": "skill_knowledge"})
