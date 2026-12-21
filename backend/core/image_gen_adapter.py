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

    def generate(self, prompt: str, style: str = "cinematic", width: int = 1024, height: int = 1024) -> Optional[str]:
        """
        Generates an image and performs a save to disk.
        Returns: Absolute path to the saved image or None.
        """
        try:
            # Pollinations.ai simple API
            # Encode prompt for URL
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
