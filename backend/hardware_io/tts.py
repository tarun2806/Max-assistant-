import logging
import subprocess
from typing import Optional

logger = logging.getLogger("IO_TTS")

class TTSEngine:
    """
    MAX OS v3.0 Text-to-Speech Engine
    Handles voice output via local system utilities or Piper.
    """
    def __init__(self, mode: str = "native"):
        self.mode = mode

    def speak(self, text: str):
        """Hardware execution of speech."""
        if not text:
            return
            
        logger.info(f"🔊 Speaking: {text}")
        
        try:
            if self.mode == "native":
                # macOS Native 'say' command
                subprocess.run(["say", "-v", "Samantha", text])
            else:
                # Placeholder for Piper-TTS or other engines
                pass
        except Exception as e:
            logger.error(f"❌ TTS Execution Failed: {e}")
