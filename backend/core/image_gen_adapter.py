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
        Generates an image and saves it to disk.
        Strictly enforces offline-only policy: never calls external APIs
        when MAX is in local_only mode or without explicit online opt-in.
        """
        from core.config import load_settings
        settings = load_settings(load_dotenv_file=False)
        if not settings.is_cloud_allowed() or not allow_online:
            logger.info("ImageGenAdapter: external image generation blocked (local_only / not explicitly permitted).")
            return None

        try:
            # Pollinations.ai simple API (online opt-in only)
            safe_prompt = requests.utils.quote(f"{prompt}, {style} style, high quality, 8k")
            url = f"https://image.pollinations.ai/prompt/{safe_prompt}?width={width}&height={height}&nologo=true"
            
            logger.info(f"🎨 Requesting Image from Pollinations: {prompt[:30]}...")
            
            response = requests.get(url, timeout=30)
            if response.status_code == 200:
                # Save file
                filename = f"gen_{int(time.time())}_{width}x{height}.jpg"
                filepath = os.path.join(self.output_dir, filename)
                
                with open(filepath, "wb") as f:
                    f.write(response.content)
                
                logger.info(f"✅ Image saved to: {filepath}")
                return os.path.abspath(filepath)
            else:
                logger.error(f"❌ Image Gen API Error: {response.status_code}")
                return None
                
        except Exception as e:
            logger.error(f"❌ Image Gen Failure: {e}")
            return None
