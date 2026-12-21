import logging
import asyncio
from typing import Dict, Any
from core.agent_bus import AgentBus
from core.capabilities import capability_manager
from core.image_gen_adapter import ImageGenAdapter

logger = logging.getLogger("IMAGE_GEN_AGENT")

class ImageGenerationAgent:
    """
    MAX OS Image Generation Agent
    Responsibility: Handle image generation requests asynchronously.
    """
    def __init__(self, bus: AgentBus):
        self.bus = bus
        self.adapter = ImageGenAdapter()
        
        # Subscribe
        self.bus.subscribe("GENERATE_IMAGE", self.handle_generation_request)
        
        # Register Capability
        # Register Capability
        capability_manager.register(
            skill_id="generate_image",
            description="Create visual art or images based on a description.",
            parameters={"prompt": "Description of image", "style": "Artistic style"},
            internal_event="GENERATE_IMAGE"
        )
        logger.info("🎨 ImageGenerationAgent: Online.")

    async def handle_capability_call(self, params: Dict[str, Any]):
        """Direct capability handler."""
        # Emulating a bus request for consistency
        await self.handle_generation_request(params)
        return "Image generation started."

    async def handle_generation_request(self, payload: Dict[str, Any]):
        """Handles bus events for image generation."""
        prompt = payload.get("prompt")
        style = payload.get("style", "cinematic")
        req_id = payload.get("request_id")
        
        if not prompt:
            return

        logger.info(f"🎨 Generating: '{prompt}' ({style})")
        
        # 1. Emit Progress: Start
        self.bus.emit("RESPONSE_STREAM", {
            "chunk": "\n(Initializing Creative Matrix...)\n", 
            "request_id": req_id
        })
        self.bus.emit("IMAGE_GENERATION_START", {"prompt": prompt, "request_id": req_id})
        
        # 2. Run Generation (in thread to avoid blocking loop)
        loop = asyncio.get_running_loop()
        image_path = await loop.run_in_executor(
            None, 
            self.adapter.generate, 
            prompt, style
        )
        
        # 3. Emit Result or Failure
        if image_path:
            self.bus.emit("IMAGE_GENERATION_COMPLETE", {
                "path": image_path,
                "prompt": prompt,
                "request_id": req_id
            })
            
            # Speak confirmation
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"I have generated the image for '{prompt}', Sir. It is saved to your gallery.",
                "request_id": req_id,
                "image_path": image_path # UI can pick this up
            })
        else:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "I encountered an error while synthesizing the image, Sir.",
                "request_id": req_id,
                "error": True
            })

    def heartbeat(self):
        pass
