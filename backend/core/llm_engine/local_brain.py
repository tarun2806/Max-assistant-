import logging
import re
from typing import Dict, Any, List

logger = logging.getLogger("MAX_BRAIN")

class MaxBrain:
    """
    MAX BRAIN: Specialized Neural Engine for fast Local OS Operations.
    Replaces Ollama for command execution.
    """
    def __init__(self):
        self.name = "MAX_BRAIN_V1"
        logger.info(f"🧠 Max Brain ({self.name}): Online & Ready.")

    async def classify_intent(self, text: str) -> str:
        """
        Fast, regex/heuristic-based intent classification.
        Much faster than an LLM call.
        """
        text = text.lower()
        
        # System / OS Commands
        if any(w in text for w in ["camera", "vision", "see", "look"]):
            return "CAMERA_CONTROL"
        if any(w in text for w in ["open", "launch", "start", "run"]):
            return "OPEN_APP"
        if any(w in text for w in ["close", "quit", "exit", "kill"]):
            return "CLOSE_APP"
        if any(w in text for w in ["search", "google", "find"]):
            return "WEB_SEARCH"
        if any(w in text for w in ["generate image", "create image", "draw", "paint", "make a picture"]):
            return "GENERATE_IMAGE"
        if any(w in text for w in ["presentation", "slides", "pptx", "powerpoint", "deck"]):
            return "CREATE_PRESENTATION"
        if any(w in text for w in ["predict", "prediction", "what next", "user stats"]):
            return "ML_PREDICTION"
        if any(w in text for w in ["disable analytics", "stop tracking", "opt out", "no ml"]):
            return "DISABLE_ANALYTICS"
        if any(w in text for w in ["diagnose", "system health", "status report", "self check"]):
            return "SYSTEM_DIAGNOSIS"
            
        # Fallback to Reasoning if no direct command found
        return "GENERAL_REASONING"

    async def execute_command(self, intent: str, text: str) -> Dict[str, Any]:
        """
        Extracts parameters for the command instantly.
        """
        text = text.lower()
        
        if intent == "CAMERA_CONTROL":
            if any(w in text for w in ["on", "enable", "start", "activate"]):
                return {"action": "on"}
            return {"action": "off"}
            
        if intent == "OPEN_APP":
            app = text.replace("open ", "").replace("launch ", "").replace("start ", "").strip()
            return {"app_name": app}

        if intent == "GENERATE_IMAGE":
             # Simple heuristic prompt extraction
             prompt = text
             for prefix in ["generate image of", "create image of", "draw a", "make a picture of", "paint", "draw"]:
                 if prefix in text:
                     prompt = text.split(prefix)[-1].strip()
             return {"prompt": prompt}

        if intent == "CREATE_PRESENTATION":
             topic = text
             for prefix in ["presentation on", "slides about", "deck for", "presentation about"]:
                 if prefix in text:
                     topic = text.split(prefix)[-1].strip()
             return {"topic": topic}

        return {}
