import requests
import logging
import os
import urllib.parse
from typing import Dict, Any
from core.agent_bus import AgentBus

from core.capabilities import capability_manager

logger = logging.getLogger("IMAGE_GEN_SKILL")

class ImageGenSkill:
    """
    MAX OS v4.5 Image Generation Skill
    Responsibility: Create visual content dynamically using Pollinations.ai.
    """
    def __init__(self, bus: AgentBus):
        self.bus = bus
        self.bus.subscribe("GENERATE_IMAGE", self.handle_generate)
        
        # 🧩 Register Strategic Capabilities
        capability_manager.register(
            "generate_image",
            "Generates a creative image from a text descriptions.",
            {"prompt": "Detailed description of the image to create"},
            "GENERATE_IMAGE"
        )

    def handle_generate(self, payload: Dict[str, Any]):
        prompt = payload.get("prompt")
        if not prompt: return

        request_id = payload.get("request_id")

        logger.info("ImageGenSkill: external image generation disabled (immutable local_only policy).")
        self.bus.emit("AGENT_RESPONSE_COMPLETE", {
            "text": "Image generation is unavailable offline. No external request was made.",
            "error": "offline_unavailable",
            "request_id": request_id,
        })
        return
