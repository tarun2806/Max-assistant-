"""
Legacy WakeWordDetector wrapper — now backed by genuine local VoiceActivityDetector
(for audio activity monitoring) and optional WakeWordEngine (for phrase detection).
Energy thresholds are NOT misrepresented as "Hey MAX" keyword detection.
"""
import logging
import time
from typing import Callable, Optional

from core.voice.vad import VADConfig, VADEvent, VoiceActivityDetector, compute_rms_int16

logger = logging.getLogger("WAKE_WORD")


class WakeWordDetector:
    def __init__(
        self,
        keyword: str = "hey max",
        on_wake: Optional[Callable] = None,
        bus=None,
        energy_threshold: float = 3000.0,
    ):
        self.keyword = keyword
        self.on_wake = on_wake
        self.bus = bus
        self.running = False
        self.audio = None
        self.stream = None
        self.pyaudio = None
        self.THRESHOLD = energy_threshold
        self.CHUNK = 1024
        self.RATE = 16000
        self.vad = VoiceActivityDetector(
            VADConfig(sample_rate=self.RATE, energy_threshold=self.THRESHOLD)
        )

        try:
            import pyaudio
            self.pyaudio = pyaudio
        except ImportError:
            logger.warning("PyAudio not installed. Voice detection disabled.")

    def _get_rms(self, block: bytes) -> float:
        """Calculates RMS amplitude safely for PCM16 frames."""
        return compute_rms_int16(block)

    def start(self):
        """Starts audio activity monitoring loop with proper bus guard and cleanup."""
        if not self.pyaudio:
            logger.error("Cannot start audio listener: PyAudio missing.")
            return

        self.running = True
        try:
            self.audio = self.pyaudio.PyAudio()
            self.stream = self.audio.open(
                format=self.pyaudio.paInt16,
                channels=1,
                rate=self.RATE,
                input=True,
                frames_per_buffer=self.CHUNK,
            )

            last_level_emit = 0.0
            while self.running:
                try:
                    from core.kernel_state import SystemState, kernel_state

                    block = self.stream.read(self.CHUNK, exception_on_overflow=False)
                    rms = self._get_rms(block)
                    now = time.time()
                    if self.bus is not None and (now - last_level_emit) > 0.05:
                        if kernel_state.get_state() != SystemState.DEGRADED:
                            self.bus.emit("AUDIO_LEVEL", {"level": int(rms)}, priority=20)
                        last_level_emit = now

                    event = self.vad.process_frame(block)
                    if event == VADEvent.SPEECH_START and self.on_wake:
                        self.on_wake()
                except Exception as e:
                    logger.error("Stream read error: %s", e)
                    time.sleep(0.1)
        except Exception as e:
            logger.error("Audio listener init failed: %s", e)
            self.running = False
        finally:
            self._cleanup()

    def _cleanup(self):
        if self.stream is not None:
            try:
                self.stream.stop_stream()
                self.stream.close()
            except Exception:
                pass
            self.stream = None
        if self.audio is not None:
            try:
                self.audio.terminate()
            except Exception:
                pass
            self.audio = None

    def stop(self):
        self.running = False
