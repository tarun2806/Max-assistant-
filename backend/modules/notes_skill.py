from typing import List, Dict, Any
from .base import Skill

class NotesSkill(Skill):
    """Skill for managing quick notes stored in memory."""
    
    def __init__(self, memory_manager=None):
        self._memory = memory_manager

    def set_memory(self, memory_manager):
        self._memory = memory_manager

    @property
    def skill_name(self) -> str:
        return "notes"

    @property
    def description(self) -> str:
        return "Manages quick notes: add, view, and delete notes."

    @property
    def intents(self) -> List[str]:
        return ["add_note", "list_notes", "delete_note", "clear_notes"]

    @property
    def entities(self) -> List[str]:
        return ["note_content", "note_id"]

    async def handle(self, intent: str, entities: Dict[str, Any], context: Dict[str, Any]) -> str:
        if not self._memory:
            return "Notes system is not initialized."
        
        notes = self._memory.recall("user_notes") or []
        
        if intent == "add_note":
            content = entities.get("note_content", "")
            if not content:
                return "What would you like me to note down?"
            notes.append(content)
            self._memory.remember("user_notes", notes)
            return f"Got it! I've saved your note: '{content}'"
        
        elif intent == "list_notes":
            if not notes:
                return "You don't have any notes saved yet."
            formatted = "\n".join([f"{i+1}. {n}" for i, n in enumerate(notes)])
            return f"Here are your notes:\n{formatted}"
        
        elif intent == "delete_note":
            note_id = entities.get("note_id")
            if note_id is None:
                return "Which note number would you like to delete?"
            try:
                idx = int(note_id) - 1
                if 0 <= idx < len(notes):
                    removed = notes.pop(idx)
                    self._memory.remember("user_notes", notes)
                    return f"Deleted note: '{removed}'"
                return "That note number doesn't exist."
            except:
                return "Please provide a valid note number."
        
        elif intent == "clear_notes":
            self._memory.remember("user_notes", [])
            return "All notes have been cleared."
        
        return "I can add, list, or delete notes for you. Just ask!"
