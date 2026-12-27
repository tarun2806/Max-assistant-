import logging
import subprocess
import threading
import uuid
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
        task_engine=None,
    ):
        self.bus = bus
        self.terminate_timeout_s = terminate_timeout_s
        self.voice = voice
        self.rate = rate
        self._task_engine = task_engine
        self._lock = threading.Lock()
        self.current_process: Optional[subprocess.Popen] = None
        self._current_owner: Optional[tuple] = None  # (task_id, session_id, generation, dispatch_id)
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
        """Barge-in: clear queued chunks and stop only the matching MAX-owned speech process."""
        target_task_id = payload.get("task_id") if isinstance(payload, dict) else None
        with self._lock:
            if target_task_id is not None:
                if self._current_owner is None or self._current_owner[0] != str(target_task_id):
                    # Task-specific cancellation MUST NOT kill ordinary speech or another task's process
                    return
            self._drain_gen += 1
            self._draining = False
            self._speech_queue.clear()
            proc = self.current_process
            self.current_process = None
            self._current_owner = None

        if proc is not None:
            self._stop_owned_process(proc)
            self.bus.emit("TTS_END", {})

    def shutdown(self) -> None:
        """Idempotently terminates and reaps any owned TTS subprocess."""
        self.handle_interrupt({})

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

    def _can_speak_task_payload(self, payload: Dict[str, Any]) -> bool:
        """
        Single ownership check for task-associated speech.
        - Ordinary non-task speech (no task_id) is always allowed.
        - Explicit cancellation notices are allowed.
        - Task-associated speech fails closed if task_generation/session_id is missing
          or if the owning engine reports the task cancelled/superseded.
        """
        meta = payload.get("payload") if isinstance(payload.get("payload"), dict) else payload
        task_id = meta.get("task_id") or payload.get("task_id")
        if not task_id:
            return True
        if meta.get("cancelled") or payload.get("cancelled"):
            return True
        gen = meta.get("task_generation") if "task_generation" in meta else payload.get("task_generation")
        sid = meta.get("task_session_id") or meta.get("session_id") or payload.get("task_session_id") or payload.get("session_id") or ""
        if gen is None or isinstance(gen, bool) or not isinstance(gen, int):
            return False
        try:
            engine = self._task_engine
            if engine is None:
                from core.tasks import get_task_engine
                engine = get_task_engine()
            return bool(engine.can_publish_task_result(str(task_id), session_id=str(sid), generation=gen))
        except Exception:
            return False

    def _reserve_task_dispatch(self, payload: Dict[str, Any]):
        """
        Reserves a single-use TTS dispatch token bound to (task_id, session_id, generation).
        Returns:
          - ("non_task", None, None, None) for ordinary non-task or explicit cancellation speech
          - (dispatch_id, task_id, session_id, gen) for authorized task-associated speech
          - None when metadata is invalid or ownership has been lost
        """
        meta = payload.get("payload") if isinstance(payload.get("payload"), dict) else payload
        task_id = meta.get("task_id") or payload.get("task_id")
        if not task_id:
            return ("non_task", None, None, None)
        if meta.get("cancelled") or payload.get("cancelled"):
            return ("non_task", None, None, None)
        gen = meta.get("task_generation") if "task_generation" in meta else payload.get("task_generation")
        sid = str(meta.get("task_session_id") or meta.get("session_id") or payload.get("task_session_id") or payload.get("session_id") or "")
        if gen is None or isinstance(gen, bool) or not isinstance(gen, int):
            return None
        try:
            engine = self._task_engine
            if engine is None:
                from core.tasks import get_task_engine
                engine = get_task_engine()
            dispatch_id = f"tts_{uuid.uuid4().hex}"
            if engine.reserve_tts_dispatch(str(task_id), sid, gen, dispatch_id):
                return (dispatch_id, str(task_id), sid, gen)
            return None
        except Exception:
            return None

    def _consume_task_dispatch(self, reservation) -> bool:
        if reservation is None:
            return False
        dispatch_id, task_id, sid, gen = reservation
        if dispatch_id == "non_task":
            return True
        try:
            engine = self._task_engine
            if engine is None:
                from core.tasks import get_task_engine
                engine = get_task_engine()
            return bool(engine.consume_tts_dispatch(dispatch_id, task_id, sid, gen))
        except Exception:
            return False

    def _launch_with_reservation(self, reservation, cmd, *, expected_drain_gen: Optional[int] = None):
        """
        Atomically consumes reservation, creates subprocess.Popen, and registers
        current_process + _current_owner inside the SAME callback while engine._lock
        is held (strict lock order: engine._lock -> tts._lock).
        """
        if reservation is None:
            return False, None
        dispatch_id, task_id, sid, gen = reservation

        def _launch_and_register():
            proc = subprocess.Popen(cmd)
            with self._lock:
                if expected_drain_gen is not None and expected_drain_gen != self._drain_gen:
                    return proc
                self.current_process = proc
                self._current_owner = (
                    (task_id, sid, gen, dispatch_id)
                    if dispatch_id != "non_task"
                    else None
                )
            return proc

        if dispatch_id == "non_task":
            return True, _launch_and_register()
        try:
            engine = self._task_engine
            if engine is None:
                from core.tasks import get_task_engine
                engine = get_task_engine()
            return engine.launch_tts_if_current(
                dispatch_id,
                task_id,
                sid,
                gen,
                launch=_launch_and_register,
            )
        except Exception:
            return False, None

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
                reservation = self._reserve_task_dispatch(payload)
                if reservation is None:
                    logger.info("TTSAgent: Dropping stale/invalid queued task speech.")
                    continue
                try:
                    cmd = ["say", "-v", self.voice]
                    if self.rate is not None:
                        cmd.extend(["-r", str(int(self.rate))])
                    cmd.extend(["--", text])
                    launched, proc = self._launch_with_reservation(reservation, cmd, expected_drain_gen=gen)
                    if not launched or proc is None:
                        logger.info("TTSAgent: Dropping cancelled/superseded queued task speech at launch gate.")
                        continue
                    with self._lock:
                        if gen != self._drain_gen or self.current_process is not proc:
                            stale_proc = proc
                        else:
                            stale_proc = None
                    if stale_proc is not None:
                        self._stop_owned_process(stale_proc)
                        return
                    self.bus.emit("TTS_START", {"request_id": req_id})
                    proc.wait()
                    with self._lock:
                        if gen != self._drain_gen or self.current_process is not proc:
                            return
                        self.current_process = None
                        self._current_owner = None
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
        reservation = self._reserve_task_dispatch(payload)
        if reservation is None:
            logger.info("TTSAgent: Dropping stale/invalid task speech on INTERACTION_FINAL.")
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
            cmd = ["say", "-v", self.voice]
            if self.rate is not None:
                cmd.extend(["-r", str(int(self.rate))])
            cmd.extend(["--", text])
            launched, proc = self._launch_with_reservation(reservation, cmd)
            if not launched or proc is None:
                logger.info("TTSAgent: Dropping cancelled/superseded task speech at launch gate.")
                return
            self.bus.emit("TTS_START", {"request_id": req_id})
            self.bus.executor.submit(self._wait_and_finish, proc, payload)
        except Exception as e:
            logger.error("TTS Error: %s", e)
            with self._lock:
                self.current_process = None
                self._current_owner = None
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
                self._current_owner = None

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
