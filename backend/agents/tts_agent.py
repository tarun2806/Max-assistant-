import logging
import subprocess
import threading
from collections import deque
from typing import Any, Dict, Optional

from core.agent_bus import AgentBus

logger = logging.getLogger("TTS_AGENT")


class TTSAgent:
    """
    MAX OS Speech Synthesis Agent.
    Tracks and stops ONLY MAX-owned speech processes (never invokes killall).
    """

    def __init__(
        self,
        bus: AgentBus,
        terminate_timeout_s: float = 1.5,
        voice: str = "Samantha",
        rate: Optional[int] = None,
    ):
        self.bus = bus
        self.terminate_timeout_s = terminate_timeout_s
        self.voice = voice
        self.rate = rate
        self._lock = threading.Lock()
        self.current_process: Optional[subprocess.Popen] = None
        self.spoken_ids = deque(maxlen=20)
        self._streamed_ids = deque(maxlen=20)
        self._speech_queue: deque = deque(maxlen=16)
        self._draining = False
        self._drain_gen = 0

        self.bus.subscribe("TTS_SPEAK_CHUNK", self.handle_speak_chunk)
        self.bus.subscribe("INTERACTION_FINAL", self.handle_speak)
        self.bus.subscribe("AUDIO_INPUT", self.handle_interrupt)
        self.bus.subscribe("STOP_OUTPUT", self.handle_interrupt)

    def _stop_owned_process(self, proc: subprocess.Popen) -> None:
        """Stops a single MAX-owned subprocess cleanly with timeout escalation."""
        try:
            if proc.poll() is not None:
                return
            proc.terminate()
            try:
                proc.wait(timeout=self.terminate_timeout_s)
            except subprocess.TimeoutExpired:
                logger.warning("TTS process did not exit in time; force killing owned PID.")
                proc.kill()
                proc.wait(timeout=self.terminate_timeout_s)
        except ProcessLookupError:
            pass
        except Exception as e:
            logger.warning("Error stopping owned TTS process: %s", e)

    def handle_interrupt(self, payload: Dict[str, Any]):
        """Barge-in: clear queued chunks and stop only the active MAX-owned speech process."""
        with self._lock:
            self._drain_gen += 1
            self._draining = False
            self._speech_queue.clear()
            proc = self.current_process
            self.current_process = None

        if proc is not None:
            self._stop_owned_process(proc)
            self.bus.emit("TTS_END", {})

    def handle_speak_chunk(self, payload: Dict[str, Any]):
        """Speaks a completed sentence immediately during LLM streaming without overlapping `say`."""
        text = (payload.get("text") or "").strip()
        if not text or text == "...":
            return
        req_id = payload.get("request_id")
        if req_id and req_id not in self._streamed_ids:
            self._streamed_ids.append(req_id)

        start_drainer = False
        gen = 0
        with self._lock:
            self._speech_queue.append((text, payload))
            if not self._draining and self.current_process is None:
                self._draining = True
                gen = self._drain_gen
                start_drainer = True
        if start_drainer:
            self.bus.executor.submit(self._drain_queue, gen)

    def _drain_queue(self, gen: int = 0):
        try:
            while True:
                with self._lock:
                    if gen != self._drain_gen or not self._speech_queue:
                        if gen == self._drain_gen:
                            self._draining = False
                        return
                    text, payload = self._speech_queue.popleft()
                req_id = payload.get("request_id")
                try:
                    self.bus.emit("TTS_START", {"request_id": req_id})
                    cmd = ["say", "-v", self.voice]
                    if self.rate is not None:
                        cmd.extend(["-r", str(int(self.rate))])
                    cmd.extend(["--", text])
                    proc = subprocess.Popen(cmd)
                    with self._lock:
                        if gen != self._drain_gen:
                            # Interrupted before process was registered; stop immediately
                            stale_proc = proc
                        else:
                            stale_proc = None
                            self.current_process = proc
                    if stale_proc is not None:
                        self._stop_owned_process(stale_proc)
                        return
                    proc.wait()
                    with self._lock:
                        if gen != self._drain_gen or self.current_process is not proc:
                            return
                        self.current_process = None
                        more = bool(self._speech_queue)
                    if not more:
                        self.bus.emit("TTS_END", {"request_id": req_id})
                except Exception as e:
                    logger.error("TTS chunk error: %s", e)
                    with self._lock:
                        if gen == self._drain_gen:
                            self.current_process = None
                            self._draining = False
                    self.bus.emit("TTS_END", {"request_id": req_id})
                    return
        finally:
            with self._lock:
                if gen == self._drain_gen:
                    self._draining = False

    def handle_speak(self, payload: Dict[str, Any]):
        text = payload.get("text")
        if not text or text.strip() == "...":
            return

        req_id = payload.get("request_id")
        if req_id and req_id in self._streamed_ids:
            # Already speaking/queued sentence-by-sentence; skip duplicate full utterance.
            return
        if req_id and req_id in self.spoken_ids:
            logger.info("TTS: Skipping duplicate speech for %s", req_id)
            return
        if req_id:
            self.spoken_ids.append(req_id)

        # Interrupt any previous MAX-owned speech
        self.handle_interrupt({})

        logger.info("TTS: Speaking response (length=%d).", len(text))

        try:
            self.bus.emit("TTS_START", {"request_id": req_id})
            cmd = ["say", "-v", self.voice]
            if self.rate is not None:
                cmd.extend(["-r", str(int(self.rate))])
            cmd.extend(["--", text])
            proc = subprocess.Popen(cmd)
            with self._lock:
                self.current_process = proc
            self.bus.executor.submit(self._wait_and_finish, proc, payload)
        except Exception as e:
            logger.error("TTS Error: %s", e)
            with self._lock:
                self.current_process = None
            self.bus.emit("TTS_END", {"request_id": req_id})

    def _wait_and_finish(self, process: subprocess.Popen, payload: Dict[str, Any]):
        """Waits for owned process completion; suppresses duplicate TTS_END if interrupted."""
        try:
            process.wait()
            with self._lock:
                if self.current_process is not process:
                    # Already cancelled by handle_interrupt
                    return
                self.current_process = None

            self.bus.emit("TTS_END", {"request_id": payload.get("request_id")})
            self.bus.emit("TASK_COMPLETED", {
                "plan_id": payload.get("plan_id"),
                "task_id": payload.get("task_id"),
                "request_id": payload.get("request_id"),
            })
        except Exception as e:
            logger.warning("TTS wait error: %s", e)

    def heartbeat(self):
        self.bus.emit("AGENT_HEARTBEAT", {"agent": "tts_agent"})
