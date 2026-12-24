import json
import logging
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional

from core.config import MODELS_DIR

logger = logging.getLogger("WAKE_WORD")


@dataclass(frozen=True)
class WakeWordStatus:
    engine: str
    phrase: str
    available: bool
    reason: str
    local_only: bool = True


class WakeWordEngine(ABC):
    """
    Interface for genuine local phrase wake-word detection (e.g. "Hey MAX").
    Energy-threshold triggers must NEVER masquerade as wake-word engines.
    """

    def __init__(self, phrase: str = "hey max", sensitivity: float = 0.5):
        self.phrase = phrase.strip().lower()
        self.sensitivity = min(max(float(sensitivity), 0.0), 1.0)

    @abstractmethod
    def status(self) -> WakeWordStatus:
        """Reports honest availability status without fabricating readiness."""

    @abstractmethod
    def process_frame(self, pcm_bytes: bytes) -> bool:
        """Processes a PCM16 16kHz mono frame. Returns True only on wake-phrase match."""

    def reset(self) -> None:
        """Resets internal recognizer state between sessions."""

    def close(self) -> None:
        """Releases any native model/engine resources."""


class DisabledWakeWordEngine(WakeWordEngine):
    """Explicit no-op engine used when always-listening wake-word is disabled."""

    def status(self) -> WakeWordStatus:
        return WakeWordStatus(
            engine="disabled",
            phrase=self.phrase,
            available=False,
            reason="Wake-word listening is disabled by configuration or user setting.",
        )

    def process_frame(self, pcm_bytes: bytes) -> bool:
        return False


class PorcupineWakeWordEngine(WakeWordEngine):
    """
    Local Picovoice Porcupine adapter for custom "Hey MAX" keyword (.ppn) models.
    Never uploads audio to the cloud and never downloads models automatically.
    """

    def __init__(
        self,
        phrase: str = "hey max",
        sensitivity: float = 0.5,
        access_key: Optional[str] = None,
        keyword_path: Optional[str] = None,
    ):
        super().__init__(phrase=phrase, sensitivity=sensitivity)
        self.access_key = access_key if access_key is not None else os.getenv("PICOVOICE_ACCESS_KEY")
        self.keyword_path = keyword_path or os.getenv("MAX_WAKE_WORD_PPN_PATH")
        self._porcupine = None
        self._load_error: Optional[str] = None

        if not self.access_key:
            self._load_error = "PICOVOICE_ACCESS_KEY is not configured."
        elif not self.keyword_path or not os.path.exists(self.keyword_path):
            self._load_error = "Custom 'Hey MAX' Porcupine keyword model (.ppn) file is missing."

    def status(self) -> WakeWordStatus:
        if self._porcupine is not None:
            return WakeWordStatus(
                engine="porcupine",
                phrase=self.phrase,
                available=True,
                reason="Porcupine engine initialized locally.",
            )
        return WakeWordStatus(
            engine="porcupine",
            phrase=self.phrase,
            available=False,
            reason=self._load_error or "Porcupine engine not initialized.",
        )

    def process_frame(self, pcm_bytes: bytes) -> bool:
        if self._porcupine is None:
            return False
        import struct
        count = len(pcm_bytes) // 2
        if count <= 0:
            return False
        pcm = struct.unpack(f"<{count}h", pcm_bytes[: count * 2])
        result = self._porcupine.process(pcm)
        return result >= 0

    def close(self) -> None:
        if self._porcupine is not None:
            try:
                self._porcupine.delete()
            except Exception:
                pass
            self._porcupine = None


class VoskWakeWordEngine(WakeWordEngine):
    """
    Local offline Vosk grammar-based wake-word adapter for "Hey MAX".
    Uses the bundled local model at models/vosk-small when the `vosk` package
    is installed. Reports unavailable honestly if the dependency or model is absent.
    """

    def __init__(
        self,
        phrase: str = "hey max",
        sensitivity: float = 0.5,
        model_path: Optional[str] = None,
        sample_rate: int = 16000,
        phrases: Optional[tuple[str, ...]] = None,
    ):
        super().__init__(phrase=phrase, sensitivity=sensitivity)
        default_phrases = (self.phrase, "hi max") if self.phrase == "hey max" else (self.phrase,)
        self.phrases = tuple(dict.fromkeys(p.strip().lower() for p in (phrases or default_phrases) if p.strip()))
        self.model_path = model_path or str(MODELS_DIR / "vosk-small")
        self.sample_rate = sample_rate
        self._recognizer = None
        self._load_error: Optional[str] = None

        if not os.path.isdir(self.model_path):
            self._load_error = f"Local Vosk model directory not found: {self.model_path}"
            return

        try:
            import vosk  # type: ignore[import-not-found]
            model = vosk.Model(self.model_path)
            grammar = json.dumps([*self.phrases, "[unk]"])
            self._recognizer = vosk.KaldiRecognizer(model, self.sample_rate, grammar)
        except ImportError:
            self._load_error = "Python package 'vosk' is not installed."
        except Exception as exc:
            self._load_error = f"Failed to initialize Vosk wake-word engine: {type(exc).__name__}"

    def status(self) -> WakeWordStatus:
        if self._recognizer is not None:
            return WakeWordStatus(
                engine="vosk",
                phrase=self.phrase,
                available=True,
                reason="Vosk offline grammar wake-word recognizer ready.",
            )
        return WakeWordStatus(
            engine="vosk",
            phrase=self.phrase,
            available=False,
            reason=self._load_error or "Vosk engine unavailable.",
        )

    def _matches_phrase(self, text: str) -> bool:
        cleaned = (text or "").strip().lower()
        padded = f" {cleaned} "
        return any(cleaned == p or f" {p} " in padded for p in self.phrases)

    def process_frame(self, pcm_bytes: bytes) -> bool:
        if self._recognizer is None or not pcm_bytes:
            return False
        if self._recognizer.AcceptWaveform(pcm_bytes):
            payload = json.loads(self._recognizer.Result() or "{}")
            return self._matches_phrase(payload.get("text", ""))
        partial = json.loads(self._recognizer.PartialResult() or "{}")
        return self._matches_phrase(partial.get("partial", ""))

    def reset(self) -> None:
        if self._recognizer is not None:
            try:
                self._recognizer.Reset()
            except Exception:
                pass

    def close(self) -> None:
        self._recognizer = None
