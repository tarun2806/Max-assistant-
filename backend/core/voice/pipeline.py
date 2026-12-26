from collections import deque
import logging
import threading
import time
from typing import Callable, Optional

import numpy as np

from core.voice.session import VoiceSessionController, VoiceState
from core.voice.vad import VADConfig, VADEvent, VoiceActivityDetector
from core.voice.wake_word import WakeWordEngine

logger = logging.getLogger("AUDIO_PIPELINE")


class AudioPipelineWorker:
    """
    Connects local audio input -> WakeWordEngine (Vosk) -> VAD -> bounded PCM buffer
    -> STTEngine -> VoiceSessionController -> Phase 3 TEXT_INPUT pipeline.

    Runs strictly on a dedicated background thread (never blocks AgentBus).
    Hardware stream opening is injectable for deterministic automated testing.
    """

    def __init__(
        self,
        controller: VoiceSessionController,
        wake_engine: WakeWordEngine,
        stt_engine,
        vad: Optional[VoiceActivityDetector] = None,
        sample_rate: int = 16000,
        chunk_frames: int = 1600,  # 100ms at 16kHz
        max_recording_bytes: int = 16000 * 2 * 30,  # 30s PCM16 mono
        stream_factory: Optional[Callable[[], object]] = None,
        unload_llm_fn: Optional[Callable[[], bool]] = None,
        resource_policy_fn: Optional[Callable[[], dict]] = None,
        input_device_index: Optional[int] = None,
        wake_cooldown_s: float = 1.5,
        pre_roll_frames: int = 3,
    ):
        self.controller = controller
        self.wake_engine = wake_engine
        self.stt = stt_engine
        self.vad = vad or VoiceActivityDetector(VADConfig(sample_rate=sample_rate))
        self.sample_rate = sample_rate
        self.chunk_frames = chunk_frames
        self.max_recording_bytes = max(chunk_frames * 2, int(max_recording_bytes))
        self._stream_factory = stream_factory
        self._unload_llm_fn = unload_llm_fn or self._default_unload_llm
        self._resource_policy_fn = resource_policy_fn or self._default_resource_policy
        self.input_device_index = input_device_index
        self.wake_cooldown_s = max(0.0, float(wake_cooldown_s))
        self.pre_roll_frames = max(0, min(10, int(pre_roll_frames)))
        self._last_wake_ts: float = 0.0

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._stream = None
        self._audio_ctx = None
        self.last_error: Optional[str] = None

    @staticmethod
    def _default_unload_llm() -> bool:
        try:
            from core.llm_engine.model_manager import get_local_model_manager
            return get_local_model_manager().unload()
        except Exception:
            return False

    @staticmethod
    def _default_resource_policy() -> dict:
        try:
            from core.llm_engine.model_manager import get_local_model_manager
            return get_local_model_manager().resource_policy()
        except Exception:
            return {"allow_inference": True, "reason": None}

    def _open_default_stream(self):
        try:
            import pyaudio
        except ImportError as exc:
            raise RuntimeError("PyAudio is not installed; microphone capture unavailable.") from exc
        audio = pyaudio.PyAudio()
        try:
            open_kwargs = {
                "format": pyaudio.paInt16,
                "channels": 1,
                "rate": self.sample_rate,
                "input": True,
                "frames_per_buffer": self.chunk_frames,
            }
            if self.input_device_index is not None:
                open_kwargs["input_device_index"] = int(self.input_device_index)
            stream = audio.open(**open_kwargs)
            self._audio_ctx = audio
            return stream
        except Exception as exc:
            try:
                audio.terminate()
            except Exception:
                pass
            raise RuntimeError(f"Microphone unavailable or permission denied: {exc}") from exc

    def _close_stream(self):
        if self._stream is not None:
            for fn_name in ("stop_stream", "close"):
                fn = getattr(self._stream, fn_name, None)
                if callable(fn):
                    try:
                        fn()
                    except Exception:
                        pass
            self._stream = None
        if self._audio_ctx is not None:
            try:
                self._audio_ctx.terminate()
            except Exception:
                pass
            self._audio_ctx = None

    def start(self) -> bool:
        """Starts local microphone capture thread idempotently."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return True
            if self.controller.muted:
                logger.info("AudioPipelineWorker: muted; not starting capture.")
                return False
            policy = self._resource_policy_fn() or {}
            if not policy.get("allow_inference", True):
                self.last_error = policy.get("reason") or "Paused due to thermal pressure."
                logger.warning("AudioPipelineWorker: paused (%s).", self.last_error)
                return False
            wake_status = self.wake_engine.status()
            if not wake_status.available:
                self.last_error = wake_status.reason
                logger.warning("AudioPipelineWorker: wake-word unavailable (%s).", wake_status.reason)
                return False

            self._stop_event.clear()
            self.last_error = None
            self._thread = threading.Thread(target=self._run_loop, name="AudioPipeline", daemon=True)
            self._thread.start()
            return True

    def stop(self, timeout: float = 2.0) -> bool:
        """Stops capture, joins worker thread, releases audio stream and wake-word engine."""
        self._stop_event.set()
        with self._lock:
            thread = self._thread
        stopped = True
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)
            stopped = not thread.is_alive()
        with self._lock:
            if stopped:
                self._thread = None
        self._close_stream()
        self.wake_engine.close()
        self.controller.stop()
        return stopped

    def is_running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def process_single_utterance(self, pcm_frames: list[bytes]) -> Optional[str]:
        """
        Deterministic single-pass processing helper for testing and buffered handoff:
        wake-word -> VAD -> bounded PCM buffer -> STT -> VoiceSessionController.
        """
        if self._stop_event.is_set() or self.controller.muted:
            return None

        activated = False
        buffer = bytearray()
        self.vad.reset()

        for frame in pcm_frames:
            if self._stop_event.is_set() or self.controller.muted:
                return None

            if not activated:
                if self.wake_engine.process_frame(frame):
                    activated = True
                    self.controller.on_wake_detected()
                    self.controller.start_recording()
                continue

            if len(buffer) + len(frame) <= self.max_recording_bytes:
                buffer.extend(frame)
            else:
                break

            ev = self.vad.process_frame(frame)
            if ev in (VADEvent.SPEECH_END, VADEvent.MAX_DURATION):
                break

        if not activated or not buffer:
            return None

        return self._transcribe_and_submit(bytes(buffer))

    def _transcribe_and_submit(self, pcm_bytes: bytes) -> Optional[str]:
        if self._stop_event.is_set() or self.controller.muted:
            return None
        policy = self._resource_policy_fn() or {}
        if not policy.get("allow_inference", True):
            self.last_error = policy.get("reason") or "Transcription paused due to thermal pressure."
            self.controller.transition(VoiceState.IDLE, reason="thermal_pause")
            return None
        # Coordinate memory: avoid keeping local LLM resident while running STT.
        try:
            self._unload_llm_fn()
        except Exception:
            pass
        try:
            self.controller.transition(VoiceState.TRANSCRIBING, reason="stt_started")
            samples = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
            transcript = (self.stt.process_chunks(samples, sample_rate=self.sample_rate) or "").strip()
            if not transcript:
                self.controller.transition(VoiceState.IDLE, reason="empty_transcript")
                return None
            self.controller.submit_transcript(transcript)
            return transcript
        except Exception as exc:
            self.last_error = str(exc)
            logger.error("AudioPipeline transcription error: %s", type(exc).__name__)
            self.controller.recover_from_error(f"STT error: {type(exc).__name__}")
            return None
        finally:
            # Release STT weights immediately after utterance so LLM/TTS have full RAM headroom.
            unload_stt = getattr(self.stt, "unload", None)
            if callable(unload_stt):
                try:
                    unload_stt()
                except Exception:
                    pass

    def _run_loop(self):
        try:
            factory = self._stream_factory or self._open_default_stream
            self._stream = factory()
            self.controller.start_wake_listening()
        except Exception as exc:
            self.last_error = str(exc)
            logger.error("AudioPipeline failed to open microphone: %s", exc)
            self.controller.recover_from_error(str(exc))
            return

        recording = False
        buffer = bytearray()
        pre_roll: deque[bytes] = deque(maxlen=self.pre_roll_frames)

        try:
            while not self._stop_event.is_set():
                if self.controller.muted:
                    recording = False
                    buffer.clear()
                    pre_roll.clear()
                    time.sleep(0.05)
                    continue

                frame = self._stream.read(self.chunk_frames, exception_on_overflow=False)
                if not frame:
                    time.sleep(0.02)
                    continue

                if not recording:
                    if self.pre_roll_frames > 0:
                        pre_roll.append(frame)
                    if self.wake_engine.process_frame(frame):
                        now = time.monotonic()
                        if self._last_wake_ts > 0.0 and (now - self._last_wake_ts) < self.wake_cooldown_s:
                            self.wake_engine.reset()
                            continue
                        self._last_wake_ts = now
                        self.wake_engine.reset()
                        self.vad.reset()
                        buffer.clear()
                        for prior in pre_roll:
                            if len(buffer) + len(prior) <= self.max_recording_bytes:
                                buffer.extend(prior)
                        pre_roll.clear()
                        recording = True
                        self.controller.on_wake_detected()
                        self.controller.start_recording()
                    continue

                if len(buffer) + len(frame) <= self.max_recording_bytes:
                    buffer.extend(frame)
                    ev = self.vad.process_frame(frame)
                else:
                    ev = VADEvent.MAX_DURATION

                if ev in (VADEvent.SPEECH_END, VADEvent.MAX_DURATION):
                    pcm_snapshot = bytes(buffer)
                    buffer.clear()
                    recording = False
                    self._transcribe_and_submit(pcm_snapshot)
                    if not self._stop_event.is_set() and not self.controller.muted:
                        if self.controller.state == VoiceState.IDLE:
                            self.controller.start_wake_listening()
        except Exception as exc:
            self.last_error = str(exc)
            logger.error("AudioPipeline runtime error: %s", exc)
            self.controller.recover_from_error(f"Audio stream error: {type(exc).__name__}")
        finally:
            self._close_stream()
            self.wake_engine.reset()
