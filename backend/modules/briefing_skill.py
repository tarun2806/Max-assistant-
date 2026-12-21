import datetime
import psutil
import platform
import os
from typing import List, Dict, Any
from .base import Skill

class BriefingSkill(Skill):
    @property
    def skill_name(self) -> str:
        return "briefing"

    @property
    def description(self) -> str:
        return "Provides a comprehensive system and status briefing in a JARVIS-like manner."

    @property
    def intents(self) -> List[str]:
        return ["get_briefing", "system_status"]

    @property
    def entities(self) -> List[str]:
        return []

    async def handle(self, intent: str, entities: Dict[str, Any], context: Dict[str, Any]) -> str:
        now = datetime.datetime.now()
        time_str = now.strftime("%I:%M %p")
        date_str = now.strftime("%A, %B %d")
        
        # Determine greeting based on time
        hour = now.hour
        if hour < 12:
            greeting = "Good morning"
        elif hour < 17:
            greeting = "Good afternoon"
        else:
            greeting = "Good evening"

        # System stats
        cpu = psutil.cpu_percent()
        ram = psutil.virtual_memory().percent
        
        # Disk
        disk = psutil.disk_usage('/')
        disk_free = disk.free // (1024**3)

        if intent == "get_briefing":
            briefing = (
                f"{greeting}, Sir. It is currently {time_str} on {date_str}. "
                f"The system is operating at {cpu}% CPU load and {ram}% memory utilization. "
                f"You have {disk_free} GB of storage remaining on your primary drive. "
                "All neural subsystems are nominal. I am standing by for your instructions."
            )
            return briefing
            
        elif intent == "system_status":
            status = (
                f"Status report for {platform.node()}, Sir. "
                f"CPU: {cpu}%. RAM: {ram}%. Disk space: {disk_free}GB free. "
                "Core logic processing is stable. No anomalies detected."
            )
            return status

        return "I am unable to compile a briefing at this time, Sir."
