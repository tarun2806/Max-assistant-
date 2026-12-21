import logging
import subprocess
from typing import Dict, Any
from core.agent_bus import AgentBus

logger = logging.getLogger("TTS_AGENT")

class TTSAgent:
    """
    MAX OS v3.0 Speech Synthesis Agent
    Strict Rule: Speaks only after UI_TEXT is emitted.
    """
    def __init__(self, bus: AgentBus):
        self.bus = bus
        self.current_process = None
        self.bus.subscribe("INTERACTION_FINAL", self.handle_speak)
        self.bus.subscribe("AUDIO_INPUT", self.handle_interrupt)
        self.bus.subscribe("STOP_OUTPUT", self.handle_interrupt)
        
        from collections import deque
        self.spoken_ids = deque(maxlen=20) # Prevent repeats of recent responses

    def handle_interrupt(self, payload: Dict[str, Any]):
        """Barge-in: Kill current speech instantly."""
        # Nuclear Option: Kill all 'say' processes to ensure silence
        subprocess.run(["killall", "say"], check=False, stderr=subprocess.DEVNULL)
        
        if self.current_process:
            self.current_process.terminate()
            self.current_process = None
            
        self.bus.emit("TTS_END", {}) # Unlock the bus

    def handle_speak(self, payload: Dict[str, Any]):
        text = payload.get("text")
        # Ignore empty or "..." filler
        if not text or text.strip() == "...": return

        req_id = payload.get("request_id")
        
        # 1. DUPLICATE GUARD: Prevent repeating the exact same response ID
        if req_id and req_id in self.spoken_ids:
            logger.info(f"🔇 TTS: Skipping duplicate speech for {req_id}")
            return
            
        if req_id:
            self.spoken_ids.append(req_id)
        
        # 2. Interrupt previous speech
        self.handle_interrupt({})
        
        logger.info(f"🔊 Speaking: {text[:50]}...")
        
        try:
            # 🛡️ Signal Start: Enable Echo Cancellation
            self.bus.emit("TTS_START", {"request_id": payload.get("request_id")})
            
            # Using macOS 'say' in non-blocking mode
            self.current_process = subprocess.Popen(["say", "-v", "Samantha", text])
            
            # Note: We can't synchronously emit TTS_END here because we are non-blocking.
            # Ideally we'd have a watcher thread, but for now we assume 'locking' is loose.
            # To be safe, we'll schedule a delayed unlock or rely on the next speech to interrupt.
            
            # Auto-unlock safety (since we don't wait)
            # Actually, to prevent echo, we SHOULD wait, but waiting blocks the thread.
            # Solution: Run wait() in a background thread or executor.
            
            self.bus.executor.submit(self._wait_and_finish, self.current_process, payload)

        except Exception as e:
            logger.error(f"❌ TTS Error: {e}")
            self.bus.emit("TTS_END", {})

    def _wait_and_finish(self, process, payload):
        """Worker to wait for speech and unlock."""
        try:
            process.wait()
            # If we finished naturally (not killed by interrupt which sets it to None)
            self.bus.emit("TTS_END", {"request_id": payload.get("request_id")})
            
            # RULE: Emit completion
            self.bus.emit("TASK_COMPLETED", {
                "plan_id": payload.get("plan_id"),
                "task_id": payload.get("task_id"),
                "request_id": payload.get("request_id")
            })
        except:
            pass

    def heartbeat(self):
        self.bus.emit("AGENT_HEARTBEAT", {"agent": "tts_agent"})
