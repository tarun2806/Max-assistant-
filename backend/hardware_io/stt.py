import os
import subprocess
import logging
import time
import numpy as np
from typing import Optional, Generator, List, Dict, Any
from faster_whisper import WhisperModel
from core.config import MODELS_DIR

logger = logging.getLogger("IO_STT")

class STTEngine:
    """
    MAX OS Buffered/Segmented STT Engine (Faster-Whisper local CPU int8).
    Note: transcribes completed files or numpy audio buffers, not live partial streams.
    """
    def __init__(self, model_size="base", language: Optional[str] = None):
        self.model_size = model_size
        self.language = language
        self.model = None
        # Lazy Load: Do NOT load in __init__

    def load_model(self):
        if self.model:
            return
        try:
            logger.info("STT Engine: Loading Whisper %s (Lazy)...", self.model_size)
            self.model = WhisperModel(
                self.model_size,
                device="cpu",
                compute_type="int8",
                download_root=str(MODELS_DIR / "whisper"),
                local_files_only=True,
            )
            logger.info("STT Engine: Model Loaded.")
        except Exception as e:
            logger.error("STT Engine Load Failed: %s", e)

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
        """Yields finalized text segments from a completed audio file."""
        if not audio_path or not os.path.exists(audio_path) or os.path.getsize(audio_path) == 0:
            return
        self.load_model()
        if not self.model:
            return

        # FFmpeg Normalization
        wav_path = f"{audio_path}.normalized.wav"
        try:
            subprocess.run([
                "ffmpeg", "-y", "-i", audio_path,
                "-ar", "16000", "-ac", "1",
                "-filter:a", "volume=2.0",
                wav_path
            ], check=True, capture_output=True, timeout=30)

            segments, _ = self.model.transcribe(
                wav_path,
                beam_size=5,
                language=self.language,
                vad_filter=True,
                vad_parameters=dict(min_silence_duration_ms=500),
                condition_on_previous_text=False,
                initial_prompt="Hello MAX, command."
            )

            for segment in segments:
                text = segment.text.strip()
                if text:
                    logger.info("STT Segment (%.1fs - %.1fs)", segment.start, segment.end)
                    yield text

        except Exception as e:
            logger.error("STT Transcription Failure: %s", type(e).__name__)
        finally:
            if os.path.exists(wav_path):
                try:
                    os.remove(wav_path)
                except OSError:
                    pass

    def process_chunks(self, audio_data: np.ndarray, sample_rate: int = 16000) -> str:
        """Processes a raw numpy PCM audio buffer."""
        if audio_data is None or getattr(audio_data, "size", 0) == 0:
            return ""
        self.load_model()
        if not self.model:
            return ""

        try:
            segments, _ = self.model.transcribe(
                audio_data,
                beam_size=1,
                language=self.language,
                vad_filter=True
            )
            return " ".join(s.text for s in segments).strip()
        except Exception as e:
            logger.error("STT chunk processing failed: %s", type(e).__name__)
            return ""
