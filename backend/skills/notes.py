import os
import logging
from datetime import datetime
from typing import Dict, Any
from core.agent_bus import AgentBus

logger = logging.getLogger("SKILL_NOTES")

class NotesSkill:
    """
    MAX OS v3.0 Notes Skill
    A simple module for managing quick logs and reminders.
    """
    def __init__(self, bus: AgentBus, notes_dir: str = "backend/memory"):
        self.bus = bus
        self.notes_path = os.path.join(notes_dir, "notes.txt")
        self.bus.subscribe("TAKE_NOTE_REQUEST", self.handle_note)

    def handle_note(self, payload: Dict[str, Any]):
        # 🛑 DIAGNOSTIC GUARD
        from core.kernel_state import kernel_state, SystemState
        if kernel_state.get_state() == SystemState.DIAGNOSTIC:
            logger.warning("🛡️ Skill Lock: Note blocked in DIAGNOSTIC mode.")
            return

        content = payload.get("content")
        if not content: return
        
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        logger.info(f"📝 Skill: Logging note -> {content[:30]}...")
        
        with open(self.notes_path, "a") as f:
            f.write(f"[{timestamp}] {content}\n")
            
        self.bus.emit("SPEAK_REQUEST", {"text": "Note saved to your archives, Sir."})

    def heartbeat(self):
        self.bus.emit("AGENT_HEARTBEAT", {"agent": "skill_notes"})
