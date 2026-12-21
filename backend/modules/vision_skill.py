import json
from typing import List, Dict, Any
from .base import Skill
from mcp_servers.vision.vision_server import vision_service

class VisionSkill(Skill):
    @property
    def skill_name(self) -> str:
        return "vision"

    @property
    def description(self) -> str:
        return "See the world through the camera (Light & Presence detection)."

    @property
    def entities(self) -> List[str]:
        return []

    @property
    def intents(self) -> List[str]:
        return ["analyze_surroundings", "check_light", "vision_reasoning"]

    async def handle(self, intent: str, entities: Dict[str, Any], context: Dict[str, Any]) -> str:
        if intent in self.intents:
            print(f"👁️ MAX OS: Engaging Neural Vision ({intent})...")
            data = vision_service.capture_and_analyze()
            
            if "error" in data:
                return f"Vision System Offline: {data['error']}"
            
            if intent == "vision_reasoning":
                # Return raw data as JSON string for LLM reasoning
                return json.dumps(data)
                
            brightness = data.get("report", "unknown")
            objects = ", ".join(data.get("detected_objects", []))
            
            if "nothing specific" in objects:
                return f"I see you clearly, but no other significant objects are in view. The room is {brightness}."
            
            return f"Thermal scan complete. I've identified: {objects}. The environment lighting is {brightness}."
            
        return "My visual processing is restricted to environmental analysis."
