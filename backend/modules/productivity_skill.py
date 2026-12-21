import os
import subprocess
import webbrowser
from typing import List, Dict, Any
from .base import Skill

class ProductivitySkill(Skill):
    @property
    def skill_name(self) -> str:
        return "productivity"

    @property
    def description(self) -> str:
        return "OS Authority Module: Controls apps, files, system stats, and deep search."

    @property
    def intents(self) -> List[str]:
        return ["system_action"]

    @property
    def entities(self) -> List[str]:
        return ["action"]

    async def handle(self, intent: str, entities: Dict[str, Any], context: Dict[str, Any]) -> str:
        
        # --- 1. CORE OS ACTIONS ---
        if intent == "system_action":
            action = entities.get("action", "").lower()
            if "trash" in action:
                subprocess.run(["osascript", "-e", 'tell application "Finder" to empty trash'])
                return "Trash emptied. System clean."
            if "lock" in action:
                subprocess.run(["osascript", "-e", 'tell application "System Events" to keystroke "q" using {control down, command down}'])
                return "Locking system."
            if "volumes" in action:
                res = subprocess.check_output(["df", "-h", "/"]).decode()
                usage = res.split("\n")[1].split()[4]
                return f"Primary disk is at {usage} capacity."

        return "Action not supported by system core."
