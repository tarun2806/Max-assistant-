from typing import List, Dict, Any
from .base import Skill

class SmartHomeSkill(Skill):
    def __init__(self):
        # Mock device state for demo
        self.devices = {
            "light": {"state": "off"},
            "fan": {"state": "off"},
            "ac": {"state": "off", "temp": 24},
            "wifi": {"state": "on"},
            "bluetooth": {"state": "on"},
        }

    @property
    def skill_name(self) -> str:
        return "smart_home"

    @property
    def description(self) -> str:
        return "Controls smart home devices."

    @property
    def intents(self) -> List[str]:
        return ["turn_on", "turn_off"]

    @property
    def entities(self) -> List[str]:
        return ["device"]

    async def handle(self, intent: str, entities: Dict[str, Any], context: Dict[str, Any]) -> str:
        raw_device_name = entities.get("device", "").lower().strip()
        
        # Simple fuzzy cleaner
        device_key = "unknown"
        for d in self.devices:
            if d in raw_device_name:
                device_key = d
                break
        
        # If no specific device is found, just echo back (Mock Behavior)
        label = raw_device_name if device_key == "unknown" else device_key

        if intent == "turn_on":
            if device_key in self.devices:
                self.devices[device_key]["state"] = "on"
            return f"Turning on {label}."
            
        elif intent == "turn_off":
            if device_key in self.devices:
                self.devices[device_key]["state"] = "off"
            return f"Turning off {label}."

        return "I'm not sure which device to control."
