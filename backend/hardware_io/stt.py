import os
import subprocess
import logging
import time
import numpy as np
from typing import Optional, Generator, List, Dict, Any
from faster_whisper import WhisperModel

logger = logging.getLogger("IO_STT")

class STTEngine:
    """
    MAX OS v4.0 Streaming STT Engine
    Responsibility: Faster-Whisper orchestration with segment-yielding.
    """
    def __init__(self, model_size="base"):
        self.model_size = model_size
        self.model = None
        # Lazy Load: Do NOT load in __init__

    def load_model(self):
        if self.model: return
        try:
            logger.info(f"⏳ STT Engine: Loading Whisper {self.model_size} (Lazy)...")
            self.model = WhisperModel(
                self.model_size, 
                device="cpu", 
                compute_type="int8", 
                download_root="./models/whisper"
            )
            logger.info("✅ STT Engine: Model Loaded.")
        except Exception as e:
            logger.error(f"❌ STT Engine Load Failed: {e}")

    def unload_model(self):
        if self.model:
            del self.model
            self.model = None
            import gc
            gc.collect()
            logger.info("💤 STT Engine: Model Unloaded to save resources.")

    def transcribe(self, audio_path: str) -> str:
        """Traditional blocking transcription for backward compatibility."""
        self.load_model() # Ensure loaded
        results = list(self.transcribe_stream(audio_path))
        return " ".join(results).strip()

    def transcribe_stream(self, audio_path: str) -> Generator[str, None, None]:
        """
        Yields text segments as they are finalized by the neural model.
        Supports real-time reflex awareness.
        """
        if not self.model or not os.path.exists(audio_path):
            return

        # FFmpeg Normalization
        wav_path = f"{audio_path}.normalized.wav"
        try:
            subprocess.run([
                "ffmpeg", "-y", "-i", audio_path, 
                "-ar", "16000", "-ac", "1", 
                "-filter:a", "volume=2.0",
                wav_path
            ], check=True, capture_output=True)
            
            segments, _ = self.model.transcribe(
                wav_path, 
                beam_size=5, 
                vad_filter=True, # Enable VAD for segment precision
                vad_parameters=dict(min_silence_duration_ms=500),
                condition_on_previous_text=False,
                initial_prompt="Hello MAX, command."
            )

            for segment in segments:
                text = segment.text.strip()
                if text:
                    logger.info(f"🎙️ STT Segment: '{text}' ({segment.start:.1f}s - {segment.end:.1f}s)")
                    yield text

        except Exception as e:
            logger.error(f"❌ Streaming Transcription Failure: {e}")
        finally:
            if os.path.exists(wav_path):
                os.remove(wav_path)

    def process_chunks(self, audio_data: np.ndarray, sample_rate: int = 16000) -> str:
        """
        Directly process raw numpy audio data (used for Always-On mic).
        """
        if not self.model: return ""
        
        try:
            segments, _ = self.model.transcribe(
                audio_data,
                beam_size=1, # Fast path
                vad_filter=True
            )
            return " ".join(s.text for s in segments).strip()
        except Exception as e:
             logger.error(f"❌ Chunk processing failed: {e}")
             return ""
