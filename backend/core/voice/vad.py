import math
import struct
from dataclasses import dataclass
from enum import Enum


class VADEvent(str, Enum):
    SILENCE = "silence"
    SPEECH_START = "speech_start"
    SPEECH_CONTINUE = "speech_continue"
    SPEECH_END = "speech_end"
    MAX_DURATION = "max_duration"


@dataclass(frozen=True)
class VADConfig:
    sample_rate: int = 16000
    energy_threshold: float = 500.0
    silence_duration_s: float = 0.8
    min_speech_frames: int = 2
    max_duration_s: float = 30.0
    noise_adaptation_alpha: float = 0.05


def compute_rms_int16(pcm_bytes: bytes) -> float:
    """Computes RMS amplitude for 16-bit signed little-endian PCM bytes."""
    if not pcm_bytes or len(pcm_bytes) < 2:
        return 0.0
    count = len(pcm_bytes) // 2
    usable = pcm_bytes[: count * 2]
    samples = struct.unpack(f"<{count}h", usable)
    sum_sq = sum(float(s) * float(s) for s in samples)
    return math.sqrt(sum_sq / count)


class VoiceActivityDetector:
    """
    Stateful Voice Activity Detector (NOT wake-word detection).
    Detects speech start/end boundaries with adaptive noise floor, trailing
    silence tolerance, and a bounded maximum utterance duration.
    """

    def __init__(self, config: VADConfig | None = None):
        self.config = config or VADConfig()
        self.in_speech = False
        self.noise_floor = 0.0
        self._speech_frames = 0
        self._silence_elapsed_s = 0.0
        self._speech_elapsed_s = 0.0

    def reset(self) -> None:
        self.in_speech = False
        self._speech_frames = 0
        self._silence_elapsed_s = 0.0
        self._speech_elapsed_s = 0.0

    def _effective_threshold(self) -> float:
        return max(self.config.energy_threshold, self.noise_floor * 2.5)

    def process_frame(self, pcm_bytes: bytes, frame_duration_s: float | None = None) -> VADEvent:
        """Processes a single PCM16 frame and returns its VAD transition event."""
        if not pcm_bytes or len(pcm_bytes) < 2:
            return VADEvent.SILENCE

        if frame_duration_s is None:
            num_samples = len(pcm_bytes) // 2
            frame_duration_s = num_samples / float(self.config.sample_rate)

        rms = compute_rms_int16(pcm_bytes)
        threshold = self._effective_threshold()
        is_voice = rms >= threshold

        if not self.in_speech:
            if is_voice:
                self._speech_frames += 1
                if self._speech_frames >= self.config.min_speech_frames:
                    self.in_speech = True
                    self._silence_elapsed_s = 0.0
                    self._speech_elapsed_s = frame_duration_s * self._speech_frames
                    return VADEvent.SPEECH_START
                return VADEvent.SILENCE
            # Adapt ambient noise floor slowly during silence
            self._speech_frames = 0
            alpha = self.config.noise_adaptation_alpha
            self.noise_floor = (1.0 - alpha) * self.noise_floor + alpha * rms
            return VADEvent.SILENCE

        # Currently inside a speech segment
        self._speech_elapsed_s += frame_duration_s
        if self._speech_elapsed_s >= self.config.max_duration_s:
            self.reset()
            return VADEvent.MAX_DURATION

        if is_voice:
            self._silence_elapsed_s = 0.0
            return VADEvent.SPEECH_CONTINUE

        self._silence_elapsed_s += frame_duration_s
        if self._silence_elapsed_s >= self.config.silence_duration_s:
            self.reset()
            return VADEvent.SPEECH_END

        return VADEvent.SPEECH_CONTINUE
