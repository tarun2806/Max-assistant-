"""
Preference Manager - Layer 4 Learning Memory
Remembers user choices, file mappings, and patterns.
"""
import json
import os
import logging
from typing import Dict, Any, Optional

logger = logging.getLogger("PREF_MANAGER")

class PreferenceManager:
    def __init__(self, storage_path: str = "memory_data"):
        self.file_path = os.path.join(storage_path, "learned_preferences.json")
        os.makedirs(storage_path, exist_ok=True)
        self.preferences = self._load()
        
    def _load(self) -> Dict[str, Any]:
        """Load preferences from disk"""
        try:
            if os.path.exists(self.file_path):
                with open(self.file_path, 'r') as f:
                    return json.load(f)
        except Exception as e:
            logger.error(f"❌ Failed to load preferences: {e}")
        return {
            "file_mappings": {},  # "resume" -> "/path/to/resume.pdf"
            "app_mappings": {},   # "code" -> "Visual Studio Code"
            "commands": {}        # "night mode" -> [command list]
        }
        
    def _save(self):
        """Save preferences to disk"""
        try:
            with open(self.file_path, 'w') as f:
                json.dump(self.preferences, f, indent=2)
        except Exception as e:
            logger.error(f"❌ Failed to save preferences: {e}")

    def learn_file_mapping(self, alias: str, real_path: str):
        """Remember that 'alias' means 'real_path'"""
        self.preferences["file_mappings"][alias.lower()] = real_path
        self._save()
        logger.info(f"🧠 Learned mapping: '{alias}' -> '{real_path}'")

    def get_file_mapping(self, alias: str) -> Optional[str]:
        """Recall file path for alias"""
        path = self.preferences["file_mappings"].get(alias.lower())
        if path and os.path.exists(path):
            return path
        return None

    def forget_file_mapping(self, alias: str):
        if alias.lower() in self.preferences["file_mappings"]:
            del self.preferences["file_mappings"][alias.lower()]
            self._save()
