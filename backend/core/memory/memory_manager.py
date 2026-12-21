import json
import os
from typing import List, Dict, Any, Optional
from datetime import datetime

class MemoryManager:
    """
    Manages both short-term (conversation) and long-term (preferences) memory.
    All data is stored locally in JSON files.
    """
    
    def __init__(self, storage_path: str = "memory"):
        self.storage_path = storage_path
        self.short_term_file = os.path.join(storage_path, "short_term.json")
        self.long_term_file = os.path.join(storage_path, "long_term.json")
        self.preferences_file = os.path.join(storage_path, "preferences.json")
        
        os.makedirs(storage_path, exist_ok=True)
        
        self.short_term: List[Dict[str, Any]] = self._load_json(self.short_term_file, [])
        self.long_term: Dict[str, Any] = self._load_json(self.long_term_file, {})
        self.preferences: Dict[str, Any] = self._load_json(self.preferences_file, {
            "memory_enabled": True,
            "user_name": "User",
            "voice_speed": 1.0,
            "personality_mode": "calm"
        })
        
        print(f"MemoryManager initialized. Short-term: {len(self.short_term)} items, Long-term keys: {list(self.long_term.keys())}")

    def _load_json(self, path: str, default: Any) -> Any:
        if os.path.exists(path):
            try:
                with open(path, "r") as f:
                    return json.load(f)
            except:
                return default
        return default

    def _save_json(self, path: str, data: Any):
        with open(path, "w") as f:
            json.dump(data, f, indent=2)

    # --- Short-Term Memory (Conversation Context) ---
    def add_interaction(self, role: str, text: str, metadata: Dict[str, Any] = None):
        """
        Rich memory storage.
        role: 'user' | 'assistant' | 'system'
        text: Validated input/output
        metadata: {'intent': ..., 'entities': ..., 'tool': ...}
        """
        if not self.preferences.get("memory_enabled", True):
            return

        entry = {
            "role": role,
            "sender": role, # Compatibility key for old code
            "text": text,
            "timestamp": datetime.now().isoformat(),
            "metadata": metadata or {}
        }
        
        self.short_term.append(entry)
        
        # Keep context window small and fast (Last 20 turns)
        if len(self.short_term) > 20:
            self.short_term = self.short_term[-20:]
            
        self._save_json(self.short_term_file, self.short_term)

    def add_message(self, sender: str, text: str):
        # Backward compatibility wrapper
        role = "user" if sender == "user" else "assistant"
        self.add_interaction(role, text)

    def get_context(self, limit: int = 5) -> List[Dict[str, Any]]:
        # Return recent interactions for LLM context construction
        return self.short_term[-limit:]

    def get_last_intent(self) -> Optional[str]:
        # Helper for "do that again" logic
        for item in reversed(self.short_term):
            if item.get("role") == "user" and item.get("metadata", {}).get("intent"):
                return item["metadata"]["intent"]
        return None

    # --- Pending Actions (Confirmation Flow) ---
    def set_pending_action(self, action: Dict[str, Any]):
        self.short_term.append({
            "role": "system", 
            "sender": "system",
            "text": "PENDING_CONFIRMATION", 
            "metadata": {"pending_action": action}
        })
        self._save_json(self.short_term_file, self.short_term)

    def get_pending_action(self) -> Optional[Dict[str, Any]]:
        if self.short_term:
            last = self.short_term[-1]
            if last.get("role") == "system" and "pending_action" in last.get("metadata", {}):
                return last["metadata"]["pending_action"]
        return None

    def clear_pending_action(self):
        # Just append a system event clearing it, or we can just rely on the queue moving on.
        # Better to be explicit if we want to cancel it.
        if self.get_pending_action():
             self.short_term.append({
                "role": "system",
                "sender": "system",
                "text": "CONFIRMATION_CLEARED",
                "metadata": {}
             })
             self._save_json(self.short_term_file, self.short_term)

    def clear_short_term(self):
        self.short_term = []
        self._save_json(self.short_term_file, self.short_term)
        print("Short-term memory cleared.")

    # --- Long-Term Memory (Facts & Notes) ---
    def remember(self, key: str, value: Any):
        self.long_term[key] = {
            "value": value,
            "stored_at": datetime.now().isoformat()
        }
        self._save_json(self.long_term_file, self.long_term)

    def recall(self, key: str) -> Optional[Any]:
        # Fuzzy recall helper for future use
        item = self.long_term.get(key)
        return item.get("value") if item else None

    def search_memories(self, query: str) -> List[Any]:
        """Simple keyword search for Long Term Memory (Fix for #3)"""
        results = []
        q = query.lower()
        for k, v in self.long_term.items():
            if q in k.lower() or q in str(v.get("value")).lower():
                results.append((k, v.get("value")))
        return results

    def forget(self, key: str):
        if key in self.long_term:
            del self.long_term[key]
            self._save_json(self.long_term_file, self.long_term)

    def get_all_memories(self) -> Dict[str, Any]:
        return self.long_term

    # --- Preferences ---
    def set_preference(self, key: str, value: Any):
        self.preferences[key] = value
        self._save_json(self.preferences_file, self.preferences)

    def get_preference(self, key: str, default: Any = None) -> Any:
        return self.preferences.get(key, default)

    def toggle_memory(self, enabled: bool):
        self.set_preference("memory_enabled", enabled)
        print(f"Memory {'enabled' if enabled else 'disabled'}.")

    # --- Full Purge ---
    def purge_all(self):
        self.short_term = []
        self.long_term = {}
        self._save_json(self.short_term_file, self.short_term)
        self._save_json(self.long_term_file, self.long_term)
        print("All memory purged.")
