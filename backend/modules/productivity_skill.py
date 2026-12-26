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
            from core.permissions import PermissionAction, PermissionDecision, RiskLevel, permission_manager

            action = entities.get("action", "").lower()
            session_id = str((context or {}).get("session_id") or "")
            token = (context or {}).get("confirmation_token")
            if "trash" in action:
                perm = permission_manager.check(
                    PermissionAction(
                        tool_id="productivity_skill",
                        action="empty_trash",
                        risk_level=RiskLevel.CRITICAL,
                        target="finder_trash",
                        session_id=session_id,
                        requires_confirmation=True,
                        params={"action": "empty_trash"},
                    ),
                    confirmation_token=token,
                )
                if perm.decision != PermissionDecision.ALLOW:
                    return "Explicit user confirmation is required before emptying the Trash."
                subprocess.run(["osascript", "-e", 'tell application "Finder" to empty trash'], shell=False, timeout=10, check=False)
                return "Trash emptied. System clean."
            if "lock" in action:
                perm = permission_manager.check(
                    PermissionAction(
                        tool_id="productivity_skill",
                        action="lock_screen",
                        risk_level=RiskLevel.HIGH,
                        target="system_screen",
                        session_id=session_id,
                        requires_confirmation=True,
                        params={"action": "lock_screen"},
                    ),
                    confirmation_token=token,
                )
                if perm.decision != PermissionDecision.ALLOW:
                    return "Explicit user confirmation is required before locking the system."
                subprocess.run(["osascript", "-e", 'tell application "System Events" to keystroke "q" using {control down, command down}'], shell=False, timeout=10, check=False)
                return "Locking system."
            if "volumes" in action:
                res = subprocess.check_output(["df", "-h", "/"], timeout=5).decode()
                usage = res.split("\n")[1].split()[4]
                return f"Primary disk is at {usage} capacity."

        return "Action not supported by system core."
