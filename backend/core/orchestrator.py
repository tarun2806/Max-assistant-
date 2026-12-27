import logging
import asyncio
import time
from datetime import datetime
from typing import Dict, Any, Optional
from core.agent_bus import bus_instance
from core.kernel_state import kernel_state, SystemState

logger = logging.getLogger("ORCHESTRATOR")

class Orchestrator:
    """
    MAX OS v3.0 Orchestrator (Cerebellum)
    Responsibility: State machine and cross-layer state sync.
    """
    def __init__(self):
        self.bus = bus_instance
        self.system_ready = False
        
        # Internal Neural Feedback: Aggregating all completion signals
        # Rule: Agents emit AGENT_RESPONSE_COMPLETE, Orchestrator emits INTERACTION_FINAL
        self.bus.subscribe("AGENT_RESPONSE_COMPLETE", self._on_interaction_ready)
        self.bus.subscribe("SYSTEM_BOOT", self._on_boot)
        
        # 🧠 Operational State Transitions
        self.bus.subscribe("REASONING_REQUEST", lambda p: kernel_state.set_state(SystemState.THINKING))
        self.bus.subscribe("PLAN_REQUEST", lambda p: kernel_state.set_state(SystemState.THINKING))
        self.bus.subscribe("PLAN_READY", lambda p: kernel_state.set_state(SystemState.EXECUTING))
        self.bus.subscribe("SYSTEM_RECOVERING", lambda p: kernel_state.set_state(SystemState.RECOVERING))

        # 📜 Conversation Governance: Authoritative History Updates
        self.bus.subscribe("TEXT_INPUT", self._on_user_input)
        self.bus.subscribe("VOICE_TEXT", self._on_user_input)

    def start(self):
        self.bus.start()
        self.bus.emit("SYSTEM_BOOT", {"timestamp": time.time()})
        logger.info("🚀 Orchestrator: System Boot Emitted.")

    def _on_boot(self, payload: Dict[str, Any]):
        self.system_ready = True
        logger.info("✨ Orchestrator: System ready.")

    def _on_user_input(self, payload: Dict[str, Any]):
        """Records the user turn in STM immediately."""
        text = payload.get("text")
        request_id = payload.get("response_id") or payload.get("request_id")
        if text:
            self.bus.emit("STM_UPDATE", {
                "role": "user",
                "content": text,
                "res_id": request_id
            }, sender="orchestrator")

    def _on_interaction_ready(self, payload: Dict[str, Any]):
        """
        AUTHORITATIVE COMPLETION: Unifies UI, History, and Output.
        Rule: INTERACTION_FINAL is the ONLY signal that closes the neural loop.
        """
        text = payload.get("text")
        request_id = payload.get("response_id") or payload.get("request_id")

        if not text:
            return

        # Atomically validate ownership and publish STM_UPDATE + INTERACTION_FINAL
        # so supersession or cancellation cannot interleave between check and emit.
        task_id = payload.get("task_id")

        def _emit_final():
            self.bus.emit("STM_UPDATE", {
                "role": "assistant",
                "content": text,
                "res_id": request_id
            }, sender="orchestrator")
            self.bus.emit("INTERACTION_FINAL", {
                "text": text,
                "request_id": request_id,
                "payload": payload,
                "timestamp": datetime.now().strftime("%I:%M:%S %p")
            }, sender="orchestrator", priority=1)

        if task_id and not payload.get("cancelled"):
            try:
                from core.tasks import get_task_engine
                gen = payload.get("task_generation")
                sid = str(payload.get("task_session_id") or payload.get("session_id") or "")
                published = get_task_engine().publish_if_current(
                    str(task_id),
                    session_id=sid,
                    generation=gen,
                    publish=_emit_final,
                )
                if not published:
                    logger.info("Orchestrator: Dropping stale completion for task_id=%s.", task_id)
                    return
            except Exception:
                return
        else:
            _emit_final()

        logger.info(f"🏁 Orchestrator: Finalized Interaction {request_id}")

        # Return system to IDLE or READY
        kernel_state.set_state(SystemState.IDLE)

    def stop(self):
        self.bus.running = False
