import wikipedia
import logging
from typing import Dict, Any
from core.agent_bus import AgentBus

logger = logging.getLogger("SKILL_KNOWLEDGE")

class KnowledgeSkill:
    """
    MAX OS v3.0 Knowledge Skill
    Provides external information via Wikipedia.
    """
    def __init__(self, bus: AgentBus):
        self.bus = bus
        self.bus.subscribe("KNOWLEDGE_QUERY", self.handle)

    def handle(self, payload: Dict[str, Any]):
        query = payload.get("query")
        if not query:
            return

        logger.info(f"📚 KnowledgeSkill: Looking up '{query}'")
        
        try:
            summary = wikipedia.summary(query, sentences=2)
            response = f"According to my records: {summary}"
            self.bus.emit("SPEAK_REQUEST", {"text": response})
        except Exception as e:
            logger.error(f"❌ KnowledgeSkill Error: {e}")
            self.bus.emit("SPEAK_REQUEST", {"text": f"I couldn't find information on {query}, Sir."})

    def heartbeat(self):
        self.bus.emit("AGENT_HEARTBEAT", {"agent": "skill_knowledge"})
