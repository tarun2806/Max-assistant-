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

        from core.config import load_settings
        settings = load_settings(load_dotenv_file=False)
        allow_online = bool(payload.get("allow_online", False))
        if not settings.is_cloud_allowed() or not allow_online:
            logger.info("ImageGenSkill: external image generation blocked by offline policy.")
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Image generation is unavailable offline. No external request was made.",
                "error": "offline_unavailable",
                "request_id": request_id,
            })
            return

        logger.info(f"🎨 ImageGen: Generating image for prompt: {prompt}")

        try:
            # Use Pollinations.ai for free, fast generation
            encoded_prompt = urllib.parse.quote(prompt)
            seed = payload.get("seed", 42)
            url = f"https://image.pollinations.ai/prompt/{encoded_prompt}?seed={seed}&width=1024&height=1024&nologo=true"
            
            response = requests.get(url, timeout=30)
            response.raise_for_status()

            # Save to a temporary or permanent location
            output_dir = os.path.expanduser("~/Pictures/MaxAssistant")
            os.makedirs(output_dir, exist_ok=True)
            filename = f"gen_{request_id or 'latest'}.jpg"
            file_path = os.path.join(output_dir, filename)
            
            with open(file_path, "wb") as f:
                f.write(response.content)

            logger.info(f"✅ ImageGen: Saved to {file_path}")

            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"I've generated the visual content for '{prompt}'. It's saved in your Pictures folder.",
                "data": {
                    "url": url,
                    "local_path": file_path
                },
                "request_id": request_id
            })

        except Exception as e:
            logger.error(f"❌ ImageGen Error: {e}")
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"I couldn't generate the image, Sir. Error: {str(e)}",
                "request_id": request_id
            })
