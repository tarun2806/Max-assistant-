import requests
import os
import time
import logging
from typing import Optional

logger = logging.getLogger("IMAGE_GEN_ADAPTER")

class ImageGenAdapter:
    """
    MAX OS Image Generation Adapter
    Default: Pollinations.ai (Free, No Auth)
    Can be extended for DALL-E, Stability, or Local.
    """
    def __init__(self, output_dir: str = "backend/data/generated_images"):
        self.output_dir = output_dir
        if not os.path.exists(self.output_dir):
            os.makedirs(self.output_dir)

    def generate(
        self,
        prompt: str,
        style: str = "cinematic",
        width: int = 1024,
        height: int = 1024,
        allow_online: bool = False,
    ) -> Optional[str]:
        """
        External image generation is disabled by MAX's immutable local-only policy.
        Never sends prompts or makes outbound requests to external services.
        """
        logger.info("ImageGenAdapter: external image generation disabled (immutable local_only policy).")
        return None
