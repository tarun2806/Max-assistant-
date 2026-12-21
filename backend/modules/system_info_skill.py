import platform
import os
import psutil
from typing import List, Dict, Any
from .base import Skill

class SystemInfoSkill(Skill):
    @property
    def skill_name(self) -> str:
        return "system_info"

    @property
    def description(self) -> str:
        return "Provides information about the local system."

    @property
    def intents(self) -> List[str]:
        return ["get_system_info", "get_cpu_usage", "get_memory_usage", "get_disk_usage"]

    @property
    def entities(self) -> List[str]:
        return []

    async def handle(self, intent: str, entities: Dict[str, Any], context: Dict[str, Any]) -> str:
        if intent == "get_system_info":
            info = {
                "OS": platform.system(),
                "Version": platform.version(),
                "Machine": platform.machine(),
                "Processor": platform.processor(),
            }
            return f"You're running {info['OS']} ({info['Version']}) on a {info['Machine']} processor: {info['Processor']}."
        
        elif intent == "get_cpu_usage":
            try:
                usage = psutil.cpu_percent(interval=1)
                return f"Current CPU usage is {usage}%."
            except:
                return "I couldn't retrieve CPU usage. The psutil library might not be installed."
        
        elif intent == "get_memory_usage":
            try:
                mem = psutil.virtual_memory()
                return f"Memory usage: {mem.percent}% (Used: {mem.used // (1024**3)} GB / Total: {mem.total // (1024**3)} GB)."
            except:
                return "I couldn't retrieve memory information."
        
        elif intent == "get_disk_usage":
            try:
                disk = psutil.disk_usage('/')
                return f"Disk usage: {disk.percent}% (Used: {disk.used // (1024**3)} GB / Total: {disk.total // (1024**3)} GB)."
            except:
                return "I couldn't retrieve disk information."
        
        return "I can provide system info, CPU, memory, or disk usage. Just ask!"
